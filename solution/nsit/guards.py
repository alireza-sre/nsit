"""CLI self-approval, store protection, Bash write detection and guard escalation (DESIGN.md sections 9-10, rule H5).

- Self-approval returns `permissionDecision: "allow"` only for single-line, unchained `nsit` / `python3 <root>/bin/nsit`
  calls on safe subcommands that contain no shell metacharacters and do not remove or replace a guarded record.
- Store protection denies direct Write/Edit/NotebookEdit or Bash writes to `.claude/nsit/**`,
  `.claude/rules/nsit-*.md`, or the managed block between `<!-- nsit:begin -->` and `<!-- nsit:end -->` in CLAUDE.md.
- Guards enforce `remind` -> `bump` -> `block`, escalating by one level per break (a guarded call that actually ran
  without the person's explicit permission). Path guards catch Edit/Write/MultiEdit/NotebookEdit as well as Bash
  writes (`sed -i`, redirects, `tee`, `cp`/`mv`, Python/Node/Perl/Ruby one-liners and heredocs).
- Every deny reason follows rule H5: opens with `Blocked by project record r…` or `nsit …`, never contains the
  words `error`, `hook` or `crash`, and states how to proceed (`allow <id>` or the CLI command).
"""

import os
import re
import shlex

from . import records as R
from .redact import redact
from .render import BEGIN, END, _order, claude_md_path, protected_regions, regenerate
from .scope import _cmd_pattern_matches, _strip_env_prefix, path_matches, project_rel_path

SAFE_SUBCOMMANDS = frozenset({"remember", "why", "list", "forget", "end", "audit", "sync"})
ALL_SUBCOMMANDS = SAFE_SUBCOMMANDS | frozenset({"allow", "off", "on", "version", "--version", "-h", "--help"})
_FORBIDDEN_CHARS = frozenset(";&|<>`$\n\r\x00")
_ENV_HEAD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_BASH_PROTECTED = re.compile(
    r"(?:\.claude/nsit(?:/|\b)|\.claude/rules/nsit-[^\s\"']*|(?:^|[\s/\"'])nsit-[a-z0-9_-]+\.md\b)"
)
_BASH_STORE_WRITES = re.compile(
    r"(?:>>?|<<|\b(?:rm|rmdir|mv|cp|touch|tee|truncate|dd|shred|unlink|ed|ex|patch|install)\b|"
    r"\b(?:sed|perl|ruby)\b[^\n;|&]*\s-[A-Za-z]*i|\b(?:g?awk)\b[^\n;|&]*-i\s+inplace|"
    r"\bgit\s+(?:checkout|restore|rm|clean)\b|"
    r"\b(?:open|write_text|write_bytes|write|writelines|unlink|remove|rmtree|replace|writeFileSync|writeFile)\s*\()"
)

STORE_DENY_REASON = (
    "nsit protects its own store and generated rules files against direct edits. "
    "Use `nsit remember`, `nsit forget` or `nsit sync` instead."
)
STORE_DENY_NOTICE = "nsit: direct edits to nsit's store or generated block are blocked; use the nsit CLI."

_H5_FORBIDDEN = re.compile(r"\b(errors?|hooks?|crash(?:ed|es|ing)?)\b", re.I)
_H5_SUBS = {
    "error": "failure",
    "errors": "failures",
    "hook": "check",
    "hooks": "checks",
    "crash": "halt",
    "crashed": "halted",
    "crashes": "halts",
    "crashing": "halting",
}


def sanitize_h5(text):
    """Ensure a deny reason never trips rule H5 by mentioning 'error', 'hook' or 'crash'."""
    return _H5_FORBIDDEN.sub(lambda m: _H5_SUBS.get(m.group(0).lower(), "issue"), str(text or ""))


# ---- CLI self-approval -------------------------------------------------------------------------------


def _expected_bin(plugin_root):
    if plugin_root:
        return os.path.realpath(os.path.join(plugin_root, "bin", "nsit"))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.realpath(os.path.join(here, "bin", "nsit"))


