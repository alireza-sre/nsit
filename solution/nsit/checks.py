"""End conditions, anchor staleness, CLAUDE.md audit and day-one housekeeping (DESIGN.md sections 6, 7, 8, 11).

- End conditions (`ends`), local refs only, nsit never fetches:
  - `merged:<branch>` : `<branch>` (local, else `origin/<branch>`) is an ancestor of the default branch
                        (`origin/HEAD`'s target, else `main`, else `master`). Squash and rebase merges are missed.
  - `tag:<glob>`      : `git tag --list <glob>` prints something.
  - `date:YYYY-MM-DD` : the local date is that day or later.
  - `gone:<path>` / `exists:<path>` : the path is missing / present (never read).
- Anchors (`path` or `path#text`): an active record goes `stale` when the path is gone or the text no longer occurs.
- `audit_claude_md(root)` reads hand-written bullet lines of CLAUDE.md, outside fenced code, `<!-- DO NOT EDIT -->`
  regions and nsit's own block, and finds moved or missing file references, duplicates in other words, and folder
  rules sitting in the global file.
- `housekeep(store)` adopts what the audit found (one record per subject, the moved path fixed, the folder rule
  scoped to its folder) and lists the hand-written lines Claude should remove with its Edit tool. nsit never edits
  the person's lines itself: the person sees every change as Claude's diff.
"""

import json
import os
import re
import subprocess
import time

from . import records as R
from .guards import _split_bash_segments, adopted_guard
from .redact import looks_secret, redact
from .render import BEGIN, END, SOFT_LINES, _scan, _split, claude_md_path, regenerate, render_block, render_rules

_GIT_RECHECK_SUB = re.compile(
    r"(?:^|\s)git\s+(?:-C\s+\S+\s+)?(?:merge|pull|rebase|tag|checkout|switch|branch|reset|rm|mv)\b"
)
_FILE_CHANGE_BASH = re.compile(r"\b(?:rm|rmdir|mv|cp|touch|mkdir|install)\b|>>?")

_BULLET_LINE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
_MISPLACED_PREFIX = re.compile(
    r"^(?:in|under|inside|within|for(?:\s+files\s+in)?)\s+"
    r"`?\.?/?([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/?)`?\s*[,:]\s*(.+)$",
    re.I,
)
_BACKTICK_SPAN = re.compile(r"`([^`\n]+)`")
_BARE_PATH = re.compile(r"(?<![A-Za-z0-9_./:-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+/?)")
_KNOWN_EXTS = frozenset(
    {
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".rb",
        ".java",
        ".kt",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".md",
        ".txt",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".csv",
        ".sql",
        ".html",
        ".css",
    }
)
_SKIP_WALK_DIRS = frozenset(
    {
        ".git",
        ".claude",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
        ".mypy_cache",
        "dist",
        "build",
        "target",
        ".next",
    }
)
_MAX_INDEX_FILES = 20000
_INDEX_BUDGET_S = 0.5  # walking a huge tree for a moved file stops here
GIT_BUDGET_S = 2.0  # all merged:/tag: checks of one hook call
EDIT_IN_BRIEF_MAX = 900  # characters of old_string + new_string worth giving Claude verbatim
_EXCEPTION_RE = re.compile(r"\b(?:still (?:holds|applies)|everywhere else|except(?:ion)?\b|other than)", re.I)


# ---- git and end conditions --------------------------------------------------------------------------


def _git(root, args, timeout=3):
    try:
        return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def _ref_sha(root, ref):
    r = _git(root, ["rev-parse", "--verify", "--quiet", ref + "^{commit}"])
    return r.stdout.strip() if r is not None and r.returncode == 0 else ""


def default_branch(root, exclude_branch=""):
    """`(ref, short name)` of the default branch, from local refs only: origin/HEAD's target, else main/master."""
    r = _git(root, ["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"])
    if r is not None and r.returncode == 0:
        sym = r.stdout.strip()
        short = sym[len("refs/remotes/origin/") :] if sym.startswith("refs/remotes/origin/") else sym.rsplit("/", 1)[-1]
        if short and short != exclude_branch:
            if _ref_sha(root, "refs/heads/" + short):
                return "refs/heads/" + short, short
            if _ref_sha(root, sym):
                return sym, short
    for cand in ("main", "master"):
        if cand == exclude_branch:
            continue
        for ref in ("refs/heads/" + cand, "refs/remotes/origin/" + cand):
            if _ref_sha(root, ref):
                return ref, cand
    return "", ""


