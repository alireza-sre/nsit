"""`nsit hook`: the single entry point for every Claude Code hook event.

No features yet: `_answer` gives no output for any event. Test switches:

- NSIT_PROBE_DIR=<dir>   log each call to <dir>: raw stdin, what nsit printed, the time it took
                         (`elapsed_ms`, from bin/nsit's first line), and any error (type and line only).
                         The harness reads this log to check what nsit gave each event, hook errors and latency.
- NSIT_PROBE_EMIT=<file> answer with test outputs from a JSON file instead (see harness/probe.py).

It never fails: an error goes to stderr as type and line only, and the exit code is always 0.
"""
import json
import os
import sys
import time

# Environment values worth recording; for every other variable only the name is kept.
_ENV_VALUES = (
    "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_PLUGIN_DATA",
    "CLAUDE_ENV_FILE",
    "CLAUDE_EFFORT",
    "CLAUDE_CODE_ENTRYPOINT",
)


def run(t0=None):
    t0 = t0 if t0 is not None else time.perf_counter()
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    probe_dir = os.environ.get("NSIT_PROBE_DIR")
    event, text, error = "unparsed", None, None
    try:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            event = data.get("hook_event_name", "unknown")
        out = _probe_answer(event, data, raw, probe_dir) if probe_dir else None
        if out is None:
            out = _answer(event, data)
        if isinstance(out, (dict, list)):
            text = json.dumps(out)
        elif isinstance(out, str):
            text = out
        if text is not None:
            sys.stdout.write(text)
            sys.stdout.flush()
    except Exception as exc:  # fail open
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        error = "%s at line %d" % (type(exc).__name__, tb.tb_lineno if tb is not None else 0)
        sys.stderr.write("nsit hook error: %s\n" % error)
    if probe_dir:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            _record(probe_dir, event, raw, text, error, elapsed_ms)
        except Exception as exc:
            sys.stderr.write("nsit hook error: probe log: %s\n" % type(exc).__name__)
    return 0


def _answer(event, data):
    """nsit's real answer to one event. No features yet: nothing to say."""
    return None


def _get(data, path):
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _matches(rule, data, raw):
    for path, want in (rule.get("match") or {}).items():
        got = _get(data, path)
        if isinstance(want, str) and not isinstance(got, bool):
            if got is None or want not in str(got):
                return False
        elif got != want:
            return False
    contains = rule.get("contains")
    if contains is not None and contains not in raw:
        return False
    return True


def _probe_answer(event, data, raw, probe_dir):
    """Pick the first matching rule for this event from NSIT_PROBE_EMIT and act on it."""
    spec_path = os.environ.get("NSIT_PROBE_EMIT")
    if not spec_path or not os.path.exists(spec_path):
        return None
    os.makedirs(probe_dir, exist_ok=True)
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    for i, rule in enumerate(spec.get(event) or []):
        if not _matches(rule, data, raw):
            continue
        if rule.get("once"):
            marker = os.path.join(probe_dir, ".once-%s-%d" % (event, i))
            if os.path.exists(marker):
                continue
            open(marker, "w").close()
        write = rule.get("write")
        if write:
            root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
            with open(os.path.join(root, write["path"]), "w", encoding="utf-8") as fh:
                fh.write(write["content"])
        return rule.get("out")
    return None


def _record(probe_dir, event, raw, text, error=None, elapsed_ms=None):
    os.makedirs(probe_dir, exist_ok=True)
    path_entries = os.environ.get("PATH", "").split(os.pathsep)
    root = os.environ.get("CLAUDE_PLUGIN_ROOT", "")
    entry = {
        "event": event,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "python": sys.version.split()[0],
        "env": {k: os.environ[k] for k in _ENV_VALUES if k in os.environ},
        "env_names": sorted(k for k in os.environ if k.startswith(("CLAUDE", "NSIT"))),
        "path_has_plugin_bin": bool(root) and os.path.join(root, "bin") in path_entries,
        "stdin_raw": raw,
        "stdout": text,
        "error": error,
        "elapsed_ms": elapsed_ms,
    }
    name = "%d-%d-%s.json" % (time.time_ns(), os.getpid(), event)
    with open(os.path.join(probe_dir, name), "w", encoding="utf-8") as fh:
        json.dump(entry, fh, indent=2)
