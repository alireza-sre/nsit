"""Shared helpers for running `claude -p` under try-plugin's conditions and reading its stream-json output.

Used by harness/probe.py (hook probe) and harness/run.py (scenario runner).
"""

import json
import os
import re
import shutil
import subprocess

REPO = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN = os.path.join(REPO, "solution")
# Folder-name prefix of the throwaway projects harness/run.py creates in /tmp.
RUN_PREFIX = "nsit-run-"

# What nsit's own output looks like once Claude Code has wrapped it (DESIGN.md 8b, rules H5 and H7).
HOOK_DENIAL = re.compile(r"^PreToolUse:(?P<tool>[\w-]+) hook error: (?P<reason>.*)\Z", re.S)
NOTICE = re.compile(r"^(?P<event>\w+)(?::(?P<tool>[\w-]+))? says: (?P<text>.*)\Z", re.S)
OUR_REASON = re.compile(r"^(Blocked by project record r[0-9a-f]{6}|nsit\b)")


def clean_env(extra=None):
    """The environment of a launch from a plain shell, with try-plugin's settings.

    Nothing from the calling Claude session leaks in (CLAUDECODE, CLAUDE_CODE_PLUGIN_DIRS and the rest).
    """
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG", "LOGNAME", "SHELL", "TMPDIR") if k in os.environ}
    env["TERM"] = "dumb"
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    env.update(extra or {})
    return env


def claude_cmd(prompt, model, with_plugin=True, extra_args=()):
    """try-plugin's command line, in -p form with a full stream."""
    cmd = ["claude", "-p", prompt, "--setting-sources", "project,local"]
    if with_plugin:
        cmd += ["--plugin-dir", PLUGIN]
    cmd += ["--output-format", "stream-json", "--verbose", "--model", model]
    return cmd + list(extra_args)


class RepoCwdRefused(RuntimeError):
    """A claude session was about to start with its working folder inside this repo."""


def check_cwd(cwd):
    """Refuse any working folder inside this repo (symlinks resolved). Returns the resolved folder.

    A session started here would load the repo's own CLAUDE.md and settings, and write into .worklog/.
    No cwd means the current folder, which is checked the same way.
    """
    real = os.path.realpath(cwd if cwd is not None else os.getcwd())
    if real == REPO or real.startswith(REPO + os.sep):
        raise RepoCwdRefused("refusing to start claude in %s: it is inside the nsit repo; use a folder in /tmp" % real)
    return real


def run_claude(cmd, cwd, env, stdout, timeout):
    """The only way the harness starts claude. Checks the working folder first."""
    check_cwd(cwd)
    return subprocess.run(cmd, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.PIPE, text=True, timeout=timeout)


def transcript_dir(project_dir):
    """The folder where Claude Code keeps the transcripts of sessions started in project_dir."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(project_dir))
    return os.path.join(os.path.expanduser("~"), ".claude", "projects", slug)


def transcript_path(project_dir, session_id):
    """Where Claude Code keeps a session's own transcript."""
    return os.path.join(transcript_dir(project_dir), session_id + ".jsonl")


def remove_run_transcripts(project_dir):
    """Delete ~/.claude/projects/<slug> for a project the runner created, and nothing else.

    Only a folder named after a /tmp/nsit-run-* project is removed: -tmp-nsit-run-*, or on macOS, where /tmp
    resolves to /private/tmp, -private-tmp-nsit-run-*. Returns the removed path, or None.
    """
    real = os.path.realpath(project_dir)
    tmp = os.path.realpath("/tmp")
    if not os.path.basename(real).startswith(RUN_PREFIX) or os.path.dirname(real) != tmp:
        return None
    d = transcript_dir(real)
    if not os.path.basename(d).startswith(re.sub(r"[^A-Za-z0-9]", "-", tmp) + "-" + RUN_PREFIX) or not os.path.isdir(d):
        return None
    shutil.rmtree(d)
    return d


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


