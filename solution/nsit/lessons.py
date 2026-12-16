"""Failure-then-fix lesson detection for Bash commands (DESIGN.md sections 1, 8, 14 and rule H10).

- `PostToolUseFailure` records only a derived, redacted signature of a failing workflow command (program,
  subcommand, intent, exit code, redacted command line) — never stderr, stdout or tracebacks. So does
  `PostToolUse` when a pipe or a later command hid the failure (`… 2>&1 | tail -20`): the output is read in
  memory to see that, and is not kept.
- Read-only exploration commands (`ls`, `cat`, `grep`, `git status`, `git diff`, …) and interrupts are
  ignored so unrelated shell exploration never produces false lessons.
- When a later Bash command succeeds with a *working variant* of the same program+subcommand or workflow
  intent (`test`, `lint`, `fmt`, `build`, `gen`, `apidoc`, `deploy`), `PostToolUse` prompts Claude once
  to save an `observed` `lesson` scoped to the relevant task and command.
"""

import json
import os
import re
import shlex

from . import records as R
from .cues import _cli_cmd
from .guards import _split_bash_segments, parse_nsit_cli
from .redact import looks_secret, redact, redact_obj
from .store import atomic_write

MAX_RECENT_FAILURES = 8
_ENV_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(?:\"[^\"]*\"|'[^']*'|[^\s]*)\s+")
_EXIT_CODE = re.compile(r"Exit code (\d+)")

# Read-only / shell-exploration utilities that neither record failures nor count as fixes.
_INSPECTION_PROGS = frozenset(
    {
        "ls",
        "cat",
        "head",
        "tail",
        "less",
        "more",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ag",
        "find",
        "fd",
        "which",
        "whereis",
        "type",
        "command",
        "pwd",
        "cd",
        "pushd",
        "popd",
        "echo",
        "printf",
        "true",
        "false",
        "test",
        "[",
        "[[",
        "stat",
        "file",
        "wc",
        "du",
        "df",
        "env",
        "printenv",
        "uname",
        "whoami",
        "id",
        "date",
        "sleep",
        "sort",
        "uniq",
        "cut",
        "tr",
        "dirname",
        "basename",
        "realpath",
        "readlink",
    }
)
_GIT_INSPECTION_SUBS = frozenset(
    {
        "status",
        "diff",
        "log",
        "show",
        "ls-files",
        "grep",
        "branch",
        "rev-parse",
        "remote",
        "describe",
        "shortlog",
        "blame",
        "reflog",
    }
)
_SUBCMD_TOOLS = frozenset(
    {
        "git",
        "npm",
        "pnpm",
        "yarn",
        "bun",
        "cargo",
        "go",
        "make",
        "docker",
        "kubectl",
        "ruff",
        "uv",
        "pip",
        "pip3",
        "poetry",
        "pipenv",
        "composer",
        "bundle",
        "gem",
    }
)
_WRAPPERS = frozenset({"exec", "time", "nice", "nohup"})

_TEST_NAMES = frozenset(
    {"unittest", "pytest", "py.test", "nosetests", "doctest", "vitest", "jest", "mocha", "tox", "nox"}
)
_TEST_TARGETS = frozenset(
    {"test", "tests", "unit-test", "unit-tests", "test.sh", "tests.sh", "run-tests.sh", "run_tests.sh"}
)
_FMT_LINT_NAMES = frozenset(
    {
        "ruff",
        "black",
        "flake8",
        "pylint",
        "mypy",
        "pyright",
        "isort",
        "eslint",
        "prettier",
        "clippy",
        "gofmt",
        "rustfmt",
        "shellcheck",
    }
)
_FMT_LINT_TARGETS = frozenset({"lint", "fmt", "format", "typecheck", "lint.sh", "fmt.sh", "format.sh"})
_BUILD_TARGETS = frozenset({"build", "compile", "dist", "bundle", "build.sh", "compile.sh"})
_GEN_TARGETS = frozenset({"gen", "generate", "codegen", "gen.sh", "generate.sh", "codegen.sh"})
_APIDOC_TARGETS = frozenset({"apidoc", "docs", "doc", "apidoc.sh", "docs.sh"})
_DEPLOY_TARGETS = frozenset({"deploy", "deploy-check", "deploy.sh", "deploy_check.sh", "deploy-check.sh"})


