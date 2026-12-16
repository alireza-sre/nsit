"""Scoped record matching and factual context rendering (DESIGN.md sections 6-8).

Where each scope reaches Claude:
- `global`             -> CLAUDE.md block (rendered by render.py)
- `paths:<glob>,…`     -> `.claude/rules/nsit-<area>.md`, plus PreToolUse fallback on Write/Edit/NotebookEdit
                          when that rules file hasn't loaded yet in the session
- `tasks:<keyword>,…`  -> UserPromptSubmit `additionalContext` (at most 5 records)
- `commands:<pat>,…`   -> PreToolUse `additionalContext` on Bash (at most 5 records)
"""

import fnmatch
import os
import re

from . import records as R
from .redact import redact
from .render import _order, rule_file_map

CONTEXT_CAP = 1500
MAX_MATCHED = 5

_TASK_FILLER = frozenset(
    {
        "a",
        "an",
        "the",
        "to",
        "for",
        "on",
        "in",
        "of",
        "at",
        "by",
        "with",
        "when",
        "whenever",
        "while",
        "before",
        "after",
        "cut",
        "cutting",
        "prepare",
        "preparing",
        "make",
        "making",
        "run",
        "running",
        "do",
        "doing",
        "create",
        "creating",
        "start",
        "starting",
        "new",
    }
)
_SUBCMD_SPLIT = re.compile(r"\s*(?:&&|\|\||[;|\n])\s*")
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s]*)\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")