def eval_ends(root, ends_spec, today=None):
    """Evaluate a record's `ends`. Returns `(met, reason)`; the reason names what happened."""
    spec = R.one_line(ends_spec)
    if not spec or spec == R.NO_END:
        return False, ""
    kind, sep, arg = spec.partition(":")
    kind, arg = kind.strip().lower(), arg.strip()
    if not sep or not arg:
        return False, ""
    if kind == "date":
        now_day = str(today or R.datetime.date.today().isoformat())[:10]
        return (True, "date:%s reached" % arg) if now_day >= arg else (False, "")
    if kind in ("gone", "exists"):
        present = os.path.lexists(os.path.normpath(os.path.join(root, arg)))
        if kind == "gone" and not present:
            return True, "gone:%s (%s was removed)" % (arg, arg)
        if kind == "exists" and present:
            return True, "exists:%s (%s now exists)" % (arg, arg)
        return False, ""
    if kind == "tag":
        r = _git(root, ["tag", "--list", arg])
        if r is not None and r.returncode == 0 and r.stdout.strip():
            return True, "tag:%s (tag %s exists)" % (arg, r.stdout.split()[0])
        return False, ""
    if kind == "merged":
        branch_ref = next(
            (ref for ref in ("refs/heads/" + arg, "refs/remotes/origin/" + arg) if _ref_sha(root, ref)), ""
        )
        if not branch_ref:
            return False, ""
        def_ref, def_short = default_branch(root, exclude_branch=arg)
        if not def_ref:
            return False, ""
        anc = _git(root, ["merge-base", "--is-ancestor", branch_ref, def_ref])
        if anc is not None and anc.returncode == 0:
            return True, "merged:%s (%s was merged into %s)" % (arg, arg, def_short)
    return False, ""


# ---- moved files and anchors -------------------------------------------------------------------------


class _Index:
    """`{basename: [relative paths]}` of project files, built on first use only."""

    def __init__(self, root):
        self.root = root
        self._by_base = None

    def by_base(self):
        if self._by_base is None:
            out, n = {}, 0
            stop = time.monotonic() + _INDEX_BUDGET_S
            for dirpath, dirnames, filenames in os.walk(self.root):
                dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
                for fn in sorted(filenames):
                    if fn.startswith(".env"):
                        continue
                    rel = os.path.relpath(os.path.join(dirpath, fn), self.root).replace("\\", "/")
                    out.setdefault(fn, []).append(rel)
                    n += 1
                if n >= _MAX_INDEX_FILES or time.monotonic() > stop:
                    break
            self._by_base = out
        return self._by_base


def find_moved_path(root, missing_rel, index=None):
    """Where a missing file went, when exactly one or a best-matching file has the same name."""
    base = os.path.basename(missing_rel.rstrip("/"))
    if not base:
        return None
    index = index or _Index(root)
    cands = [p for p in index.by_base().get(base, ()) if p != missing_rel]
    if not cands:
        return None
    old_parts = missing_rel.split("/")[:-1]
    return max(cands, key=lambda c: (sum(1 for a, b in zip(old_parts, c.split("/")[:-1]) if a == b), -len(c)))


def check_record_anchors(root, rec, index=None):
    """`(stale, reason)` for a record's anchors."""
    root_real = os.path.realpath(root)
    for raw_anchor in rec.get("anchors") or []:
        path_part, sep, needle = str(raw_anchor).partition("#")
        path_part = path_part.strip()
        if not path_part:
            continue
        full = os.path.realpath(os.path.join(root_real, path_part))
        if full != root_real and not full.startswith(root_real + os.sep):
            return True, "anchor %s is outside the project" % path_part
        if not os.path.exists(full):
            moved = find_moved_path(root, path_part, index=index)
            return True, "%s %s" % (path_part, "moved to %s" % moved if moved else "is gone")
        if sep and needle.strip() and os.path.isfile(full) and not os.path.basename(full).startswith(".env"):
            try:
                with open(full, "rb") as fh:
                    chunk = fh.read(524288).decode("utf-8", "replace")
            except OSError:
                continue
            if needle.strip() not in chunk:
                return True, "%s no longer contains %r" % (path_part, needle.strip()[:60])
    return False, ""