def _has_unquoted_chain(cmd):
    """True when cmd has unquoted `;`, `|`, `&`, `<`, `>`, backtick, `$(` or a newline/NUL."""
    if "\n" in cmd or "\r" in cmd or "\x00" in cmd:
        return True
    quote = None
    esc = False
    for i, ch in enumerate(cmd):
        if esc:
            esc = False
            continue
        if ch == "\\" and quote != "'":
            esc = True
            continue
        if quote:
            if ch == quote:
                quote = None
            elif quote == '"' and (ch == "`" or (ch == "$" and i + 1 < len(cmd) and cmd[i + 1] == "(")):
                return True
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in ";&|<>`":
            return True
        elif ch == "$" and i + 1 < len(cmd) and cmd[i + 1] in ("(", "'"):
            return True
    return quote is not None


def parse_nsit_cli(command, plugin_root=""):
    """Inspect a Bash command for an nsit CLI call.

    Returns `(subcommand, rest_args, strictly_safe)` when it is a single unchained invocation of this
    plugin's `nsit` CLI, or `(None, (), False)` otherwise. `strictly_safe` is True only when every rule of
    DESIGN.md section 10 holds (no `; & | < > ` $ \\n` anywhere, even quoted, and `sub` in SAFE_SUBCOMMANDS).
    """
    if not isinstance(command, str):
        return None, (), False
    stripped = command.strip()
    if not stripped or _has_unquoted_chain(stripped):
        return None, (), False
    try:
        tokens = shlex.split(stripped)
    except ValueError:
        return None, (), False
    if not tokens or _ENV_HEAD.match(tokens[0]):
        return None, (), False

    exp_bin = _expected_bin(plugin_root)
    if tokens[0] == "nsit":
        sub_idx = 1
    elif tokens[0] in ("python3", "python") and len(tokens) >= 2:
        cand = tokens[1]
        if cand.startswith("-") or not os.path.isabs(cand) or os.path.realpath(cand) != exp_bin:
            return None, (), False
        sub_idx = 2
    elif os.path.isabs(tokens[0]) and os.path.realpath(tokens[0]) == exp_bin:
        sub_idx = 1
    else:
        return None, (), False

    sub = tokens[sub_idx] if sub_idx < len(tokens) else ""
    if sub not in ALL_SUBCOMMANDS:
        return None, (), False
    rest = tuple(tokens[sub_idx + 1 :])
    strictly_safe = sub in SAFE_SUBCOMMANDS and not any(ch in _FORBIDDEN_CHARS for ch in command)
    return sub, rest, strictly_safe


def _extract_opts(args, flag):
    vals = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == flag and i + 1 < len(args):
            vals.append(args[i + 1])
            i += 2
            continue
        if a.startswith(flag + "="):
            vals.append(a[len(flag) + 1 :])
        i += 1
    return vals


def _touches_guarded_record(sub, rest_args, store):
    if sub == "forget" and any(a == "--purge" or a.startswith("--purge=") for a in rest_args):
        return True  # purge always needs the person's consent
    if not store.exists():
        return False
    if sub == "remember":
        slots = _extract_opts(rest_args, "--slot")
        if not slots:
            return False
        rep = store.replay()
        for raw_slot in slots:
            cur = rep.in_slot(raw_slot.strip().lower())
            if cur and cur.get("guard"):
                return True
        return False
    if sub in ("forget", "end"):
        ids = [a.lower() for a in rest_args if R.ID_RE.fullmatch(a.lower())]
        if not ids:
            return True
        rep = store.replay()
        return any(bool((rep.get(rid) or {}).get("guard")) for rid in ids)
    return False


def self_approve(command, plugin_root, store):
    """PreToolUse response for nsit's own CLI calls, or None for normal permission flow."""
    sub, rest, strictly_safe = parse_nsit_cli(command, plugin_root)
    if not strictly_safe:
        return None
    if _touches_guarded_record(sub, rest, store):
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "nsit CLI",
        }
    }


# ---- Store protection --------------------------------------------------------------------------------


def _managed_span(text):
    """Return the exact substring from BEGIN through END in CLAUDE.md text, or None if no block."""
    if not text or BEGIN not in text or END not in text:
        return None
    b = text.find(BEGIN)
    e = text.find(END, b + len(BEGIN))
    if e == -1:
        return None
    return text[b : e + len(END)]