def _glob_to_regex(pat):
    """Compile a project-relative path glob (`*`, `**`, `?`, `[...]`) to a regex."""
    pat = pat.strip().replace("\\", "/")
    while pat.startswith("./"):
        pat = pat[2:]
    i, n = 0, len(pat)
    out = ["^"]
    while i < n:
        if pat[i : i + 4] == "/**/":
            out.append("(?:/.*/|/)")
            i += 4
        elif pat[i : i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 3] == "/**" and i + 3 == n:
            out.append("/.*")
            i += 3
        elif pat[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        elif pat[i] == "[":
            j = pat.find("]", i + 1)
            if j == -1:
                out.append(re.escape("["))
                i += 1
            else:
                inner = pat[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                out.append("[" + inner + "]")
                i = j + 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


_GLOB_CACHE = {}


def path_matches(rel_path, glob_pat):
    """True when project-relative POSIX path `rel_path` matches `glob_pat`."""
    rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith(".."):
        return False
    pat = str(glob_pat or "").strip()
    if not pat:
        return False
    rx = _GLOB_CACHE.get(pat)
    if rx is None:
        rx = _GLOB_CACHE.setdefault(pat, _glob_to_regex(pat))
    return bool(rx.match(rel))


def project_rel_path(root, cwd, file_path):
    """Project-relative POSIX path for a tool's file_path, or None when outside root."""
    if not file_path or not isinstance(file_path, str):
        return None
    root_real = os.path.realpath(root)
    base = cwd if cwd and os.path.isabs(cwd) else root_real
    joined = file_path if os.path.isabs(file_path) else os.path.join(base, file_path)
    parent_real = os.path.realpath(os.path.dirname(joined))
    full_real = os.path.normpath(os.path.join(parent_real, os.path.basename(joined)))
    if full_real == root_real:
        return ""
    if not full_real.startswith(root_real + os.sep):
        return None
    return os.path.relpath(full_real, root_real).replace("\\", "/")


def _stem(word):
    w = word.lower()
    if len(w) >= 6 and w.endswith("ing"):
        return w[:-3]
    if len(w) >= 5 and w.endswith("ed"):
        return w[:-2]
    if len(w) >= 5 and w.endswith("es"):
        return w[:-2]
    if len(w) >= 5 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    if len(w) >= 5 and w.endswith("e"):
        return w[:-1]
    return w


def _task_keyword_matches(prompt_low, prompt_words, prompt_stems, keyword):
    kw = keyword.strip().lower()
    if not kw:
        return False
    tokens = _WORD_RE.findall(kw)
    if not tokens:
        return False
    if len(tokens) == 1:
        tok = tokens[0]
        if tok in prompt_words:
            return True
        return len(tok) >= 4 and _stem(tok) in prompt_stems
    # Multi-word keyword (e.g. "cut release" or "cut-release"): match phrase, all tokens, or core nouns.
    phrase_re = r"\b" + r"[\s_-]+".join(map(re.escape, tokens)) + r"\b"
    if re.search(phrase_re, prompt_low):
        return True
    if all((t in prompt_words or (len(t) >= 4 and _stem(t) in prompt_stems)) for t in tokens):
        return True
    core = [t for t in tokens if t not in _TASK_FILLER and len(t) >= 4]
    if core and all((t in prompt_words or _stem(t) in prompt_stems) for t in core):
        return True
    return False


def match_task_records(rep, typed_text, exclude_ids=(), limit=MAX_MATCHED):
    """Active `tasks:` records matching the person's typed prompt, excluding already-reminded ids."""
    if not typed_text:
        return []
    low = typed_text.lower()
    words = set(_WORD_RE.findall(low))
    stems = {_stem(w) for w in words if len(w) >= 4}
    excluded = set(exclude_ids or ())
    matched = []
    for rec in _order(rep.active(), rep):
        if rec["id"] in excluded:
            continue
        kws = [kw for group in R.scopes(rec, "tasks") for kw in group]
        if kws and any(_task_keyword_matches(low, words, stems, kw) for kw in kws):
            matched.append(rec)
            if len(matched) >= limit:
                break
    return matched


def _strip_env_prefix(subcmd):
    s = subcmd.strip()
    while True:
        m = _ENV_ASSIGN.match(s)
        if not m:
            break
        s = s[m.end() :].lstrip()
    return s


def _cmd_pattern_matches(subcmds, pat):
    p = pat.strip().lower()
    if not p:
        return False
    has_glob = any(ch in p for ch in "*?[")
    p_tokens = p.split()
    for raw_sub, eff_sub in subcmds:
        for cand in (eff_sub, raw_sub):
            if not cand:
                continue
            if has_glob:
                if fnmatch.fnmatchcase(cand, p) or fnmatch.fnmatchcase(cand, p + " *"):
                    return True
                first = cand.split()[0] if cand.split() else ""
                if len(p_tokens) == 1 and (
                    fnmatch.fnmatchcase(first, p) or fnmatch.fnmatchcase(os.path.basename(first), p)
                ):
                    return True
            else:
                rx = r"(?:^|[\s/\"'])" + r"\s+".join(map(re.escape, p_tokens)) + r"(?:$|[\s\"';|&])"
                if re.search(rx, cand):
                    return True
    return False


def match_command_records(rep, command, exclude_ids=(), limit=MAX_MATCHED):
    """Active `commands:` records matching any subcommand in a Bash tool call."""
    if not command or not isinstance(command, str):
        return []
    parts = [s.strip().lower() for s in _SUBCMD_SPLIT.split(command) if s.strip()]
    if not parts:
        return []
    subcmds = [(s, _strip_env_prefix(s)) for s in parts]
    excluded = set(exclude_ids or ())
    matched = []
    for rec in _order(rep.active(), rep):
        if rec["id"] in excluded:
            continue
        pats = [p for group in R.scopes(rec, "commands") for p in group]
        if pats and any(_cmd_pattern_matches(subcmds, p) for p in pats):
            matched.append(rec)
            if len(matched) >= limit:
                break
    return matched


def match_path_records(rep, rel_path, loaded_rules=(), exclude_ids=(), limit=MAX_MATCHED):
    """Active `paths:` records matching `rel_path` whose rules file hasn't loaded yet in this session."""
    if not rel_path:
        return []
    excluded = set(exclude_ids or ())
    loaded = set(loaded_rules or ())
    rf_map = rule_file_map(rep)
    matched = []
    for rec in _order(rep.active(), rep):
        rid = rec["id"]
        if rid in excluded:
            continue
        globs = [g for group in R.scopes(rec, "paths") for g in group]
        if not globs or not any(path_matches(rel_path, g) for g in globs):
            continue
        files_for_rec = rf_map.get(rid) or set()
        if files_for_rec and files_for_rec.issubset(loaded):
            continue
        matched.append(rec)
        if len(matched) >= limit:
            break
    return matched


def format_records_context(recs, rep, names=(), header="Relevant project records (nsit):"):
    """Factual context block for matched records, redacted and capped under CONTEXT_CAP chars."""
    if not recs:
        return ""
    lines = [header] if header else []
    total = sum(len(x) + 1 for x in lines)
    for r in recs:
        who = R.one_line(r.get("who") or R.UNKNOWN)
        if r.get("via"):
            who += ", relayed by " + R.one_line(r["via"])
        meta = "%s, %s, %s" % (r.get("kind", "rule"), who, r.get("when", R.UNKNOWN))
        if (r.get("ends") or R.NO_END) != R.NO_END:
            meta += ", until " + R.one_line(r["ends"])
        why = R.one_line(r.get("why") or R.NOT_STATED)
        text = R.one_line(r.get("text") or "")
        line = redact("- Project record %s (%s; why: %s): %s" % (r["id"], meta, why, text), names)
        if lines and total + len(line) + 1 > CONTEXT_CAP:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines) if len(lines) > (1 if header else 0) else ""