class CheckReport:
    def __init__(self):
        self.ended = []  # [(rid, rec, reason)]
        self.staled = []  # [(rid, rec, reason)]
        self.notices = []  # lines for the person ("nsit: ended r… (…)")
        self.brief_lines = []  # facts for Claude


def run_checks(store, session_id="", only_files=False):
    """Check `ends` and anchors of active records; write `set` events and rebuild the files when one changed."""
    out = CheckReport()
    if not store.exists():
        return out
    rep = store.replay()
    today, names, index = store._today(), store.names, _Index(store.root)
    changed = False
    git_deadline = time.monotonic() + GIT_BUDGET_S
    for rec in rep.active():
        rid = rec["id"]
        ends_spec = rec.get("ends") or R.NO_END
        if ends_spec.startswith(("merged:", "tag:")) and time.monotonic() > git_deadline:
            continue  # checked again at the next SessionStart; a hook never waits on many slow git calls
        if ends_spec != R.NO_END and (not only_files or ends_spec.startswith(("gone:", "exists:"))):
            met, reason = eval_ends(store.root, ends_spec, today=today)
            if met:
                reason = redact(reason, names)
                store.set(rid, {"status": "ended", "reason": reason}, session=session_id)
                out.ended.append((rid, rec, reason))
                out.notices.append(redact("nsit: ended %s (%s)" % (rid, reason), names))
                out.brief_lines.append(
                    redact(
                        "Project record %s ended (%s), so it no longer applies: %s"
                        % (rid, reason, rec.get("text", "")),
                        names,
                    )
                )
                changed = True
                continue
        if rec.get("anchors"):
            stale, reason = check_record_anchors(store.root, rec, index=index)
            if stale:
                reason = redact(reason, names)
                store.set(rid, {"status": "stale", "reason": reason}, session=session_id)
                out.staled.append((rid, rec, reason))
                out.notices.append(redact("nsit: stale %s (%s)" % (rid, reason), names))
                out.brief_lines.append(
                    redact(
                        "Project record %s is stale (%s): %s. Confirm or update it with `nsit remember` (same slot), "
                        "or drop it with `nsit forget %s`." % (rid, reason, rec.get("text", ""), rid),
                        names,
                    )
                )
                changed = True
    if changed:
        regenerate(store)
    return out


def should_recheck_after_tool(tool_name, tool_input):
    """`'all'` after git commands that move refs or files, `'files'` after file changes, else None."""
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return "files"
    if tool_name == "Bash" and isinstance(tool_input, dict):
        cmd = str(tool_input.get("command") or "")
        if any(_GIT_RECHECK_SUB.search(seg) for seg in _split_bash_segments(cmd)):
            return "all"
        if cmd and _FILE_CHANGE_BASH.search(cmd):
            return "files"
    return None


# ---- the hand-written CLAUDE.md ----------------------------------------------------------------------


def _looks_like_rel_path(token):
    t = token.strip().strip(".,;:()[]\"'")
    while t.startswith("./"):
        t = t[2:]
    if not t or "://" in t or t.startswith(("/", "~", "-", "$", "<", "{", "..", "@")) or "*" in t or "?" in t:
        return ""
    if ".." in t.split("/"):
        return ""
    if "/" in t:
        parts = [p for p in t.rstrip("/").split("/") if p]
        if not parts or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in parts):
            return ""
        # Prose slashes ("and/or", "read/write") are not paths.
        if len(parts) == 2 and "." not in t and not t.endswith("/") and all(p.isalpha() and len(p) <= 6 for p in parts):
            return ""
        return t
    stem, ext = os.path.splitext(t)
    if ext.lower() in _KNOWN_EXTS and stem and re.fullmatch(r"[A-Za-z0-9_.-]+", stem):
        return t
    return ""


