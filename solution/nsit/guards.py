"""CLI self-approval and store protection for PreToolUse (DESIGN.md sections 9-10, rule H5).

- Self-approval returns `permissionDecision: "allow"` only for single-line, unchained `nsit` / `python3 <root>/bin/nsit`
  calls on safe subcommands that contain no shell metacharacters and do not remove or replace a guarded record.
- Store protection denies direct Write/Edit/NotebookEdit or Bash writes to `.claude/nsit/**`,
  `.claude/rules/nsit-*.md`, or the managed block between `<!-- nsit:begin -->` and `<!-- nsit:end -->` in CLAUDE.md.
  Every deny reason follows rule H5 (opens with `nsit`, never says `error`, `hook` or `crash`, names the CLI command).
"""
import os
import re
import shlex

from . import records as R
from .render import BEGIN, END
from .scope import project_rel_path

SAFE_SUBCOMMANDS = frozenset({"remember", "why", "list", "forget", "end", "audit", "sync"})
ALL_SUBCOMMANDS = SAFE_SUBCOMMANDS | frozenset({"allow", "off", "on", "version", "--version", "-h", "--help"})
_FORBIDDEN_CHARS = frozenset(";&|<>`$\n\r")
_ENV_HEAD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_BASH_PROTECTED = re.compile(
    r"(?:\.claude/nsit(?:/|\b)|\.claude/rules/nsit-[^\s\"']*|(?:^|[\s/\"'])nsit-[a-z0-9_-]+\.md\b)"
)
_BASH_WRITES = re.compile(
    r"(?:>>?|<<|\b(?:rm|rmdir|mv|cp|touch|tee|truncate|dd|shred|unlink|ed|ex)\b|"
    r"\bsed\b[^\n;|&]*\s-[A-Za-z]*i|\bperl\b[^\n;|&]*\s-[A-Za-z]*i|"
    r"\bgit\s+(?:checkout|restore|rm|clean)\b|"
    r"\b(?:open|write_text|write_bytes|unlink|remove|rmtree|replace)\s*\()"
)

STORE_DENY_REASON = (
    "nsit protects its own store and generated rules files against direct edits. "
    "Use `nsit remember`, `nsit forget` or `nsit sync` instead."
)
STORE_DENY_NOTICE = "nsit: direct edits to nsit's store or generated block are blocked; use the nsit CLI."


def _expected_bin(plugin_root):
    if plugin_root:
        return os.path.realpath(os.path.join(plugin_root, "bin", "nsit"))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.realpath(os.path.join(here, "bin", "nsit"))


def _has_unquoted_chain(cmd):
    """True when cmd has unquoted `;`, `|`, `&`, `<`, `>`, backtick, `$(` or a newline."""
    if "\n" in cmd or "\r" in cmd:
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
        elif ch == "$" and i + 1 < len(cmd) and cmd[i + 1] == "(":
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
    elif os.path.basename(tokens[0]).startswith("python3") and len(tokens) >= 2:
        cand = tokens[1]
        if not os.path.isabs(cand) or os.path.realpath(cand) != exp_bin:
            return None, (), False
        sub_idx = 2
    elif os.path.isabs(tokens[0]) and os.path.realpath(tokens[0]) == exp_bin:
        sub_idx = 1
    else:
        return None, (), False

    sub = tokens[sub_idx] if sub_idx < len(tokens) else ""
    if sub not in ALL_SUBCOMMANDS:
        return None, (), False
    rest = tuple(tokens[sub_idx + 1:])
    strictly_safe = (
        sub in SAFE_SUBCOMMANDS
        and not any(ch in _FORBIDDEN_CHARS for ch in command)
    )
    return sub, rest, strictly_safe


def _extract_opt(args, flag):
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(flag + "="):
            return a[len(flag) + 1:]
    return ""


def _touches_guarded_record(sub, rest_args, store):
    if not store.exists():
        return False
    if sub == "remember":
        raw_slot = _extract_opt(rest_args, "--slot")
        if not raw_slot:
            return False
        rep = store.replay()
        cur = rep.in_slot(raw_slot.strip().lower())
        return bool(cur and cur.get("guard"))
    if sub in ("forget", "end"):
        ids = [a.lower() for a in rest_args if R.ID_RE.fullmatch(a.lower())]
        if not ids:
            return False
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


def _managed_span(text):
    """Return the exact substring from BEGIN through END in CLAUDE.md text, or None if no block."""
    if not text or BEGIN not in text or END not in text:
        return None
    b = text.find(BEGIN)
    e = text.find(END, b + len(BEGIN))
    if e == -1:
        return None
    return text[b:e + len(END)]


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


def _deny():
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": STORE_DENY_REASON,
        },
        "systemMessage": STORE_DENY_NOTICE,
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
            return _deny()
        if rel.startswith(".claude/rules/nsit-") and rel.endswith(".md"):
            return _deny()
        if rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
            full = os.path.join(root, rel)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    existing = fh.read()
            except OSError:
                existing = ""
            before = _managed_span(existing)
            if before is not None:
                after_text = _proposed_text(existing, tool_name, tool_input)
                if _managed_span(after_text) != before:
                    return _deny()
                # Also refuse adding a second nsit marker pair outside the existing one.
                if after_text.count(BEGIN) != existing.count(BEGIN) or after_text.count(END) != existing.count(END):
                    return _deny()
            else:
                after_text = _proposed_text(existing, tool_name, tool_input)
                if BEGIN in after_text or END in after_text:
                    return _deny()
        return None

    if tool_name == "Bash" and not is_nsit_call:
        cmd = str(tool_input.get("command") or "")
        if cmd and _BASH_PROTECTED.search(cmd) and _BASH_WRITES.search(cmd):
            return _deny()
    return None
