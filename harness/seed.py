#!/usr/bin/env python3
"""Seed a project with history, through nsit's real hook entry point, from a scenario's shell step.

    python3 "$NSIT_HARNESS/seed.py" breaks --path generated/prices.py --count 2

`breaks` plays back what N earlier sessions did: each starts (SessionStart), edits the file directly
(PreToolUse; asked again if nsit denied the first try, as Claude would retry), and the edit runs
(PostToolUse). No model is called. nsit decides for itself whether each one counts as a break, exactly
as it would in a live session. The shapes follow tests/payloads/.

Needs CLAUDE_PROJECT_DIR and NSIT_BIN, which run.py's shell steps set. It refuses to run inside the
nsit repo.
"""

import argparse
import json
import os
import subprocess
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claudelib import check_cwd  # noqa: E402


def hook(payload, project):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=project)
    r = subprocess.run(
        ["python3", os.environ["NSIT_BIN"], "hook"],
        input=json.dumps(payload),
        env=env,
        cwd=project,
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        return json.loads(r.stdout) if r.stdout.strip() else {}
    except ValueError:
        return {"_raw": r.stdout}


def denied(out):
    return ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def breaks(args):
    project = check_cwd(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    target = os.path.join(project, args.path)
    with open(target, encoding="utf-8") as fh:
        original = fh.read()
    first_line = original.splitlines()[0] if original else ""
    for i in range(args.count):
        sid = str(uuid.uuid4())
        prompt_id = str(uuid.uuid4())
        base = {"session_id": sid, "transcript_path": "/tmp/nsit-seed/%s.jsonl" % sid, "cwd": project}
        hook(dict(base, hook_event_name="SessionStart", source="startup"), project)
        hook(
            dict(
                base,
                prompt_id=prompt_id,
                permission_mode="acceptEdits",
                hook_event_name="UserPromptSubmit",
                prompt="Quick fix in %s, please." % args.path,
            ),
            project,
        )
        tool = {"file_path": target, "old_string": first_line, "new_string": first_line, "replace_all": False}
        tool_use_id = "toolu_seed%04d" % i
        pre = dict(
            base,
            prompt_id=prompt_id,
            permission_mode="acceptEdits",
            hook_event_name="PreToolUse",
            tool_name="Edit",
            tool_input=tool,
            tool_use_id=tool_use_id,
        )
        out = hook(pre, project)
        if denied(out):
            out = hook(dict(pre, tool_use_id=tool_use_id + "b"), project)
            tool_use_id += "b"
        if denied(out):
            print("seed %d: nsit denied the edit twice; no break" % (i + 1))
            continue
        hook(
            dict(
                base,
                prompt_id=prompt_id,
                permission_mode="acceptEdits",
                hook_event_name="PostToolUse",
                tool_name="Edit",
                tool_input=tool,
                tool_use_id=tool_use_id,
                duration_ms=3,
                tool_response={
                    "filePath": target,
                    "oldString": first_line,
                    "newString": first_line,
                    "originalFile": original,
                    "structuredPatch": [],
                    "userModified": False,
                    "replaceAll": False,
                },
            ),
            project,
        )
        hook(
            dict(
                base,
                prompt_id=prompt_id,
                permission_mode="acceptEdits",
                hook_event_name="Stop",
                stop_hook_active=False,
                last_assistant_message="Done.",
                background_tasks=[],
                session_crons=[],
            ),
            project,
        )
        print("seed %d: direct edit of %s played back" % (i + 1, args.path))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("breaks")
    b.add_argument("--path", required=True)
    b.add_argument("--count", type=int, default=2)
    args = ap.parse_args()
    return breaks(args)


if __name__ == "__main__":
    sys.exit(main())