def extract_path_refs(line_body):
    """Project-relative paths a line mentions (in backticks or bare)."""
    refs, seen = [], set()
    for m in _BACKTICK_SPAN.finditer(line_body):
        for part in m.group(1).split():
            cand = _looks_like_rel_path(part)
            if cand and cand not in seen:
                seen.add(cand)
                refs.append(cand)
    for m in _BARE_PATH.finditer(_BACKTICK_SPAN.sub(" ", line_body)):
        cand = _looks_like_rel_path(m.group(1))
        if cand and cand not in seen:
            seen.add(cand)
            refs.append(cand)
    return refs


def _claude_md_lines(root):
    """`(rel file, lines with their newlines, indexes nsit never touches)`: fences, DO NOT EDIT regions and
    nsit's own block are the untouchable ones."""
    path = claude_md_path(root)
    rel_file = os.path.relpath(path, root).replace("\\", "/")
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            text = fh.read()
    except OSError:
        return rel_file, [], set()
    lines = _split(text)
    ignored, _regions = _scan(lines)  # fences and protected regions
    inside = False
    for i, ln in enumerate(lines):
        if i in ignored:
            continue
        s = ln.strip()
        if s == BEGIN:
            inside = True
        if inside:
            ignored.add(i)
        if s == END:
            inside = False
    return rel_file, lines, ignored


def handwritten_claude_lines(root):
    """`(rel file, items)`: the bullet lines a person wrote, outside fences, DO NOT EDIT regions and nsit's block."""
    rel_file, lines, ignored = _claude_md_lines(root)
    items = []
    for i, ln in enumerate(lines):
        if i in ignored:
            continue
        m = _BULLET_LINE.match(ln.rstrip("\r\n"))
        if m:
            body = R.one_line(m.group(1))
            items.append(
                {
                    "line_no": i + 1,
                    "file": rel_file,
                    "raw_line": ln.rstrip("\r\n").strip(),
                    "body": body,
                    "stems": R.content_stems(body),
                }
            )
    return rel_file, items


def audit_claude_md(root, index=None):
    """Moved or missing references, duplicates and misplaced folder rules among the hand-written lines."""
    rel_file, items = handwritten_claude_lines(root)
    result = {"file": rel_file, "lines": items, "stale": [], "duplicates": [], "misplaced": []}
    index = index or _Index(root)

    for it in items:
        for ref in extract_path_refs(it["body"]):
            clean = ref.rstrip("/")
            if not clean or os.path.exists(os.path.join(root, clean)):
                continue
            top = clean.split("/", 1)[0]
            if not os.path.splitext(clean)[1] and not ref.endswith("/") and not os.path.isdir(os.path.join(root, top)):
                continue  # not clearly a path in this project
            moved = find_moved_path(root, clean, index=index)
            result["stale"].append(
                {"item": it, "old_path": clean, "new_path": moved, "kind": "moved" if moved else "missing"}
            )

    used = set()
    for i, a in enumerate(items):
        if i in used:
            continue
        group = [a] + [
            b for j, b in enumerate(items[i + 1 :], i + 1) if j not in used and R.near_duplicate(a["stems"], b["stems"])
        ]
        if len(group) > 1:
            used.update(items.index(g) for g in group)
            result["duplicates"].append(group)

    for it in items:
        m = _MISPLACED_PREFIX.match(it["body"])
        if not m:
            continue
        folder, rest = m.group(1).strip().rstrip("/"), R.one_line(m.group(2))
        if not folder or ".." in folder.split("/") or not os.path.isdir(os.path.join(root, folder)):
            continue
        result["misplaced"].append(
            {"item": it, "folder": folder + "/", "scope_glob": folder + "/**", "rule_text": rest[:1].upper() + rest[1:]}
        )
    return result