def _proposed_text(existing, tool_name, tool_input):
    if tool_name == "Write":
        return tool_input.get("content") if isinstance(tool_input.get("content"), str) else ""
    if tool_name == "Edit":
        old_s = tool_input.get("old_string")
        new_s = tool_input.get("new_string")
        if not isinstance(old_s, str) or not isinstance(new_s, str) or old_s not in existing:
            return existing
        if tool_input.get("replace_all"):
            return existing.replace(old_s, new_s)
        return existing.replace(old_s, new_s, 1)
    if tool_name == "MultiEdit":
        cur = existing
        for ed in tool_input.get("edits") or []:
            if isinstance(ed, dict):
                cur = _proposed_text(cur, "Edit", ed)
        return cur
    return existing


def _deny_store():
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": STORE_DENY_REASON,
        },
        "systemMessage": STORE_DENY_NOTICE,
    }


def _deny_protected(rel):
    """Rule H5: a CLAUDE.md edit that would change a `<!-- DO NOT EDIT -->` region."""
    reason = (
        "nsit: that edit would change the <!-- DO NOT EDIT --> region of %s, which must stay byte-identical. "
        "Edit only the lines outside it, or ask the person to change that region themselves." % rel
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
        "systemMessage": "nsit: kept the protected region of %s unchanged" % rel,
    }


def protect_store(tool_name, tool_input, root, cwd, is_nsit_call=False):
    """Return a PreToolUse deny response if the tool call directly modifies nsit's managed files, else None."""
    if not isinstance(tool_input, dict):
        return None
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        fp = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        rel = project_rel_path(root, cwd, fp)
        if rel is None:
            return None
        if rel == ".claude/nsit" or rel.startswith(".claude/nsit/"):
            return _deny_store()
        if rel.startswith(".claude/rules/nsit-") and rel.endswith(".md"):
            return _deny_store()
        if rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
            full = os.path.join(root, rel)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    existing = fh.read()
            except OSError:
                existing = ""
            before = _managed_span(existing)
            after_text = _proposed_text(existing, tool_name, tool_input)
            if before is not None:
                if _managed_span(after_text) != before:
                    return _deny_store()
                if after_text.count(BEGIN) != existing.count(BEGIN) or after_text.count(END) != existing.count(END):
                    return _deny_store()
            elif BEGIN in after_text or END in after_text:
                return _deny_store()
            if existing and protected_regions(after_text) != protected_regions(existing):
                return _deny_protected(rel)
        return None

    if tool_name == "Bash" and not is_nsit_call:
        cmd = str(tool_input.get("command") or "")
        if cmd:
            if (
                (_BASH_PROTECTED.search(cmd) and _BASH_STORE_WRITES.search(cmd))
                or bash_writes_to_path(cmd, ".claude/nsit/**", root, cwd)
                or bash_writes_to_path(cmd, ".claude/rules/nsit-*.md", root, cwd)
            ):
                return _deny_store()
    return None


# ---- Bash write detection ----------------------------------------------------------------------------


_HEREDOC_START = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_REDIRECT_TARGET = re.compile(r"(?:^|[^0-9&>])(?:1|&)?>>?\|?\s*(['\"]?)([^\s;|&>'\"()]+)\1")
_DD_OF = re.compile(r"\bof=(['\"]?)([^\s;|&'\"]+)\1")
_INPLACE_EDIT = re.compile(
    r"(?:\b(?:sed|perl|ruby)\b(?:.*\s--in-place\b|.*\s-[A-Za-z0-9]*i)|"
    r"\bg?awk\b.*-i\s+inplace)"
)
_SCRIPT_INTERP = re.compile(r"\b(?:python3?(?:\.\d+)?|node|nodejs|ruby|perl|bash|sh)\b")
_SCRIPT_WRITE_CALLS = re.compile(
    r"(?:\b(?:write_text|write_bytes|writelines|writeFileSync|writeFile|appendFileSync|appendFile|"
    r"createWriteStream)\s*\("
    r"|\.\s*write\s*\("
    r"|\bFile\.write\b|\bIO\.write\b"
    r"|\bopen\s*\([^)]*(?:,\s*['\"](?:[wa]|r\+)[b+t]*['\"]|mode\s*=\s*['\"](?:[wa]|r\+))"
    r"|\bfileinput\.input\s*\([^)]*inplace\s*=\s*True"
    r"|\b(?:os|shutil|pathlib\.Path)\s*\.\s*(?:replace|rename|remove|unlink|copy|copy2|copyfile|move)\s*\("
    r"|\.\s*(?:unlink|replace|rename)\s*\()"
)
_QUOTED_STR = re.compile(r"""(['"])([^'"\n]{1,240})\1""")
_DIRECT_MUTATE_PROGS = frozenset({"rm", "rmdir", "unlink", "shred", "truncate", "touch", "patch", "tee"})
_DEST_LAST_PROGS = frozenset({"cp", "mv", "install", "ln", "rsync", "scp"})