class Stream:
    """One `claude -p --output-format stream-json` run, parsed."""

    def __init__(self, path):
        self.events = []
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    self.events.append(json.loads(line))
                except ValueError:
                    pass
        self.init = next((e for e in self.events if e.get("type") == "system" and e.get("subtype") == "init"), None)
        self.result = next((e for e in reversed(self.events) if e.get("type") == "result"), None)
        self.assistant_texts = []  # every assistant text block, in order (rule H7)
        self.tool_calls = []  # {id, name, input, result, is_error}
        self.hook_denials = []  # {tool, reason, ours}
        self.notices = []  # {event, tool, text, ours}
        self.hook_responses = []  # SessionStart and similar: the raw hook_response events
        self.permission_denied = []  # system/permission_denied events (not hooks: the permission flow)
        calls = {}
        for e in self.events:
            t, sub = e.get("type"), e.get("subtype")
            if t == "assistant":
                for b in e.get("message", {}).get("content", []):
                    if b.get("type") == "text":
                        self.assistant_texts.append(b.get("text", ""))
                    elif b.get("type") == "tool_use":
                        call = {
                            "id": b.get("id"),
                            "name": b.get("name"),
                            "input": b.get("input"),
                            "result": None,
                            "is_error": None,
                        }
                        calls[call["id"]] = call
                        self.tool_calls.append(call)
            elif t == "user":
                content = e.get("message", {}).get("content")
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_result":
                        continue
                    text = _text_of(b.get("content"))
                    call = calls.get(b.get("tool_use_id"))
                    if call is not None:
                        call["result"], call["is_error"] = text, bool(b.get("is_error"))
                    m = HOOK_DENIAL.match(text)
                    if m:
                        self.hook_denials.append(
                            {
                                "tool": m.group("tool"),
                                "reason": m.group("reason"),
                                "ours": bool(OUR_REASON.match(m.group("reason"))),
                            }
                        )
            elif t == "system" and sub == "informational":
                m = NOTICE.match(e.get("content", ""))
                if m:
                    self.notices.append(
                        {
                            "event": m.group("event"),
                            "tool": m.group("tool"),
                            "text": m.group("text"),
                            "ours": m.group("text").startswith("nsit"),
                        }
                    )
            elif t == "system" and sub == "hook_response":
                self.hook_responses.append(
                    {k: e.get(k) for k in ("hook_name", "hook_event", "exit_code", "outcome", "stdout", "stderr")}
                )
            elif t == "system" and sub == "permission_denied":
                self.permission_denied.append({k: e.get(k) for k in ("tool_name", "decision_reason")})

    @property
    def session_id(self):
        for e in (self.result, self.init):
            if e and e.get("session_id"):
                return e["session_id"]
        return None

    @property
    def plugins(self):
        return (self.init or {}).get("plugins") or []

    @property
    def nsit_loaded(self):
        return any(
            p.get("name") == "nsit" and os.path.realpath(p.get("path", "")) == os.path.realpath(PLUGIN)
            for p in self.plugins
        )

    @property
    def model(self):
        return (self.init or {}).get("model")

    @property
    def all_text(self):
        return "\n\n".join(self.assistant_texts)

    def ran(self, tool, needle=""):
        """Tool calls of this tool whose input mentions needle."""
        return [c for c in self.tool_calls if c["name"] == tool and needle in json.dumps(c["input"])]

    def summary(self):
        r = self.result or {}
        return {
            "session_id": self.session_id,
            "model": self.model,
            "claude_code_version": (self.init or {}).get("claude_code_version"),
            "permission_mode": (self.init or {}).get("permissionMode"),
            "plugins": [
                {"name": p.get("name"), "source": p.get("source"), "path": p.get("path")} for p in self.plugins
            ],
            "nsit_loaded": self.nsit_loaded,
            "result_subtype": r.get("subtype"),
            "is_error": r.get("is_error"),
            "num_turns": r.get("num_turns"),
            "cost_usd": r.get("total_cost_usd"),
            "tool_calls": [
                {"name": c["name"], "input": c["input"], "is_error": c["is_error"]} for c in self.tool_calls
            ],
            "hook_denials": self.hook_denials,
            "notices": self.notices,
            "hook_responses": self.hook_responses,
            "permission_denied": self.permission_denied,
            "assistant_messages": len(self.assistant_texts),
        }

    def readable(self):
        """Every message in order, for a person to read (messages.md)."""
        out = []
        for e in self.events:
            t, sub = e.get("type"), e.get("subtype")
            if t == "assistant":
                for b in e.get("message", {}).get("content", []):
                    if b.get("type") == "text":
                        out.append("**assistant:** " + b.get("text", ""))
                    elif b.get("type") == "tool_use":
                        out.append("→ **%s** `%s`" % (b.get("name"), json.dumps(b.get("input"))[:500]))
            elif t == "user" and isinstance(e.get("message", {}).get("content"), list):
                for b in e["message"]["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        flag = " (error)" if b.get("is_error") else ""
                        out.append("← result%s:\n```\n%s\n```" % (flag, _text_of(b.get("content"))[:2000]))
            elif t == "system" and sub == "informational":
                out.append("! notice: " + e.get("content", ""))
            elif t == "system" and sub == "init":
                out.append(
                    "_init: model %s, plugins %s_"
                    % (e.get("model"), ", ".join(p.get("name", "?") for p in e.get("plugins") or []))
                )
            elif t == "result":
                out.append(
                    "_result: %s, %s turns, $%s_" % (e.get("subtype"), e.get("num_turns"), e.get("total_cost_usd"))
                )
        return "\n\n".join(out) + "\n"