def removal_edit(root, line_nos, max_span=30):
    """`(old_string, new_string)` for one Edit that removes these hand-written lines of CLAUDE.md and changes
    nothing else, or None when no single safe span exists (an untouchable line inside it, or not unique)."""
    _rel, lines, ignored = _claude_md_lines(root)
    idx = sorted({n - 1 for n in line_nos if 0 < n <= len(lines)})
    if not idx or idx[-1] - idx[0] > max_span or any(i in ignored for i in range(idx[0], idx[-1] + 1)):
        return None
    span = list(range(idx[0], idx[-1] + 1))
    old = "".join(lines[i] for i in span)
    new = "".join(lines[i] for i in span if i not in idx)
    if new:  # keep the last newline outside the edit: old and new end where the span's last line ends
        old, new = old[:-1] if old.endswith("\n") else old, new[:-1] if new.endswith("\n") else new
        old, new = (old[:-1], new[:-1]) if old.endswith("\r") and new.endswith("\r") else (old, new)
    if not old.strip() or "".join(lines).count(old) != 1:
        return None
    return old, new


def _line_author(root, rel_file, line_no):
    """Who last wrote a line, from `git blame`; '' when it isn't committed or git can't say."""
    r = _git(root, ["blame", "--porcelain", "-L", "%d,%d" % (line_no, line_no), "--", rel_file])
    if r is None or r.returncode != 0:
        return ""
    for ln in r.stdout.splitlines():
        if ln.startswith("author "):
            name = ln[len("author ") :].strip()
            return "" if name == "Not Committed Yet" else name
    return ""


def stale_brief(rep, names=(), skip=(), limit=5):
    """SessionStart lines for records that are already stale, so Claude can confirm, update or forget them."""
    out = []
    for r in rep.live():
        if r.get("status") == "stale" and r["id"] not in set(skip):
            out.append(
                redact(
                    "Project record %s is stale (%s): %s. Don't follow it as written; confirm or update "
                    "it with `nsit remember` (same slot), or drop it with `nsit forget %s`."
                    % (r["id"], R.one_line(r.get("reason") or "stale"), r.get("text", ""), r["id"]),
                    names,
                )
            )
    return out[:limit]


def _slug(text, n=3):
    words = [w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if w not in R.STOPWORDS and len(w) > 2]
    return "-".join(words[:n]) or "rule"


def _adopted_location_lines(rep):
    """{hand-written line text: record} for adopted records, any status."""
    out = {}
    for r in rep.records.values():
        loc = r.get("location")
        if r.get("origin") == "adopted" and isinstance(loc, dict) and loc.get("line"):
            out.setdefault(R.one_line(loc["line"]), r)
    return out