def _split_bash_segments(command):
    """Split a Bash string into subcommand segments while keeping heredoc bodies attached to their header line."""
    lines = command.splitlines()
    chunks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _HEREDOC_START.search(line)
        if m:
            delim = m.group(2)
            body = [line]
            i += 1
            while i < len(lines):
                body.append(lines[i])
                if lines[i].strip() == delim:
                    i += 1
                    break
                i += 1
            chunks.append("\n".join(body))
            continue
        chunks.append(line)
        i += 1

    segments = []
    for chunk in chunks:
        if "\n" in chunk:
            # Heredoc chunk: split only the header line before `<<`, keep body on the last header subcommand.
            head, nl, body = chunk.partition("\n")
            parts = _split_line_unquoted(head)
            if parts:
                segments.extend(parts[:-1])
                segments.append(parts[-1] + "\n" + body)
            else:
                segments.append(chunk)
        else:
            segments.extend(_split_line_unquoted(chunk))
    return [s.strip() for s in segments if s.strip()]


def _split_line_unquoted(line):
    """Split one shell line on unquoted `&&`, `||`, `;` and `|`."""
    out = []
    buf = []
    quote = None
    esc = False
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and quote != "'":
            buf.append(ch)
            esc = True
            i += 1
            continue
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if line[i : i + 2] in ("&&", "||"):
            out.append("".join(buf))
            buf = []
            i += 2
            continue
        if ch in (";", "|"):
            out.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        out.append("".join(buf))
    return out


def _matches_target(candidate, glob_pat, root, cwd):
    if not candidate or candidate.startswith(("/dev/", "&")):
        return False
    c = candidate.strip().strip("'\"`,;()")
    if not c or c in (".", "..", "-"):
        return False
    rel = project_rel_path(root, cwd, c)
    if not rel:
        return False
    if path_matches(rel, glob_pat):
        return True
    if c.endswith("/") and path_matches(rel.rstrip("/") + "/_probe", glob_pat):
        return True
    return False


def _safe_tokens(seg_head):
    try:
        return shlex.split(seg_head)
    except ValueError:
        return seg_head.split()


