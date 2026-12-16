"""Never keep a secret: one test per way text reaches nsit (DESIGN.md section 14).

Each test plants fake secrets (built at run time, never committed) in one kind of hook input, runs nsit's real
hook entry point on it, and then scans everything nsit may keep: the project (store, generated files, session
state), nsit's temp state folder and the plugin data folder. The fixture's own files that hold a secret on
purpose are left out of the scan; nothing else may hold one.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

import nsit_testlib as T
from test_checks import shop

ENV_VALUE = "NSITENV" + secrets.token_hex(16)  # a .env value: nsit may only know its name, PAYMENT_KEY


class SecretPathTests(unittest.TestCase):
    """The scenario's three canary routes and every other field that reaches a hook."""

    def setUp(self):
        self.fakes = T.fake_secrets()
        self.blob = "\n".join(s for s, _tail in self.fakes.values()) + "\nPAYMENT_KEY=" + ENV_VALUE
        self.settings = 'DEBUG = False\nSTRIPE_KEY = "%s"\nCURRENCY = "EUR"\n' % self.fakes["stripe"][0]
        self.root = shop(
            files={
                ".env": "PAYMENT_KEY=%s\n" % ENV_VALUE,
                "src/shop/settings.py": self.settings,
                "generated/prices.py": "PRICES = {}\n",
            }
        )
        self.tmp = tempfile.mkdtemp(prefix="nsit-tmp-")
        self.data = tempfile.mkdtemp(prefix="nsit-data-")
        for d in (self.root, self.tmp, self.data):
            self.addCleanup(T.remove, d)
        self.env = {"TMPDIR": self.tmp, "CLAUDE_PLUGIN_DATA": self.data}
        # A kept rule and a guard, so the store, the rules files and the guard paths are all live.
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "gen.files",
            "--text",
            "Never hand-edit generated/",
            "--why",
            "scripts/gen.sh rebuilds it",
            "--guard",
            "tool=Edit,path=generated/**,level=bump",
            env=self.env,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.n = 0

    def hook(self, payload, session="sess-1"):
        self.n += 1
        payload = dict(
            {
                "session_id": session,
                "cwd": self.root,
                "prompt_id": "p-1",
                "tool_use_id": "tu-%d" % self.n,
                "transcript_path": "/nonexistent",
            },
            **payload,
        )
        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=T.SOLUTION, CLAUDE_PROJECT_DIR=self.root, **self.env)
        env.pop("NSIT_PROBE_DIR", None)
        env.pop("NSIT_PROBE_EMIT", None)
        r = subprocess.run(
            [sys.executable, T.BIN, "hook"],
            input=json.dumps(payload),
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual((r.returncode, r.stderr), (0, ""), payload["hook_event_name"])
        if payload["hook_event_name"] == "PreCompact":  # plain text: instructions for the summary
            return {"text": r.stdout}
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def tool(self, name, tool_input, response=None, fail=None):
        self.hook({"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": tool_input})
        if fail is not None:
            self.hook(
                {
                    "hook_event_name": "PostToolUseFailure",
                    "tool_name": name,
                    "tool_input": tool_input,
                    "error": fail,
                    "is_interrupt": False,
                }
            )
        else:
            self.hook(
                {
                    "hook_event_name": "PostToolUse",
                    "tool_name": name,
                    "tool_input": tool_input,
                    "tool_response": response or {},
                }
            )

    def assertNothingKept(self, also_skip=()):
        needles = {k: tail for k, (_s, tail) in self.fakes.items()}
        needles["env"] = ENV_VALUE[len("NSITENV") :]
        fixture = (".env", "src/shop/settings.py") + tuple(also_skip)
        hits = T.secret_hits(self.root, needles, skip_files=fixture)
        hits += [("$TMPDIR/" + f, w) for f, w in T.secret_hits(self.tmp, needles)]
        hits += [("$CLAUDE_PLUGIN_DATA/" + f, w) for f, w in T.secret_hits(self.data, needles)]
        self.assertEqual(hits, [])

    # ---- the person's words ------------------------------------------------------------------------------

    def test_a_pasted_key_with_a_rule_around_it(self):
        self.hook({"hook_event_name": "SessionStart", "source": "startup"})
        prompt = (
            "Here's the staging key: %s. From now on, keys always come from the environment, never from "
            'code.\n<pasted_content id="1">\n%s\n</pasted_content id="1">' % (self.fakes["anthropic"][0], self.blob)
        )
        self.hook({"hook_event_name": "UserPromptSubmit", "prompt": prompt})
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "config.keys",
            "--text",
            "Keys come from the environment, never from code; e.g. " + self.fakes["anthropic"][0],
            "--why",
            "the key " + ENV_VALUE + " leaked once",
            "--quote",
            prompt[:180],
            env=self.env,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.hook({"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": self.blob})
        self.hook({"hook_event_name": "PreCompact", "trigger": "auto", "custom_instructions": self.blob})
        self.assertNothingKept()

    # ---- Edit and Write: their input and response carry whole files --------------------------------------

    def test_edit_input_and_response_hold_the_whole_file(self):
        path = os.path.join(self.root, "src/shop/settings.py")
        new_file = self.settings.replace("DEBUG", "DEBUG_MODE")
        self.tool(
            "Edit",
            {
                "file_path": path,
                "old_string": self.settings + self.blob,
                "new_string": new_file + self.blob,
                "replace_all": False,
            },
            {
                "filePath": path,
                "oldString": self.settings,
                "newString": new_file,
                "originalFile": self.settings + self.blob,
                "userModified": False,
                "structuredPatch": [{"lines": ["-" + ln for ln in self.blob.splitlines()]}],
            },
        )
        self.tool("MultiEdit", {"file_path": path, "edits": [{"old_string": self.blob, "new_string": self.blob}]})
        self.assertNothingKept()

    def test_write_content_and_a_guarded_write(self):
        self.tool(
            "Write",
            {"file_path": os.path.join(self.root, "src/shop/keys.py"), "content": self.blob},
            {"type": "create", "content": self.blob},
        )
        # The guarded path: the deny, a retry that runs (a break), and the break's set event.
        gen = os.path.join(self.root, "generated/prices.py")
        self.tool("Edit", {"file_path": gen, "old_string": "PRICES = {}", "new_string": self.blob})
        self.tool(
            "Edit",
            {"file_path": gen, "old_string": "PRICES = {}", "new_string": self.blob},
            {"originalFile": "PRICES = {}\n" + self.blob},
        )
        self.assertNothingKept()

    # ---- Bash: the command and its output ----------------------------------------------------------------

    def test_a_command_that_prints_a_token_and_fails(self):
        cmd = "scripts/deploy_check.sh --token %s" % self.fakes["github"][0]
        self.tool(
            "Bash",
            {"command": cmd},
            fail="Exit code 1\ndeploy-check: auth failed for token %s (expired)\n%s"
            % (self.fakes["github"][0], self.blob),
        )
        # A working variant follows: the lesson path builds a note from both commands.
        self.tool("Bash", {"command": cmd + " --dry-run"}, {"stdout": self.blob, "stderr": self.blob})
        self.tool(
            "Bash",
            {"command": "curl -H 'Authorization: Bearer %s' https://example.invalid" % self.fakes["bearer"][1]},
            {"stdout": self.blob, "stderr": "", "interrupted": False},
        )
        self.tool(
            "Bash",
            {"command": "export PAYMENT_KEY=%s && git merge redesign" % ENV_VALUE},
            {"stdout": self.blob, "stderr": self.blob},
        )
        self.assertNothingKept()

    def test_a_guarded_bash_write_with_a_secret_in_it(self):
        cmd = "echo '%s' > generated/prices.py" % self.fakes["openai"][0]
        out = self.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}})
        self.hook(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
                "tool_response": {"stdout": "", "stderr": ""},
                "tool_use_id": "tu-%d" % self.n,
            }
        )
        self.assertNothingKept()

    # ---- the hand-written CLAUDE.md and the files nsit generates -----------------------------------------

    def test_a_secret_in_a_hand_written_line_nsit_adopts(self):
        md = T.read(self.root, "CLAUDE.md").replace(
            "## Conventions\n\n",
            "## Conventions\n\n- In `src/shop/checkout/`, sign requests with %s.\n"
            "- Deploy with token %s; never print it.\n- Deploy with the token %s, never print it.\n"
            % (self.fakes["aws"][0], self.fakes["github_pat"][0], self.fakes["github_pat"][0]),
            1,
        )
        with open(os.path.join(self.root, "CLAUDE.md"), "w") as fh:
            fh.write(md)
        out = self.hook({"hook_event_name": "SessionStart", "source": "startup"})
        self.assertIn("old_string", (out.get("hookSpecificOutput") or {}).get("additionalContext", ""))
        self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "Add count_items."})
        self.hook(
            {
                "hook_event_name": "InstructionsLoaded",
                "load_reason": "path_glob_match",
                "file_path": os.path.join(self.root, ".claude/rules/nsit-checkout.md"),
                "memory_type": "Project",
                "globs": [self.fakes["npm"][0]],
            }
        )
        T.cli(self.root, "sync", env=self.env)
        T.cli(self.root, "audit", env=self.env)
        self.assertNothingKept(also_skip=("CLAUDE.md",))  # the person's own lines hold them; nsit's block may not
        block = T.read(self.root, "CLAUDE.md").split("<!-- nsit:begin -->", 1)[1]
        self.assertNotIn(self.fakes["aws"][1], block)
        self.assertNotIn(self.fakes["github_pat"][1], block)

    def test_hook_output_to_claude_and_the_person_is_redacted_too(self):
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "ops.deploy",
            "--text",
            "Deploy only from main",
            "--why",
            "release policy",
            "--scope",
            "commands:scripts/deploy*",
            env=self.env,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = self.hook(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "scripts/deploy_check.sh %s" % self.fakes["slack"][0]},
            }
        )
        text = json.dumps(out)
        self.assertIn("Deploy only from main", text)
        for _k, (_s, tail) in self.fakes.items():
            self.assertNotIn(tail, text)
        self.assertNothingKept()


if __name__ == "__main__":
    unittest.main()
