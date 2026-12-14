"""`nsit hook`: the single entry point for every Claude Code hook event.

For now it only has a probe mode, used to learn what Claude Code really sends and accepts:

- NSIT_PROBE_DIR=<dir>   record each call (raw stdin, what was printed, a few env facts) to <dir>.
- NSIT_PROBE_EMIT=<file> a JSON file of test answers per event (see harness/probe.py).

Without NSIT_PROBE_DIR the hook reads its input and exits 0 without printing anything.
It never fails: every error is reported on stderr as type and line only, and the exit code is 0.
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


def run():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        probe_dir = os.environ.get("NSIT_PROBE_DIR")
        if not probe_dir:
            return 0
        os.makedirs(probe_dir, exist_ok=True)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        event = data.get("hook_event_name", "unknown") if isinstance(data, dict) else "unparsed"
        out = _probe_answer(event, data, raw, probe_dir)
        text = None
        if isinstance(out, (dict, list)):
            text = json.dumps(out)
        elif isinstance(out, str):
            text = out
        _record(probe_dir, event, raw, text)
        if text is not None:
            sys.stdout.write(text)
            sys.stdout.flush()
    except Exception as exc:  # fail open
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        line = tb.tb_lineno if tb is not None else 0
        sys.stderr.write("nsit hook error: %s at line %d\n" % (type(exc).__name__, line))
    return 0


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


def _record(probe_dir, event, raw, text):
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
    }
    name = "%d-%d-%s.json" % (time.time_ns(), os.getpid(), event)
    with open(os.path.join(probe_dir, name), "w", encoding="utf-8") as fh:
        json.dump(entry, fh, indent=2)