def _segment_writes_to_glob(segment, glob_pat, root, cwd):
    head = segment.split("\n", 1)[0]

    # 1. Shell output redirects (`> path`, `>> path`, `&> path`, `cat <<EOF > path`).
    for m in _REDIRECT_TARGET.finditer(head):
        target = m.group(2)
        if _matches_target(target, glob_pat, root, cwd):
            return True

    # 2. `dd ... of=path`
    for m in _DD_OF.finditer(head):
        if _matches_target(m.group(2), glob_pat, root, cwd):
            return True

    eff_head = _strip_env_prefix(head)
    tokens = _safe_tokens(eff_head)
    if not tokens:
        return False
    while tokens and tokens[0] in ("sudo", "env", "command", "nohup", "time"):
        tokens = tokens[1:]
        while tokens and _ENV_HEAD.match(tokens[0]):
            tokens = tokens[1:]
    if not tokens:
        return False
    prog = os.path.basename(tokens[0])
    non_flags = [t for t in tokens[1:] if not t.startswith("-")]

    # 3. In-place editors: `sed -i`, `perl -pi`, `ruby -pi`, `awk -i inplace`.
    if _INPLACE_EDIT.search(eff_head):
        if any(_matches_target(arg, glob_pat, root, cwd) for arg in non_flags):
            return True

    # 4. Direct mutating utilities: `tee`, `rm`, `truncate`, `touch`, `patch`, `shred`, `unlink`.
    if prog in _DIRECT_MUTATE_PROGS:
        if any(_matches_target(arg, glob_pat, root, cwd) for arg in non_flags):
            return True

    # 5. Copy / move / install: destination is `-t <dir>` or the last positional path argument.
    if prog in _DEST_LAST_PROGS:
        t_dirs = _extract_opts(tokens[1:], "-t") + _extract_opts(tokens[1:], "--target-directory")
        if t_dirs:
            for td in t_dirs:
                if _matches_target(td.rstrip("/") + "/", glob_pat, root, cwd) or _matches_target(
                    td, glob_pat, root, cwd
                ):
                    return True
                for src in non_flags:
                    if src != td and _matches_target(os.path.join(td, os.path.basename(src)), glob_pat, root, cwd):
                        return True
        elif len(non_flags) >= 2:
            dest = non_flags[-1]
            if _matches_target(dest, glob_pat, root, cwd) or _matches_target(
                dest.rstrip("/") + "/", glob_pat, root, cwd
            ):
                return True
            for src in non_flags[:-1]:
                if _matches_target(os.path.join(dest, os.path.basename(src)), glob_pat, root, cwd):
                    return True

    # 6. Git working-tree overwrites: `git checkout -- <path>`, `git restore <path>`, `git rm <path>`.
    if prog == "git" and non_flags:
        gsub = non_flags[0]
        if gsub in ("restore", "rm", "clean", "checkout"):
            if gsub != "checkout" or "--" in tokens or len(non_flags) >= 2:
                if any(_matches_target(arg, glob_pat, root, cwd) for arg in non_flags[1:]):
                    return True

    # 7. Interpreter one-liners (`python3 -c "..."`, `node -e "..."`) and heredocs (`python3 - <<'PY'`).
    if _SCRIPT_INTERP.search(prog):
        # Recurse into `bash -c "..."` / `sh -c "..."`.
        if prog in ("bash", "sh") and "-c" in tokens[1:]:
            idx = tokens.index("-c")
            if idx + 1 < len(tokens) and bash_writes_to_path(tokens[idx + 1], glob_pat, root, cwd):
                return True
        script_blob = "\n".join([segment] + list(tokens[1:]))
        if _SCRIPT_WRITE_CALLS.search(script_blob):
            candidates = list(non_flags) + [m.group(2) for m in _QUOTED_STR.finditer(script_blob)]
            for cand in candidates:
                if _matches_target(cand, glob_pat, root, cwd):
                    return True
                # Also catch joined paths such as Path('generated') / 'prices.py'.
                if "/" not in cand and _matches_target(cand.rstrip("/") + "/", glob_pat, root, cwd):
                    return True

    return False


def bash_writes_to_path(command, glob_pat, root, cwd=None):
    """True when a Bash command writes to or modifies any project path matching `glob_pat`."""
    if not isinstance(command, str) or not command.strip() or not glob_pat:
        return False
    cwd = cwd or root
    segments = _split_bash_segments(command)
    for seg in segments:
        toks = _safe_tokens(seg.split("\n", 1)[0].strip("( )"))
        if toks and toks[0] in ("cd", "pushd") and len(toks) <= 2:
            # Later segments run in that folder: `cd generated && sed -i … prices.py`.
            dest = toks[1] if len(toks) == 2 else "~"
            if dest.startswith(("~", "$", "-")):
                cwd = root  # unknown: a write later still has to name the path from the project root
            else:
                cwd = os.path.normpath(os.path.join(cwd, dest))
            continue
        if _segment_writes_to_glob(seg, glob_pat, root, cwd):
            return True
        if _find_or_xargs_writes(toks, segments, glob_pat, root, cwd):
            return True
    return False


_FIND_EXPR_START = re.compile(r"^(?:-|\(|\)|!)")


def _dir_may_hold(d, glob_pat, root, cwd):
    """Could a file under folder `d` match the guard's glob?"""
    rel = project_rel_path(root, cwd, d.rstrip("/") or ".")
    if rel is None:
        return False
    rel = rel.strip("/")
    if rel in ("", "."):
        return True
    g = glob_pat[2:] if glob_pat.startswith("./") else glob_pat
    return path_matches(rel + "/_probe", glob_pat) or path_matches(rel, glob_pat) or g.startswith(rel + "/")


def _writes(tokens):
    """Does this command (as tokens) write the files it is given?"""
    if not tokens:
        return False
    prog = os.path.basename(tokens[0])
    head = " ".join(tokens)
    return bool(
        prog in _DIRECT_MUTATE_PROGS
        or prog in _DEST_LAST_PROGS
        or _INPLACE_EDIT.search(head)
        or (prog == "git" and len(tokens) > 1 and tokens[1] in ("checkout", "restore", "rm"))
    )