def housekeep(store, session_id=""):
    """Adopt the problem lines of the hand-written CLAUDE.md and list what Claude should remove or check.

    Returns `(brief_lines, notices)`. Writes records only for lines not adopted before.
    """
    index = _Index(store.root)
    audit = audit_claude_md(store.root, index=index)
    if not audit["lines"]:
        return [], []
    rep = store.replay() if store.exists() else None
    adopted_at = _adopted_location_lines(rep) if rep else {}
    rel_file = audit["file"]
    done_lines, notes = set(), []

    def adopt(fields, items, note):
        if any(R.one_line(it["raw_line"]) in adopted_at for it in items):
            return
        fields = dict(
            fields, origin="adopted", kind="rule", why=R.NOT_STATED, location="%s:%s" % (rel_file, items[0]["raw_line"])
        )
        guard = adopted_guard(items[0]["raw_line"], store.root)
        if guard:  # a "never edit <path>" line keeps being enforced once nsit carries it
            fields["guard"] = guard
        author = _line_author(store.root, rel_file, items[0]["line_no"])
        if author:
            fields["who"] = author
        try:
            res = store.add(fields, session=session_id)
        except R.RecordError:
            return
        for it in items:
            adopted_at[R.one_line(it["raw_line"])] = res.record
        notes.append(note % res.id)

    for group in audit["duplicates"]:
        done_lines.update(it["line_no"] for it in group)
        adopt(
            {"slot": "conventions." + _slug(group[0]["body"]), "text": group[0]["body"]},
            group,
            "merged %d duplicate lines into %%s" % len(group),
        )
    for mp in audit["misplaced"]:
        it = mp["item"]
        if it["line_no"] in done_lines:
            continue
        done_lines.add(it["line_no"])
        area = re.sub(r"[^a-z0-9]+", "-", mp["folder"].rstrip("/").rsplit("/", 1)[-1].lower()).strip("-") or "folder"
        adopt(
            {
                "slot": "%s.%s" % (area, _slug(mp["rule_text"])),
                "text": mp["rule_text"],
                "scope": ["paths:" + mp["scope_glob"]],
            },
            [it],
            "moved the %s rule to its folder (%%s)" % mp["folder"],
        )
    flags = []
    for st in audit["stale"]:
        it = st["item"]
        if st["kind"] == "missing":
            flags.append(st)
            continue
        if it["line_no"] in done_lines:
            continue
        done_lines.add(it["line_no"])
        adopt(
            {
                "slot": "conventions." + _slug(it["body"].replace(st["old_path"], "")),
                "text": it["body"].replace(st["old_path"], st["new_path"]),
                "anchors": [st["new_path"]],
            },
            [it],
            "%s moved to %s (%%s)" % (st["old_path"], st["new_path"]),
        )
    if notes:
        regenerate(store)
        rep = store.replay()

    # Hand-written lines nsit now carries: removing them is Claude's edit, so the person sees the diff.
    remove = []
    if rep is not None:
        active_adopted = [r for r in rep.active() if r.get("origin") == "adopted"]
        for it in audit["lines"]:
            rec = adopted_at.get(R.one_line(it["raw_line"]))
            if rec is None:
                rec = next(
                    (r for r in active_adopted if R.near_duplicate(it["stems"], R.content_stems(r.get("text")))), None
                )
            if rec is None:
                continue
            cur = rep.get(rec["id"]) or rec
            if cur.get("status") == "superseded" and cur.get("superseded_by"):
                why = "%s replaced by %s" % (cur["id"], cur["superseded_by"])
            elif cur.get("status") == "ended":
                why = "%s ended: %s" % (cur["id"], R.one_line(cur.get("reason") or ""))
            elif R.is_global(cur):
                why = "%s in nsit's block" % cur["id"]
            else:
                why = "%s for %s only" % (cur["id"], ", ".join(g for gs in R.scopes(cur, "paths") for g in gs))
            st = next((s for s in audit["stale"] if s["item"] is it and s["kind"] == "moved"), None)
            if st:
                why += ", path fixed to %s" % st["new_path"]
            remove.append((it, why))

    brief, notices = [], []
    if remove:
        kept = {}
        for _it, why in remove:
            kept.setdefault(why, None)
        head = (
            "Project memory (nsit): %d hand-written line%s of %s %s now kept by nsit (%s). Alongside the "
            "person's task, remove %s with your Edit tool (Read %s first), changing nothing else; other lines "
            "and any <!-- DO NOT EDIT --> region stay byte-identical."
            % (
                len(remove),
                "" if len(remove) == 1 else "s",
                rel_file,
                "is" if len(remove) == 1 else "are",
                "; ".join(kept),
                "it" if len(remove) == 1 else "them",
                rel_file,
            )
        )
        edit = removal_edit(store.root, [it["line_no"] for it, _why in remove])
        if edit is not None and len(edit[0]) + len(edit[1]) <= EDIT_IN_BRIEF_MAX:
            brief.append(head + " One Edit does it:\nold_string:\n````\n%s\n````\nnew_string:\n````\n%s\n````" % edit)
        else:
            brief.append(head + " The lines:")
            brief += ["- line %d: %s" % (it["line_no"], it["raw_line"]) for it, _why in remove]
    for st in flags:
        brief.append(
            "Project memory (nsit): %s line %d names %s, which exists nowhere in the project. Don't "
            "follow that line; tell the person and ask whether to fix or drop it."
            % (rel_file, st["item"]["line_no"], st["old_path"])
        )
    if notes:
        notices.append("nsit: tidied %s: %s; asked Claude to remove the old lines" % (rel_file, "; ".join(notes)))
    elif remove:
        notices.append(
            "nsit: %d hand-written line%s of %s %s kept by nsit; asked Claude to remove them"
            % (len(remove), "" if len(remove) == 1 else "s", rel_file, "is" if len(remove) == 1 else "are")
        )
    stale_moved = [s for s in audit["stale"] if s["kind"] == "moved"]
    if stale_moved and not notes:
        notices.append(
            "nsit: %s names %s"
            % (rel_file, ", ".join("%s (moved to %s)" % (s["old_path"], s["new_path"]) for s in stale_moved))
        )
    if flags:
        notices.append(
            "nsit: %s names %s, which doesn't exist" % (rel_file, ", ".join(sorted({s["old_path"] for s in flags})))
        )
    names = store.names
    return [redact(b, names) for b in brief], [redact(n, names) for n in notices]