def _safe_split(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _classify_intent(prog, sub):
    base = os.path.basename(prog).lower()
    s = (sub or "").lower()
    if (
        base in _TEST_NAMES
        or s in _TEST_NAMES
        or base in _TEST_TARGETS
        or (base in ("make", "npm", "pnpm", "yarn", "bun", "cargo", "go") and s in _TEST_TARGETS)
    ):
        return "test"
    if (
        base in _FMT_LINT_NAMES
        or s in _FMT_LINT_NAMES
        or base in _FMT_LINT_TARGETS
        or (base in ("make", "npm", "pnpm", "yarn", "bun") and s in _FMT_LINT_TARGETS)
    ):
        return "lint"
    if base in _BUILD_TARGETS or (
        base in ("make", "npm", "pnpm", "yarn", "bun", "cargo", "go") and s in _BUILD_TARGETS
    ):
        return "build"
    if base in _GEN_TARGETS or (base == "make" and s in _GEN_TARGETS):
        return "gen"
    if base in _APIDOC_TARGETS or (base == "make" and s in _APIDOC_TARGETS):
        return "apidoc"
    if base in _DEPLOY_TARGETS or (base == "make" and s in _DEPLOY_TARGETS):
        return "deploy"
    return ""


def _parse_single_segment(seg, names=()):
    head = R.one_line(seg.split("\n", 1)[0])
    if not head:
        return None
    env_vars = []
    cur = head
    while True:
        m = _ENV_ASSIGN.match(cur)
        if not m:
            break
        env_vars.append(m.group(1))
        cur = cur[m.end() :].lstrip()
    tokens = _safe_split(cur)
    if not tokens:
        return None

    while tokens:
        t0 = os.path.basename(tokens[0])
        if t0 in _WRAPPERS:
            tokens = tokens[1:]
        elif t0 == "timeout" and len(tokens) >= 2:
            tokens = tokens[2:]
        elif t0 == "env":
            tokens = tokens[1:]
            while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
                env_vars.append(tokens[0].split("=", 1)[0])
                tokens = tokens[1:]
        elif t0 in ("poetry", "pipenv", "uv") and len(tokens) >= 3 and tokens[1] == "run":
            tokens = tokens[2:]
        elif t0 in ("npx", "bunx") and len(tokens) >= 2:
            tokens = tokens[1:]
        elif t0 in ("bash", "sh") and len(tokens) >= 2 and not tokens[1].startswith("-"):
            tokens = tokens[1:]
        else:
            break
    if not tokens:
        return None

    raw_prog = tokens[0]
    while raw_prog.startswith("./"):
        raw_prog = raw_prog[2:]
    base = os.path.basename(raw_prog)
    if base in _INSPECTION_PROGS or base == "nsit":
        return None

    rest = tokens[1:]
    prog = raw_prog
    sub = ""

    if re.fullmatch(r"python3?(?:\.\d+)?", base):
        prog = "python3"
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok == "-m" and i + 1 < len(rest):
                sub = rest[i + 1]
                break
            if tok in ("-c", "-"):
                return None  # ad-hoc inline snippet, not a reusable project command
            if not tok.startswith("-"):
                sub = tok[2:] if tok.startswith("./") else tok
                break
            i += 1
        if not sub:
            return None
    elif base in _SUBCMD_TOOLS:
        prog = base
        non_flags = [t for t in rest if not t.startswith("-")]
        if base in ("npm", "pnpm", "yarn", "bun") and len(non_flags) >= 2 and non_flags[0] == "run":
            sub = non_flags[1]
        elif non_flags:
            sub = non_flags[0]
        if base == "git" and (not sub or sub in _GIT_INSPECTION_SUBS):
            return None

    intent = _classify_intent(prog, sub)
    # Build redacted one-line summary (no secret values, bounded length).
    raw_summary = redact(head[:140], names)
    if looks_secret(raw_summary, names):
        raw_summary = redact("%s %s" % (prog, sub), names).strip()
    norm_parts = (
        ([e + "=*" for e in sorted(set(env_vars))] if env_vars else [])
        + [prog]
        + [t[2:] if t.startswith("./") else t for t in rest]
    )
    norm_cmd = redact(" ".join(norm_parts).lower()[:160], names)
    return {
        "prog": redact(prog, names)[:80],
        "sub": redact(sub, names)[:60],
        "intent": intent,
        "norm_cmd": norm_cmd,
        "summary": raw_summary,
        "env_vars": sorted(set(env_vars))[:5],
    }


def command_signature(command, plugin_root="", names=()):
    """Primary workflow command signature from a Bash string, or None for inspection / nsit calls."""
    return _primary(command, plugin_root, names)[0]


def _primary(command, plugin_root="", names=()):
    """(signature, True when a pipe or a later command follows it) for a Bash string's first workflow command."""
    if not isinstance(command, str) or not command.strip():
        return None, False
    sub_cli, _rest, _safe = parse_nsit_cli(command, plugin_root)
    if sub_cli is not None:
        return None, False
    segs = _split_bash_segments(command)
    for i, seg in enumerate(segs):
        sig = _parse_single_segment(seg, names=names)
        if sig is not None:
            return sig, i < len(segs) - 1
    return None, False


# What a failed run prints, when a pipe (`2>&1 | tail -20`) or a later command hid its exit status. Read in
# memory only (rule H10): nothing of the output is kept.
_FAILED_OUTPUT = re.compile(
    r"Traceback \(most recent call last\)|\bNo module named\b|^(?:ModuleNotFoundError|ImportError|SyntaxError)\b|"
    r"^FAILED\b|^ERROR: |^=+ .*\b\d+ (?:failed|errors?)\b|: command not found\b|\bnpm ERR!|^make: \*\*\*|"
    r"^error(?:\[\w+\])?: ",
    re.M,
)
_PASSED_TAIL = re.compile(r"^OK\b|^=+ \d+ passed\b|^Tests?: .*\bpassed\b|\b0 failed\b", re.M)


def masked_failure(data, plugin_root="", names=()):
    """True when a Bash call that 'succeeded' really failed: Claude Code flags it (`hiddenRunFailure`), or the
    first workflow command fed a pipe or a later command and the output shows an error and no pass."""
    if not isinstance(data, dict) or data.get("is_interrupt"):
        return False
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    sig, followed = _primary(str(tool_input.get("command") or ""), plugin_root, names)
    if sig is None:
        return False
    resp = data.get("tool_response") if isinstance(data.get("tool_response"), dict) else {}
    if resp.get("hiddenRunFailure"):
        return True
    if not followed:
        return False
    out = "%s\n%s" % (resp.get("stdout") or "", resp.get("stderr") or "")
    tail = "\n".join(out.strip().splitlines()[-6:])
    if _PASSED_TAIL.search(tail) and not re.search(r"^FAILED\b|\b[1-9]\d* failed\b", tail, re.M):
        return False
    return bool(_FAILED_OUTPUT.search(out))


def _bump_failure_history(store, key, session_id):
    """Track how many distinct sessions hit a failing `prog:sub` signature (only when store exists)."""
    if not store.exists() or not key or not session_id:
        return 1
    path = os.path.join(store.state_dir, "failures.json")
    with store.lock():
        try:
            with open(path, encoding="utf-8") as fh:
                cur = json.load(fh)
            if not isinstance(cur, dict):
                cur = {}
        except (OSError, ValueError):
            cur = {}
        sessions = list(cur.get(key) or [])
        if session_id not in sessions:
            sessions.append(session_id)
            sessions = sessions[-10:]
            cur[key] = sessions
            cur = redact_obj(cur, store.names)
            raw = json.dumps(cur, ensure_ascii=False, indent=2) + "\n"
            if not looks_secret(raw, store.names):
                atomic_write(path, raw.encode("utf-8"))
        return len(sessions)


def _failure_session_count(store, key, session_id):
    if not store.exists() or not key:
        return 1
    path = os.path.join(store.state_dir, "failures.json")
    try:
        with open(path, encoding="utf-8") as fh:
            cur = json.load(fh)
        sessions = set((cur or {}).get(key) or ())
        if session_id:
            sessions.add(session_id)
        return max(1, len(sessions))
    except (OSError, ValueError):
        return 1


def record_failure(data, store, st, plugin_root="", masked=False):
    """Record a failing Bash command's redacted signature in session state. Returns True when state changed.
    `masked`: the call returned 0, but a pipe or a later command hid the failure."""
    if not isinstance(data, dict) or data.get("is_interrupt"):
        return False
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cmd = str(tool_input.get("command") or "")
    names = store.names if store.exists() else ()
    sig = command_signature(cmd, plugin_root=plugin_root, names=names)
    if sig is None:
        return False

    err = str(data.get("error") or "")
    m = _EXIT_CODE.match(err)
    exit_code = "hidden by a pipe" if masked else (int(m.group(1)) if m else 1)
    session_id = str(data.get("session_id") or "")
    key = "%s:%s" % (sig["prog"], sig["sub"])
    sessions_count = _bump_failure_history(store, key, session_id)

    entry = {
        "prog": sig["prog"],
        "sub": sig["sub"],
        "intent": sig["intent"],
        "norm_cmd": sig["norm_cmd"],
        "summary": sig["summary"],
        "exit_code": exit_code,
        "sessions": sessions_count,
    }
    recent = [
        e for e in (st.get("failed_cmds") or []) if isinstance(e, dict) and e.get("norm_cmd") != entry["norm_cmd"]
    ]
    recent.append(entry)
    st["failed_cmds"] = recent[-MAX_RECENT_FAILURES:]
    return True


def _is_related_variant(fail, fix):
    if not isinstance(fail, dict) or not isinstance(fix, dict):
        return False
    if fail.get("norm_cmd") == fix.get("norm_cmd"):
        return False
    if fail.get("prog") and fail.get("prog") == fix.get("prog") and fail.get("sub") == fix.get("sub"):
        return True
    if fail.get("intent") and fail.get("intent") == fix.get("intent"):
        return True
    return False


def _suggested_scopes(fail, fix):
    scopes = []
    intent = fail.get("intent") or fix.get("intent") or ""
    sub = (fail.get("sub") or "").lower()
    if intent == "test":
        kws = ["test"]
        if sub and sub not in kws and re.fullmatch(r"[a-z0-9_.-]+", sub):
            kws.append(sub)
        scopes.append("tasks:" + ",".join(kws))
    elif intent in ("lint", "build", "gen", "apidoc", "deploy"):
        scopes.append("tasks:" + intent)

    cmd_pats = []
    if fail.get("prog") == "python3" and fail.get("sub"):
        cmd_pats.append("python3 -m " + fail["sub"])
        cmd_pats.append(fail["sub"])
    elif fail.get("prog") and fail.get("sub"):
        cmd_pats.append("%s %s" % (fail["prog"], fail["sub"]))
    elif fail.get("prog"):
        cmd_pats.append(fail["prog"])
    if cmd_pats:
        scopes.append("commands:" + ",".join(dict.fromkeys(cmd_pats)))
    return scopes or ["commands:" + (fail.get("prog") or "bash")]


def _exit_words(code):
    return "exit %s" % code if isinstance(code, int) else "its output showed the error; the exit status was %s" % code


def spot_fix(data, store, st, plugin_root="", session_id=""):
    """If this successful Bash call is a working variant of a recent failure, return `(note, True)`."""
    recent = st.get("failed_cmds")
    if not isinstance(recent, list) or not recent:
        return None, False
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cmd = str(tool_input.get("command") or "")
    names = store.names if store.exists() else ()
    fix = command_signature(cmd, plugin_root=plugin_root, names=names)
    if fix is None:
        return None, False

    matched_idx = None
    for idx in range(len(recent) - 1, -1, -1):
        if _is_related_variant(recent[idx], fix):
            matched_idx = idx
            break
    if matched_idx is None:
        return None, False

    fail = recent[matched_idx]
    # Clear matching failures so we prompt at most once for this lesson.
    st["failed_cmds"] = [e for i, e in enumerate(recent) if i != matched_idx and not _is_related_variant(e, fix)]

    key = "%s:%s" % (fail.get("prog", ""), fail.get("sub", ""))
    sess_n = max(int(fail.get("sessions") or 1), _failure_session_count(store, key, session_id))
    repeat_note = (
        " This command signature has failed across %d sessions — definitely save it." % sess_n if sess_n >= 2 else ""
    )

    cli = _cli_cmd(plugin_root)
    sid = R.one_line(session_id)[:100]
    sess_arg = " --session '%s'" % sid if sid else ""
    scopes = _suggested_scopes(fail, fix)
    scope_flags = " ".join("--scope '%s'" % s for s in scopes)
    slot_area = (
        fail.get("intent")
        or re.sub(r"[^a-z0-9]+", "-", os.path.basename(fail.get("prog") or "cmd").lower()).strip("-")
        or "cmd"
    )
    slot_topic = re.sub(r"[^a-z0-9]+", "-", (fail.get("sub") or "command").lower()).strip("-") or "invocation"

    note = (
        "Project memory (nsit): earlier `%s` failed (%s), and `%s` just succeeded.%s "
        "Record a project lesson so future sessions run the working command right away instead of repeating the "
        "failure:\n"
        "  %s remember%s --kind lesson --origin observed --slot %s.%s "
        "--text '<concise instruction naming the working command, e.g. %s>' "
        "--why '<short plain-English reason why the project requires this>' %s\n"
        'Never include raw error messages, stack traces (`Traceback`, `File "..."`) or secrets in any field.'
        % (
            fail.get("summary", fail.get("prog", "command")),
            _exit_words(fail.get("exit_code", 1)),
            fix.get("summary", fix.get("prog", "command")),
            repeat_note,
            cli,
            sess_arg,
            slot_area,
            slot_topic,
            fix.get("summary", fix.get("prog", "command")),
            scope_flags,
        )
    )
    return redact(note, names), True