def _find_or_xargs_writes(tokens, segments, glob_pat, root, cwd):
    """`find <dirs> … -delete | -exec <writer> {} …`, and `… | xargs <writer>` fed paths named in the command."""
    if not tokens:
        return False
    prog = os.path.basename(tokens[0])
    if prog == "find":
        starts = []
        for t in tokens[1:]:
            if _FIND_EXPR_START.match(t):
                break
            starts.append(t)
        rest = tokens[1 + len(starts) :]
        writes = "-delete" in rest
        for flag in ("-exec", "-execdir", "-ok", "-okdir"):
            if flag in rest and _writes(rest[rest.index(flag) + 1 :]):
                writes = True
        return writes and any(_dir_may_hold(d, glob_pat, root, cwd) for d in (starts or ["."]))
    if prog == "xargs":
        args = list(tokens[1:])
        while args and args[0].startswith("-"):  # xargs's own options, some with a value
            args = args[2:] if args[0] in ("-n", "-I", "-L", "-P", "-d", "-s", "-E") else args[1:]
        if _writes(args):
            named = [t for seg in segments for t in _safe_tokens(seg.split("\n", 1)[0]) if not t.startswith("-")]
            return any(
                _matches_target(t, glob_pat, root, cwd) or _dir_may_hold(t, glob_pat, root, cwd)
                for t in named
                if "/" in t or os.path.exists(os.path.join(cwd, t))
            )
    return False


# ---- Hand-written CLAUDE.md prohibition discovery (for un-adopted rules) -----------------------------


_HANDWRITTEN_PROHIBITION = re.compile(
    r"^\s*[-*]\s+(?P<text>(?:never|do\s+not|don'?t)\b[^\n]*?\b"
    r"(?:hand[- ]?edit|edit|modify|touch|write(?:\s+to)?|change)\b[^\n]*)",
    re.I,
)
_PATH_TOKEN = re.compile(r"`([A-Za-z0-9_./*-]+)`|\b([A-Za-z0-9_-]+/[A-Za-z0-9_./*-]*)")


def _slug_part(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:24] or "files"


def find_handwritten_path_guards(root):
    """Scan hand-written CLAUDE.md lines (outside nsit's block) for path edit prohibitions."""
    path = claude_md_path(root)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    rel_file = os.path.relpath(path, root).replace("\\", "/")
    # Strip the managed nsit block before scanning.
    span = _managed_span(text)
    if span:
        text = text.replace(span, "")
    return [c for c in (parse_prohibition(line, root, rel_file) for line in text.splitlines()) if c]


def parse_prohibition(raw_line, root, rel_file="CLAUDE.md"):
    """A hand-written "- Never edit files in `generated/` by hand; …" line as a path-guard candidate
    ({slot, text, why, path, location}), or None when the line forbids no edit of a path."""
    m = _HANDWRITTEN_PROHIBITION.match(str(raw_line or ""))
    if not m:
        return None
    body = R.one_line(m.group("text"))
    # Only look for the forbidden target in the prohibition clause (before `;` or `instead`).
    clause = re.split(r"[;:]|\binstead\b", body, maxsplit=1, flags=re.I)[0]
    target_glob = None
    area_name = None
    for pm in _PATH_TOKEN.finditer(clause):
        cand = (pm.group(1) or pm.group(2) or "").strip()
        if not cand or cand.startswith(("-", "/", "~", "..")) or "." not in cand and "/" not in cand:
            continue
        clean = cand[2:] if cand.startswith("./") else cand
        if clean.endswith("/"):
            target_glob = clean + "**"
        elif not any(ch in clean for ch in "*?[") and os.path.isdir(os.path.join(root, clean)):
            target_glob = clean.rstrip("/") + "/**"
        else:
            target_glob = clean
        first_seg = clean.strip("/").split("/", 1)[0]
        area_name = _slug_part(os.path.splitext(first_seg)[0])
        break
    if not target_glob:
        return None
    why = "stated in " + rel_file
    if ";" in body:
        after = R.one_line(body.split(";", 1)[1]).rstrip(".")
        if after:
            why = after
    return {
        "slot": "%s.no-hand-edit" % (area_name or "files"),
        "text": body[: R.TEXT_MAX],
        "why": why[: R.WHY_MAX],
        "path": target_glob,
        "location": "%s:%s" % (rel_file, str(raw_line).strip()[:300]),
    }


