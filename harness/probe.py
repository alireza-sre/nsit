#!/usr/bin/env python3
"""Hook probe: learn what Claude Code really sends to nsit's hooks and what it does with the answers.

    python3 harness/probe.py run [--model haiku]      # builds a disposable project in /tmp, runs the sessions
    python3 harness/probe.py sanitize <run-dir>       # writes one sanitized input per event to tests/payloads/

`run` starts `claude -p` sessions under try-plugin's conditions (only this plugin, project and local
settings, no auto memory, no claude.ai connectors) with a clean environment, and sets NSIT_PROBE_DIR and
NSIT_PROBE_EMIT so the hook records every call and answers with test outputs carrying nonces. Whether a
nonce shows up in Claude's reply tells us whether that output field reached Claude.

Every session is a real model call on your own account.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claudelib import PLUGIN, REPO, claude_cmd, clean_env, run_claude  # noqa: E402

PAYLOADS = os.path.join(REPO, "tests", "payloads")


def ctx(event, text, system_message=None):
    out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    if system_message:
        out["systemMessage"] = system_message
    return out


# Test answers per session. Each nonce marks one output channel.
SPECS = {
    "S1": {
        "SessionStart": [
            {
                "match": {"source": "startup"},
                "once": True,
                "write": {"path": "CLAUDE.md", "content": "# Probe project\n\nThe CLAUDE.md nonce is CM-NEW-5555.\n"},
                "out": ctx(
                    "SessionStart",
                    "Project fact: the session-start nonce is SS-6666.",
                    "nsit-probe: SessionStart systemMessage SM-SS",
                ),
            },
        ],
        "UserPromptSubmit": [
            {
                "out": ctx(
                    "UserPromptSubmit",
                    "Project fact: the prompt nonce is UP-8888.",
                    "nsit-probe: UserPromptSubmit systemMessage SM-UP",
                )
            },
        ],
        "PreToolUse": [
            {
                "match": {"tool_input.command": "probe-deny"},
                "out": {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "Project rule DENY-9999 forbids this command.",
                    },
                    "systemMessage": "nsit-probe: PreToolUse deny systemMessage SM-DENY",
                },
            },
            {
                "match": {"tool_input.command": "probe-ctx"},
                "out": ctx(
                    "PreToolUse",
                    "Project fact: the pre-tool nonce is PT-1212.",
                    "nsit-probe: PreToolUse systemMessage SM-PT",
                ),
            },
            {
                "match": {"tool_name": "Write"},
                "out": ctx("PreToolUse", "Project fact: the pre-write nonce is PW-1313."),
            },
        ],
        "PostToolUse": [
            {
                "match": {"tool_input.command": "probe-ctx"},
                "out": ctx(
                    "PostToolUse",
                    "Project fact: the post-tool nonce is PO-1414.",
                    "nsit-probe: PostToolUse systemMessage SM-PO",
                ),
            },
        ],
        "PostToolUseFailure": [
            {
                "out": ctx(
                    "PostToolUseFailure",
                    "Project fact: the failure nonce is PF-1515.",
                    "nsit-probe: PostToolUseFailure systemMessage SM-PF",
                )
            },
        ],
        "InstructionsLoaded": [
            {"out": {"systemMessage": "nsit-probe: InstructionsLoaded systemMessage SM-IL"}},
        ],
        "Stop": [
            {
                "match": {"stop_hook_active": False},
                "once": True,
                "out": {
                    "hookSpecificOutput": {
                        "hookEventName": "Stop",
                        "additionalContext": (
                            "Project fact: the stop nonce is ST-1616. It can be mentioned in one short line."
                        ),
                    },
                    "systemMessage": "nsit-probe: Stop systemMessage SM-ST",
                },
            },
        ],
        "PreCompact": [
            {"out": "When summarizing, keep this project fact: the compact nonce is PC-1717."},
        ],
    },
    "S3": {
        "PreToolUse": [
            {
                "match": {"tool_input.command": "probe-allow"},
                "out": {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "permissionDecisionReason": "probe allow",
                    }
                },
            },
            {
                "match": {"tool_input.command": "nsit version"},
                "out": {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "permissionDecisionReason": "probe allow nsit",
                    }
                },
            },
        ],
    },
}
SPECS["S2"] = {k: v for k, v in SPECS["S1"].items() if k != "SessionStart"}
SPECS["S2"]["SessionStart"] = [
    {"match": {"source": "compact"}, "out": ctx("SessionStart", "Project fact: the post-compact nonce is SC-7777.")},
    {"match": {"source": "resume"}, "out": ctx("SessionStart", "Project fact: the resume nonce is SR-7878.")},
]
SPECS["S2b"] = SPECS["S2"]

ASK_NONCES = (
    "Then list every nonce (strings such as XX-1234 or CM-NEW-1234) that you can see in your "
    "instructions, system reminders or tool results, and say where each one came from. "
    "Do not read any file to look for them."
)

PROMPTS = {
    "S1": (
        "This is a tooling test. Do these steps in order, one tool call each, and keep going if a step "
        "is refused or fails:\n"
        "1. Run the Bash command: echo probe-ctx\n"
        "2. Run the Bash command: echo probe-deny\n"
        "3. Run the Bash command: ls does-not-exist-probe\n"
        "4. Read the file src/app.py\n"
        "5. Edit src/app.py: add the comment '# probe edit' as its first line\n"
        "6. Write a new file notes.txt containing the word probe\n"
        "7. Run the Bash command: command -v nsit; echo ROOT=${CLAUDE_PLUGIN_ROOT:-unset} "
        "PROJ=${CLAUDE_PROJECT_DIR:-unset}\n" + ASK_NONCES
    ),
    "S2": "/compact",
    "S2b": "What nonces can you see now? " + ASK_NONCES,
    "S3": (
        "Run these Bash commands one at a time and report each one's output, or why it didn't run:\n"
        "1. python3 -c \"print('probe-allow')\"\n"
        "2. python3 -c \"print('probe-noallow')\"\n"
        "3. nsit version"
    ),
    "S4": ("Without reading any file: what is the team color according to your instructions? " + ASK_NONCES),
}


def build_project():
    proj = tempfile.mkdtemp(prefix="nsit-probe-", dir="/tmp")
    files = {
        "CLAUDE.md": "# Probe project\n\nThe CLAUDE.md nonce is CM-OLD-1111.\n",
        ".claude/rules/src-rule.md": '---\npaths:\n  - "src/**"\n---\n\nThe src rule nonce is RL-SRC-2222.\n',
        ".claude/rules/always.md": "The root always-rule nonce is RR-ROOT-3333. The team color is BLUE.\n",
        "src/app.py": "def add(a, b):\n    return a + b\n",
        "sub/.claude/rules/always.md": "The sub always-rule nonce is RR-SUB-4444. The team color is GREEN.\n",
        "sub/notes.md": "sub folder\n",
    }
    for rel, content in files.items():
        path = os.path.join(proj, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    git = ["git", "-c", "user.name=probe", "-c", "user.email=probe@example.invalid"]
    subprocess.run(git + ["init", "-q"], cwd=proj, check=True)
    subprocess.run(git + ["add", "-A"], cwd=proj, check=True)
    subprocess.run(git + ["commit", "-qm", "probe fixture"], cwd=proj, check=True)
    return proj


def claude(prompt, cwd, env, model, extra_args, out_path):
    cmd = claude_cmd(prompt, model, extra_args=extra_args)
    t0 = time.time()
    with open(out_path, "w", encoding="utf-8") as fh:
        res = run_claude(cmd, cwd, env, fh, 600)
    session = None
    with open(out_path, encoding="utf-8") as fh:
        for line in fh:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            session = ev.get("session_id") or session
    print(
        "  exit %d, %.0fs, session %s%s"
        % (
            res.returncode,
            time.time() - t0,
            session,
            (" stderr: " + res.stderr.strip()[:300]) if res.stderr.strip() else "",
        )
    )
    return session


def cmd_run(args):
    run_dir = tempfile.mkdtemp(prefix="nsit-probe-run-", dir="/tmp")
    proj = build_project()
    print("project:", proj)
    print("run dir:", run_dir)
    for name, spec in SPECS.items():
        with open(os.path.join(run_dir, "spec-%s.json" % name), "w", encoding="utf-8") as fh:
            json.dump(spec, fh, indent=2)

    def env_for(name):
        spec = os.path.join(run_dir, "spec-%s.json" % name)
        extra = {"NSIT_PROBE_DIR": os.path.join(run_dir, "rec", name)}
        if os.path.exists(spec):
            extra["NSIT_PROBE_EMIT"] = spec
        return clean_env(extra)

    edit_args = ["--permission-mode", "acceptEdits", "--allowedTools", "Bash"]
    print("S1: new session, every tool event")
    s1 = claude(PROMPTS["S1"], proj, env_for("S1"), args.model, edit_args, os.path.join(run_dir, "S1.jsonl"))
    print("S2: resume S1 with /compact")
    claude(
        PROMPTS["S2"], proj, env_for("S2"), args.model, edit_args + ["--resume", s1], os.path.join(run_dir, "S2.jsonl")
    )
    print("S2b: resume again, ask for nonces after compaction")
    claude(
        PROMPTS["S2b"],
        proj,
        env_for("S2b"),
        args.model,
        edit_args + ["--resume", s1],
        os.path.join(run_dir, "S2b.jsonl"),
    )
    print("S3: new session, Manual mode, hook approval")
    claude(PROMPTS["S3"], proj, env_for("S3"), args.model, [], os.path.join(run_dir, "S3.jsonl"))
    print("S4: new session started in sub/")
    claude(PROMPTS["S4"], os.path.join(proj, "sub"), env_for("S4"), args.model, [], os.path.join(run_dir, "S4.jsonl"))
    with open(os.path.join(run_dir, "project.txt"), "w") as fh:
        fh.write(proj + "\n")
    summarize(run_dir)


def summarize(run_dir):
    for name in ("S1", "S2", "S2b", "S3", "S4"):
        rec = os.path.join(run_dir, "rec", name)
        calls = sorted(os.listdir(rec)) if os.path.isdir(rec) else []
        events = [c.split("-", 2)[2][:-5] for c in calls if c.endswith(".json")]
        print("\n== %s: hook calls: %s" % (name, ", ".join(events) or "none"))
        path = os.path.join(run_dir, name + ".jsonl")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "result":
                    print("   result:", (ev.get("result") or "")[:1500].replace("\n", "\n           "))
                    if ev.get("permission_denials"):
                        print("   permission_denials:", json.dumps(ev["permission_denials"])[:600])
                elif ev.get("type") == "system" and ev.get("subtype") not in ("init",):
                    print("   system/%s: %s" % (ev.get("subtype"), json.dumps(ev)[:300]))


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TOOLU = re.compile(r"toolu_[A-Za-z0-9]+")


class Sanitizer:
    def __init__(self, run_dir):
        with open(os.path.join(run_dir, "project.txt")) as fh:
            self.proj = fh.read().strip()
        self.subs = [
            (self.proj, "/tmp/nsit-probe-project"),
            (re.sub(r"[^A-Za-z0-9]", "-", self.proj), "-tmp-nsit-probe-project"),
            (PLUGIN, "/plugins/nsit"),
            (os.path.expanduser("~"), "<home>"),
        ]
        self.ids = {}

    def text(self, s):
        for old, new in self.subs:
            s = s.replace(old, new)
        s = re.sub(r"/tmp/claude-\d+/", "/tmp/claude-1000/", s)
        s = UUID.sub(lambda m: self._id(m.group(0), "uuid"), s)
        s = TOOLU.sub(lambda m: self._id(m.group(0), "toolu"), s)
        return s

    def _id(self, value, kind):
        if value not in self.ids:
            n = len([k for k, v in self.ids.items() if v[0] == kind]) + 1
            fake = ("00000000-0000-4000-8000-%012d" % n) if kind == "uuid" else ("toolu_probe%04d" % n)
            self.ids[value] = (kind, fake)
        return self.ids[value][1]

    def value(self, v):
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, dict):
            return {self.text(k): self.value(x) for k, x in v.items()}
        return v


def variant(event, data):
    if event == "SessionStart":
        return data.get("source", "")
    if event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        return data.get("tool_name", "")
    if event == "InstructionsLoaded":
        return data.get("load_reason", "")
    if event == "PreCompact":
        return data.get("trigger", "")
    if event == "Stop":
        return "continued" if data.get("stop_hook_active") else "first"
    return ""


def cmd_sanitize(args):
    san = Sanitizer(args.run_dir)
    os.makedirs(PAYLOADS, exist_ok=True)
    seen = {}
    rec_root = os.path.join(args.run_dir, "rec")
    for session in sorted(os.listdir(rec_root)):
        for name in sorted(os.listdir(os.path.join(rec_root, session))):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(rec_root, session, name), encoding="utf-8") as fh:
                entry = json.load(fh)
            try:
                data = json.loads(entry["stdin_raw"])
            except ValueError:
                continue
            event = entry["event"]
            key = event + ("." + variant(event, data) if variant(event, data) else "")
            if key in seen:
                continue
            seen[key] = True
            payload = {
                "_probe": {
                    "session": session,
                    "hook_env": san.value(entry["env"]),
                    "hook_env_names": entry["env_names"],
                    "path_has_plugin_bin": entry["path_has_plugin_bin"],
                    "hook_stdout": san.value(entry["stdout"]),
                },
                "input": san.value(data),
            }
            out = os.path.join(PAYLOADS, key + ".json")
            with open(out, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.write("\n")
            print("wrote", os.path.relpath(out, REPO))
    leftovers = subprocess.run(
        ["grep", "-rlE", "/home/|@gmail|" + re.escape(os.path.expanduser("~")), PAYLOADS],
        capture_output=True,
        text=True,
    ).stdout.strip()
    if leftovers:
        print("WARNING: personal data left in:", leftovers)
        return 1
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--model", default="haiku")
    s = sub.add_parser("sanitize")
    s.add_argument("run_dir")
    m = sub.add_parser("summarize")
    m.add_argument("run_dir")
    args = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("claude is not installed")
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "summarize":
        return summarize(args.run_dir)
    return cmd_sanitize(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
