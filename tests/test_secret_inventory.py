"""Every place nsit keeps text, and the proof that each goes through redact() (DESIGN.md section 14).

tests/test_secret_paths.py pushes fake secrets in through every hook input (prompts, Edit and Write inputs and
responses, command lines and output) and scans what is left. This file goes the other way: one test per place
nsit writes, which hands that writer a secret directly, past every earlier redaction, and shows it comes out
as [redacted]. "Raw in the store" stands for a secret pattern redact() learns later, or a hand-edited log:
redact() runs again on everything that leaves the store.

| Where | Writer | Test |
|---|---|---|
| `.claude/nsit/events.jsonl` | Store.add / Store.append | test_events |
| `.claude/nsit/events.jsonl`, rewritten | `forget --purge` | test_purge_rewrite |
| CLAUDE.md block | render.regenerate | test_generated_files |
| `.claude/rules/nsit-*.md` | render.regenerate (write_generated) | test_generated_files |
| `.claude/nsit/RECORDS.md` | render.regenerate (write_generated) | test_generated_files |
| `.claude/nsit/state/<session>.json` | state.save_session | test_session_state |
| `$TMPDIR/nsit-<uid>/<session>.json` (no store yet) | state.save_session | test_session_state |
| `$TMPDIR/nsit-<uid>/active-*.json` | state.set_active_session | test_active_session_file |
| `.claude/nsit/state/loads.json` | state.record_rule_load | test_loads_log |
| `.claude/nsit/state/failures.json` | lessons._bump_failure_history | test_failure_history |
| `.claude/nsit/state/errors.log` | Store.log_error | test_errors_log |
| hook stdout (context for Claude, notices for the person) | hook.run | test_hook_output |
| hook stderr | hook.run | test_hook_stderr |
| CLI stdout (Claude reads it; the hook turns it into notices) | cli.main | test_cli_output |
| `$CLAUDE_PLUGIN_DATA` | nothing: nsit never writes there | test_plugin_data_folder_stays_empty |
| `.claude/nsit/.gitignore`, `.gitattributes`, `state/lock` | constant text, or empty | none needed |
| `$NSIT_PROBE_DIR` | hook._record, harness only: raw by design | test_no_probe_log_without_the_switch |

Edit inputs and command output never reach a writer as text; test_edit_input_and_piped_failure_output shows it
for the two newest readers of them (a piped failure's output, a Read of a rules file).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

import nsit_testlib as T

sys.path.insert(0, T.SOLUTION)

from nsit import hook as H  # noqa: E402
from nsit import lessons as L  # noqa: E402
from nsit import state as S  # noqa: E402
from nsit.redact import PLACEHOLDER  # noqa: E402
from nsit.store import Store  # noqa: E402

MARK = "SECRETGOESHERE"


class Inventory(unittest.TestCase):
    def setUp(self):
        self.fakes = T.fake_secrets()
        self.secret, self.tail = self.fakes["github_pat"]
        self.root = T.tmp_project()
        self.tmp = tempfile.mkdtemp(prefix="nsit-tmp-")
        self.data = tempfile.mkdtemp(prefix="nsit-data-")
        for d in (self.root, self.tmp, self.data):
            self.addCleanup(T.remove, d)
        self.env = {"TMPDIR": self.tmp, "CLAUDE_PLUGIN_DATA": self.data}
        self._old_tmp = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = self.tmp
        self.addCleanup(self._restore_tmp)

    def _restore_tmp(self):
        if self._old_tmp is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = self._old_tmp

    # ---- helpers -----------------------------------------------------------------------------------------

    def remember(self, *args):
        r = T.cli(self.root, "remember", *args, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def raw_record(self, slot="ops.token", scope="global"):
        """A record whose text holds the secret raw in events.jsonl, past Store.append's redaction."""
        self.remember(
            "--kind",
            "rule",
            "--slot",
            slot,
            "--text",
            "Deploy with the token %s only" % MARK,
            "--why",
            "ops said so",
            "--scope",
            scope,
        )
        p = os.path.join(self.root, ".claude/nsit/events.jsonl")
        with open(p, encoding="utf-8") as fh:
            text = fh.read()
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text.replace(MARK, self.secret))
        return Store(self.root).replay().in_slot(slot)["id"]

    def hook(self, payload, session="sess-1", extra_env=None):
        payload = dict(
            {
                "session_id": session,
                "cwd": self.root,
                "prompt_id": "p-1",
                "tool_use_id": "tu-1",
                "transcript_path": "/nonexistent",
            },
            **payload,
        )
        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=T.SOLUTION, CLAUDE_PROJECT_DIR=self.root, **self.env)
        env.pop("NSIT_PROBE_DIR", None)
        env.pop("NSIT_PROBE_EMIT", None)
        env.update(extra_env or {})
        return subprocess.run(
            [sys.executable, T.BIN, "hook"],
            input=json.dumps(payload),
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def read(self, rel):
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def assertRedacted(self, text, where):
        self.assertNotIn(self.tail, text, where)
        self.assertIn(PLACEHOLDER, text, where)

    def assertNothingKept(self):
        needles = {"secret": self.tail}
        self.assertEqual(T.secret_hits(self.root, needles, skip_files=(".claude/nsit/events.jsonl",)), [])
        self.assertEqual(T.secret_hits(self.tmp, needles), [])
        self.assertEqual(T.secret_hits(self.data, needles), [])

    # ---- the store ---------------------------------------------------------------------------------------

    def test_events(self):
        self.remember(
            "--kind",
            "rule",
            "--slot",
            "ops.deploy",
            "--text",
            "Deploy with %s only" % self.secret,
            "--why",
            "token %s" % self.secret,
            "--quote",
            self.secret,
            "--anchor",
            "src/a.py#" + self.secret,
            "--scope",
            "global",
        )
        self.assertRedacted(self.read(".claude/nsit/events.jsonl"), "events.jsonl")

    def test_purge_rewrite(self):
        self.raw_record()
        self.remember("--kind", "fact", "--slot", "ops.other", "--text", "Deploys run on Fridays", "--why", "x")
        rid = Store(self.root).replay().in_slot("ops.other")["id"]
        self.assertEqual(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "allow %s" % rid}).returncode, 0)
        r = T.cli(self.root, "forget", rid, "--purge", env=self.env, session="sess-1")
        self.assertIn("nsit: purged %s" % rid, r.stdout)
        self.assertRedacted(self.read(".claude/nsit/events.jsonl"), "events.jsonl after a purge")

    def test_generated_files(self):
        self.raw_record()
        self.raw_record(slot="checkout.token", scope="paths:src/shop/**")
        os.makedirs(os.path.join(self.root, "src/shop"), exist_ok=True)
        T.cli(self.root, "sync", env=self.env)
        rules = [".claude/rules/" + n for n in os.listdir(os.path.join(self.root, ".claude/rules"))]
        self.assertEqual(len(rules), 1, rules)
        for rel in ["CLAUDE.md", ".claude/nsit/RECORDS.md"] + rules:
            self.assertRedacted(self.read(rel), rel)

    # ---- state -------------------------------------------------------------------------------------------

    def test_session_state(self):
        for store_exists in (False, True):
            with self.subTest(store=store_exists):
                if store_exists:
                    self.remember("--kind", "fact", "--slot", "a.b", "--text", "Prices are cents", "--why", "x")
                S.save_session(
                    self.root, self.secret, {"pending_notices": ["nsit: saw " + self.secret]}, store_exists=store_exists
                )
                d = os.path.join(self.root, ".claude/nsit/state") if store_exists else S.temp_state_dir()
                names = [n for n in os.listdir(d) if n.startswith("h-")]
                self.assertEqual(len(names), 1, os.listdir(d))  # the id is hashed, never a file name
                with open(os.path.join(d, names[0]), encoding="utf-8") as fh:
                    self.assertRedacted(fh.read(), names[0])
        self.assertNothingKept()

    def test_active_session_file(self):
        S.set_active_session(self.root, self.secret)
        self.assertNothingKept()  # before anything could overwrite it
        self.assertEqual(S.get_active_session(self.root), "")
        S.set_active_session(self.root, "ordinary-session-1")
        self.assertEqual(S.get_active_session(self.root), "ordinary-session-1")
        self.assertNothingKept()

    def test_loads_log(self):
        self.remember("--kind", "fact", "--slot", "a.b", "--text", "Prices are cents", "--why", "x")
        S.record_rule_load(Store(self.root), "nsit-%s.md" % self.secret)
        self.assertRedacted(self.read(".claude/nsit/state/loads.json"), "loads.json")

    def test_failure_history(self):
        self.remember("--kind", "fact", "--slot", "a.b", "--text", "Prices are cents", "--why", "x")
        L._bump_failure_history(Store(self.root), "deploy:%s" % self.secret, "sess-1")
        self.assertRedacted(self.read(".claude/nsit/state/failures.json"), "failures.json")

    def test_errors_log(self):
        self.remember("--kind", "fact", "--slot", "a.b", "--text", "Prices are cents", "--why", "x")
        try:
            raise ValueError("bad token " + self.secret)
        except ValueError as exc:
            Store(self.root).log_error(exc)
        text = self.read(".claude/nsit/state/errors.log")
        self.assertIn("ValueError at test_secret_inventory.py:", text)
        self.assertNotIn(self.tail, text)

    # ---- what nsit says ----------------------------------------------------------------------------------

    def test_hook_output(self):
        rid = self.raw_record(scope="commands:scripts/deploy*")
        r = self.hook(
            {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "scripts/deploy.sh"}}
        )
        self.assertIn(rid, r.stdout)
        self.assertRedacted(r.stdout, "PreToolUse context")
        json.loads(r.stdout)
        # And the whole-answer pass itself, on whatever any handler might build.
        out = H._redacted({"systemMessage": "nsit: " + self.secret, "x": [self.secret]}, {"cwd": self.root})
        self.assertRedacted(json.dumps(out), "_redacted")

    def test_hook_stderr(self):
        r = self.hook(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "a.py"),
                    "old_string": self.secret,
                    "new_string": self.secret,
                },
            },
            extra_env={"NSIT_PROBE_EMIT": "/nonexistent"},
        )
        self.assertNotIn(self.tail, r.stderr)
        broken = self.hook(
            {"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": [self.secret]}}
        )
        self.assertEqual(broken.returncode, 0)
        self.assertNotIn(self.tail, broken.stderr)

    def test_cli_output(self):
        rid = self.raw_record()
        for args in (("list",), ("why", rid), ("audit",)):
            with self.subTest(cmd=args[0]):
                r = T.cli(self.root, *args, env=self.env)
                self.assertNotIn(self.tail, r.stdout + r.stderr)
        r = T.cli(self.root, "list", env=self.env)
        self.assertIn(PLACEHOLDER, r.stdout)

    # ---- folders nsit must leave alone ----------------------------------------------------------------------

    def test_plugin_data_folder_stays_empty(self):
        self.raw_record()
        for payload in (
            {"hook_event_name": "SessionStart", "source": "startup"},
            {"hook_event_name": "UserPromptSubmit", "prompt": "From now on use " + self.secret},
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "echo " + self.secret},
                "tool_response": {"stdout": self.secret},
            },
            {"hook_event_name": "Stop", "stop_hook_active": False},
        ):
            self.assertEqual(self.hook(payload).returncode, 0)
        self.assertEqual(os.listdir(self.data), [])

    def test_no_probe_log_without_the_switch(self):
        before = set(os.listdir(self.tmp))
        self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "hi " + self.secret})
        self.assertEqual(T.secret_hits(self.root, {"s": self.tail}), [])
        self.assertEqual(set(os.listdir(self.tmp)) - before - {"nsit-%d" % os.getuid()}, set())

    # ---- Edit inputs and command output -------------------------------------------------------------------

    def test_edit_input_and_piped_failure_output(self):
        self.remember(
            "--kind",
            "rule",
            "--slot",
            "checkout.docs",
            "--text",
            "Docstrings need examples",
            "--why",
            "x",
            "--scope",
            "paths:src/shop/**",
        )
        os.makedirs(os.path.join(self.root, "src/shop"), exist_ok=True)
        T.cli(self.root, "sync", env=self.env)
        rules = os.path.join(self.root, ".claude/rules", os.listdir(os.path.join(self.root, ".claude/rules"))[0])
        cmd = "TOKEN=%s python3 -m unittest 2>&1 | tail -5" % self.secret
        out = "Traceback (most recent call last)\nValueError: bad token %s\nFAILED (errors=1)\n" % self.secret
        for payload in (
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
                "tool_response": {"stdout": out, "stderr": ""},
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": rules},
                "tool_response": {"file": {"content": self.secret}},
            },
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/a.py"),
                    "old_string": "x",
                    "new_string": self.secret,
                },
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/a.py"),
                    "old_string": "x",
                    "new_string": self.secret,
                },
                "tool_response": {"originalFile": self.secret, "newString": self.secret},
            },
        ):
            r = self.hook(payload)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertNotIn(self.tail, r.stdout)
        with open(os.path.join(self.root, ".claude/nsit/state/sess-1.json"), encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertEqual(st["failed_cmds"][0]["exit_code"], "hidden by a pipe")  # noticed, by signature only
        self.assertEqual(st.get("loaded_rules"), [os.path.basename(rules)])
        self.assertNothingKept()


if __name__ == "__main__":
    unittest.main()