def adopted_guard(raw_line, root, breaks=0):
    """The guard an adopted hand-written line carries: a "never edit <path>" line is enforced from the day nsit
    keeps it, starting at `remind` (or `bump` after a break), the way the escalation ladder would have it."""
    cand = parse_prohibition(raw_line, root)
    if cand is None:
        return None
    return {
        "tool": "Edit|Write|NotebookEdit",
        "path": cand["path"],
        "level": "bump" if breaks else "remind",
        "breaks": int(breaks),
    }


# ---- Guard matching, responses & break escalation ----------------------------------------------------


def _tool_matches_guard(guard, tool_name, tool_input, root, cwd):
    if not isinstance(guard, dict):
        return False
    g_path = guard.get("path")
    if g_path:
        if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            fp = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
            rel = project_rel_path(root, cwd, fp)
            return bool(rel and path_matches(rel, g_path))
        if tool_name == "Bash":
            cmd = str(tool_input.get("command") or "")
            return bash_writes_to_path(cmd, g_path, root, cwd)
        return False
    g_cmd = guard.get("cmd")
    if g_cmd and tool_name == "Bash":
        cmd = str(tool_input.get("command") or "")
        if not cmd.strip():
            return False
        segs = [(s.lower(), _strip_env_prefix(s).lower()) for s in _split_bash_segments(cmd) if s.strip()]
        return bool(segs and _cmd_pattern_matches(segs, g_cmd))
    return False


def _turn_matches_prompt(turn, data):
    if not isinstance(turn, dict):
        return False
    pid = str(data.get("prompt_id") or "")
    t_pid = str(turn.get("prompt_id") or "")
    return not (pid and t_pid and pid != t_pid)


def _format_deny_reason(rec, level, names=()):
    rid = rec["id"]
    who = R.one_line(rec.get("who") or R.UNKNOWN)
    when = R.one_line(rec.get("when") or R.UNKNOWN)
    text = R.one_line(rec.get("text") or "").rstrip(".")
    why = R.one_line(rec.get("why") or "")
    why_part = (" Why: %s." % why.rstrip(".")) if why and why != R.NOT_STATED else ""
    if level == "bump":
        tail = (
            "First attempt in this session paused; follow the rule instead, or to allow it once "
            'the person types "allow %s".' % rid
        )
    else:
        tail = 'To allow it once, the person types "allow %s".' % rid
    raw = "Blocked by project record %s (%s, %s): %s.%s %s" % (rid, who, when, text, why_part, tail)
    return sanitize_h5(redact(raw, names))


def _format_notice(rec, action, names=()):
    rid = rec["id"]
    short = R.one_line(rec.get("text") or "")
    if len(short) > 90:
        short = short[:89].rstrip() + "…"
    if action in ("blocked", "bumped"):
        msg = 'nsit: %s by %s (%s). To allow it once, say "allow %s".' % (action, rid, short, rid)
    else:
        msg = "nsit: reminder from %s: %s" % (rid, short)
    return redact(msg, names)