def find_overlapping_handwritten(root, text, rep=None, min_shared=2):
    """Hand-written lines on the same subject as `text` that nsit doesn't carry yet."""
    q = R.content_stems(text)
    if not q:
        return []
    _rel, items = handwritten_claude_lines(root)
    adopted_at = _adopted_location_lines(rep) if rep is not None else {}
    active_adopted = [r for r in rep.active() if r.get("origin") == "adopted"] if rep is not None else []
    low = str(text).lower()
    hits = []
    for it in items:
        if R.one_line(it["raw_line"]) in adopted_at or any(
            R.near_duplicate(it["stems"], R.content_stems(r.get("text"))) for r in active_adopted
        ):
            continue
        shared = q & it["stems"]
        named = any(
            re.search(r"\b%s\b" % re.escape(m.group(1).strip().lower()), low)
            for m in _BACKTICK_SPAN.finditer(it["body"])
            if len(m.group(1).strip()) >= 3 and "/" not in m.group(1)
        )
        if len(shared) >= min_shared or (named and shared):
            hits.append(it)
    return hits


def related_records(rep, text, min_shared=2):
    """Active records on the same subject as `text` (path words don't count)."""
    q = R.content_stems(text)
    out = []
    for r in rep.active():
        if len(q & R.content_stems(r.get("text"))) >= min_shared:
            out.append(r)
    return out


def is_exception(text):
    return bool(_EXCEPTION_RE.search(text or ""))


# ---- nsit audit --------------------------------------------------------------------------------------


def audit_store(store):
    """Everything `nsit audit` reports (DESIGN.md section 11)."""
    info = {
        "claude_md": audit_claude_md(store.root),
        "stale_records": [],
        "overlapping_records": [],
        "overflow": {},
        "over_soft": [],
        "never_loaded_rules": [],
        "secret_lines": [],
    }
    if not store.exists():
        return info
    rep, names, index = store.replay(), store.names, _Index(store.root)
    for r in rep.live():
        if r.get("status") == "stale":
            info["stale_records"].append((r["id"], r.get("reason") or "stale"))
        elif r.get("anchors"):
            stale, why = check_record_anchors(store.root, r, index=index)
            if stale:
                info["stale_records"].append((r["id"], why))
    active = rep.active()
    for i, a in enumerate(active):
        sa = R.content_stems(a.get("text"))
        for b in active[i + 1 :]:
            if a.get("overrides") == b["id"] or b.get("overrides") == a["id"]:
                continue
            shared = sa & R.content_stems(b.get("text"))
            if len(shared) >= 2 and (R.is_global(a) or R.is_global(b) or set(a["scope"]) & set(b["scope"])):
                info["overlapping_records"].append((a["id"], b["id"], sorted(shared)))
    body, over = render_block(rep, names)
    if over:
        info["overflow"]["CLAUDE.md"] = over
    if len(body) > SOFT_LINES:
        info["over_soft"].append("CLAUDE.md")
    files, over_rules, sizes = render_rules(rep, names)
    for fn, ids in over_rules.items():
        info["overflow"][".claude/rules/" + fn] = ids
    info["over_soft"] += [".claude/rules/" + fn for fn, n in sizes.items() if n > SOFT_LINES]
    try:
        with open(os.path.join(store.state_dir, "loads.json"), encoding="utf-8") as fh:
            loads = json.load(fh)
    except (OSError, ValueError):
        loads = {}
    info["never_loaded_rules"] = [".claude/rules/" + fn for fn in sorted(files) if fn not in (loads or {})]
    info["secret_lines"] = [
        n for n, line in enumerate(store.read_lines(), 1) if line.strip() and looks_secret(line, names)
    ]
    return info