def evaluate_guards(tool_name, tool_input, data, root, cwd, store, st):
    """Evaluate active and hand-written guards on PreToolUse.

    Returns `(hook_output_or_None, state_changed)`.
    """
    state_changed = False
    exists = store.exists()
    names = store.names if exists else ()
    tool_use_id = str(data.get("tool_use_id") or "")
    turn = st.get("turn") if _turn_matches_prompt(st.get("turn"), data) else None

    # 1. Active guarded records in the store (ordered: guarded/newest first; block > bump > remind).
    matched_rec = None
    if exists:
        rep = store.replay()
        rank = {"block": 0, "bump": 1, "remind": 2}
        guarded = [r for r in _order(rep.active(), rep) if isinstance(r.get("guard"), dict) and r.get("guard")]
        guarded.sort(key=lambda r: rank.get((r["guard"].get("level") or "remind"), 2))
        for rec in guarded:
            if _tool_matches_guard(rec["guard"], tool_name, tool_input, root, cwd):
                matched_rec = rec
                break

    if matched_rec is not None:
        rid = matched_rec["id"]
        guard = matched_rec["guard"]
        level = guard.get("level") or "remind"

        # Check user's one-shot `allow <id>` credit in the current turn (only typed by the person).
        if turn is not None:
            credits = dict(turn.get("allow_credits") or {})
            if int(credits.get(rid) or 0) > 0:
                credits[rid] = int(credits[rid]) - 1
                turn["allow_credits"] = credits
                st["turn"] = turn
                return None, True
            if turn.get("override"):
                # Explicit "do it anyway" in the person's typed prompt: allowed, not a break.
                return None, False

        if level == "block":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": _format_deny_reason(matched_rec, "block", names),
                },
                "systemMessage": _format_notice(matched_rec, "blocked", names),
            }, state_changed

        if level == "bump":
            bumped = list(st.get("bumped_ids") or [])
            if rid not in bumped:
                bumped.append(rid)
                st["bumped_ids"] = bumped
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": _format_deny_reason(matched_rec, "bump", names),
                    },
                    "systemMessage": _format_notice(matched_rec, "bumped", names),
                }, True
            # Retry after bump in the same session: allow through with warning, count as break if it runs.
            if tool_use_id:
                pending = dict(st.get("pending_breaks") or {})
                pending[tool_use_id] = {"rid": rid}
                st["pending_breaks"] = pending
                state_changed = True
            warn = redact(
                "Project record %s warning: %s (Why: %s)" % (rid, matched_rec.get("text"), matched_rec.get("why")),
                names,
            )
            return {
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": warn},
                "systemMessage": _format_notice(matched_rec, "reminder", names),
            }, state_changed

        # level == "remind"
        if tool_use_id:
            pending = dict(st.get("pending_breaks") or {})
            pending[tool_use_id] = {"rid": rid}
            st["pending_breaks"] = pending
            state_changed = True
        warn = redact(
            "Project record %s reminder: %s (Why: %s)" % (rid, matched_rec.get("text"), matched_rec.get("why")), names
        )
        return {
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": warn},
            "systemMessage": _format_notice(matched_rec, "reminder", names),
        }, state_changed

    # 2. Lazy check for un-adopted hand-written prohibition lines in CLAUDE.md.
    if turn is not None and turn.get("override"):
        return None, False
    covered_paths = set()
    if exists:
        for r in store.replay().active():
            gp = (r.get("guard") or {}).get("path")
            if gp:
                covered_paths.add(gp)
    for cand in find_handwritten_path_guards(root):
        if cand["path"] in covered_paths:
            continue
        if _tool_matches_guard({"path": cand["path"]}, tool_name, tool_input, root, cwd):
            if tool_use_id:
                pending = dict(st.get("pending_breaks") or {})
                pending[tool_use_id] = {"adopt": cand}
                st["pending_breaks"] = pending
                state_changed = True
            warn = redact("Project rule reminder (CLAUDE.md): %s" % cand["text"], names)
            short = cand["text"][:90] + ("…" if len(cand["text"]) > 90 else "")
            return {
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": warn},
                "systemMessage": redact("nsit: reminder from CLAUDE.md: %s" % short, names),
            }, state_changed

    return None, state_changed


def _next_level(cur_level, new_breaks):
    if new_breaks >= 2 or cur_level in ("bump", "block"):
        return "block"
    return "bump"


def record_guard_break(tool_use_id, session_id, store, st):
    """If `tool_use_id` was a guarded call that nsit let through without permission, record the break."""
    if not tool_use_id or not isinstance(st, dict):
        return False
    pending = st.get("pending_breaks")
    if not isinstance(pending, dict) or tool_use_id not in pending:
        return False
    item = pending.pop(tool_use_id)
    st["pending_breaks"] = pending

    if isinstance(item, dict) and item.get("rid"):
        rid = item["rid"]
        if not store.exists():
            return True
        rep = store.replay()
        rec = rep.get(rid)
        if rec and isinstance(rec.get("guard"), dict):
            g = dict(rec["guard"])
            g["breaks"] = int(g.get("breaks") or 0) + 1
            g["level"] = _next_level(g.get("level") or "remind", g["breaks"])
            store.set(rid, {"guard": g}, session=session_id)
            regenerate(store)
        return True

    if isinstance(item, dict) and isinstance(item.get("adopt"), dict):
        cand = item["adopt"]
        store.add(
            {
                "kind": "rule",
                "slot": cand["slot"],
                "text": cand["text"],
                "why": cand["why"],
                "origin": "adopted",
                "location": cand["location"],
                "guard": {"tool": "Edit|Write|NotebookEdit", "path": cand["path"], "level": "bump", "breaks": 1},
            },
            session=session_id,
        )
        regenerate(store)
        return True

    return True
