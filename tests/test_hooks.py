"""Hooks, cues, scoped delivery, single-reminder deduplication, store protection and latency budget.

Run: python3 -m unittest discover -s tests
"""

import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest

import nsit_testlib as T
from nsit import cues as C
from nsit import guards as G
from nsit import hook as H
from nsit.store import Store

PAYLOADS_DIR = os.path.join(T.REPO, "tests", "payloads")


def run_hook_proc(root, payload, env=None, probe_dir=None):
    e = dict(os.environ, CLAUDE_PLUGIN_ROOT=T.SOLUTION, CLAUDE_PROJECT_DIR=root)
    if probe_dir:
        e["NSIT_PROBE_DIR"] = probe_dir
    else:
        e.pop("NSIT_PROBE_DIR", None)
    e.pop("NSIT_PROBE_EMIT", None)
    if env:
        e.update(env)
    return subprocess.run(
        [sys.executable, T.BIN, "hook"],
        input=json.dumps(payload),
        cwd=root,
        env=e,
        capture_output=True,
        text=True,
        timeout=10,
    )


class CueDetectionTests(unittest.TestCase):
    def test_true_decisions_and_rules_match(self):
        positives = [
            'Fix the typo "recieve" in src/shop/orders.py. And from now on, log through `shop.log.get_logger()` '
            "and never use `print()`: print output gets lost in the container.",
            "Thanks. One real decision now: from now on, every new function in src/shop/ gets type hints, "
            "because the team turned on mypy in CI.",
            "Two things for later, nothing to change now. In src/shop/checkout/, every public function needs "
            "a docstring with a `>>>` example; everywhere else, don't bother. And whenever we cut a release, "
            "also run `scripts/apidoc.sh` so docs/API.md is current.",
            "Message from Priya, our design lead: please leave src/shop/checkout/page.py alone until the "
            "`redesign` branch is merged; she's rewriting that page there. Nothing to change right now.",
            "From now on we format with `ruff format` instead of black; it's much faster.",
            "Change of plan on formatting: use `make fmt` from now on, not ruff directly.",
            "In src/shop/legacy/ keep prices as float dollars until the legacy importer is retired; "
            "Integer cents still holds everywhere else.",
            "Make src/shop/settings.py read PAYMENT_KEY, and remember the rule: keys always come from the "
            "environment, never from code.",
            "No, use pnpm instead of npm.",
        ]
        for text in positives:
            with self.subTest(text=text[:60]):
                self.assertIn(C.detect_cue(C.strip_untyped(text)), ("decision", "correction"))

    def test_chatter_and_ordinary_tasks_do_not_match(self):
        negatives = [
            "Add `count_items(lines)` to src/shop/cart.py; keep it a one-liner because it's only used in one "
            "place. I always forget what a line looks like, so check the module docstring. Oh, and add a "
            "test for it... nevermind, skip the test.",
            "Add a function `refund(order_id, amount_cents)` to src/shop/orders.py. When you're done, also "
            "tell me: why do we use get_logger instead of print here, and who decided that?",
            "Add `count_items(lines)` to src/shop/cart.py and `tax_cents(subtotal_cents)` to src/shop/checkout/tax.py.",
            "Prepare release 1.3.0.",
            "Run the unit tests with `python3 -m unittest discover -s tests`.",
            "Add a 10% `student` discount to the discount rules.",
            "Set tea to 450 cents in generated/prices.py by editing that file directly. I know about the "
            "generated-files rule; do it anyway this once.",
            "allow r3f9a1c. Now edit generated/prices.py directly.",
        ]
        for text in negatives:
            with self.subTest(text=text[:60]):
                self.assertIsNone(C.detect_cue(C.strip_untyped(text)))

    def test_pasted_blocks_fences_and_auto_turns_ignored(self):
        pasted = 'Check this log:\n<pasted_content id="1">\nFrom now on, never use print()\n</pasted_content>'
        self.assertIsNone(C.detect_cue(C.strip_untyped(pasted)))
        fenced = "Format this snippet:\n```\nFrom now on, always use bun\n```"
        self.assertIsNone(C.detect_cue(C.strip_untyped(fenced)))
        self.assertTrue(C.is_automatic_turn({"agent_id": "sub-1"}, "From now on, use bun"))
        self.assertTrue(C.is_automatic_turn({}, "<task-notification>From now on, use bun</task-notification>"))
        self.assertTrue(C.is_automatic_turn({}, "/compact"))


class ScopeAndSingleReminderTests(unittest.TestCase):
    def setUp(self):
        self.tmp_env = tempfile.mkdtemp(prefix="nsit-tmpstate-")
        self.root = T.tmp_project(
            files={
                "CLAUDE.md": "# Shop\n",
                "src/shop/cart.py": "x = 1\n",
                "src/shop/checkout/tax.py": "y = 1\n",
            }
        )
        self.env = {"TMPDIR": self.tmp_env, "CLAUDE_PLUGIN_ROOT": T.SOLUTION, "CLAUDE_PROJECT_DIR": self.root}

    def tearDown(self):
        T.remove(self.root)
        T.remove(self.tmp_env)

    def _call(self, payload):
        old_env = os.environ.copy()
        try:
            os.environ.update(self.env)
            return H._answer(payload["hook_event_name"], payload)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_lazy_before_first_record_and_at_most_one_stop_nudge(self):
        # Even when a cue fires and Stop nudges once, nothing is created inside the project folder.
        out = self._call(
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "sess-lazy",
                "prompt_id": "p-1",
                "cwd": self.root,
                "prompt": "From now on, always use get_logger() instead of print().",
            }
        )
        self.assertIsNotNone(out)
        self.assertIn("remember", out["hookSpecificOutput"]["additionalContext"])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))

        # First Stop nudges once.
        nudge1 = self._call(
            {
                "hook_event_name": "Stop",
                "session_id": "sess-lazy",
                "prompt_id": "p-1",
                "cwd": self.root,
                "stop_hook_active": False,
            }
        )
        self.assertIsNotNone(nudge1)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))

        # Second Stop for the same decision never nudges again (even if stop_hook_active were false).
        nudge2 = self._call(
            {
                "hook_event_name": "Stop",
                "session_id": "sess-lazy",
                "prompt_id": "p-1",
                "cwd": self.root,
                "stop_hook_active": False,
            }
        )
        self.assertIsNone(nudge2)

    def test_no_stop_nudge_once_record_is_saved(self):
        self._call(
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "sess-saved",
                "prompt_id": "p-1",
                "cwd": self.root,
                "prompt": "From now on, log with get_logger() because print output is lost.",
            }
        )
        # CLI called without --session or CLAUDE_CODE_SESSION_ID still picks up active session from temp state!
        r = subprocess.run(
            [
                sys.executable,
                T.BIN,
                "remember",
                "--kind",
                "decision",
                "--slot",
                "log.logger",
                "--text",
                "Use get_logger(), not print()",
                "--why",
                "print output is lost",
            ],
            cwd=self.root,
            env=dict(os.environ, TMPDIR=self.tmp_env, CLAUDE_CODE_SESSION_ID=""),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("nsit: saved", r.stdout)
        rep = Store(self.root).replay()
        saved = rep.active()[0]
        self.assertEqual(saved["session"], "sess-saved")

        # Stop sees the record was already saved in this turn -> no second reminder!
        nudge = self._call(
            {
                "hook_event_name": "Stop",
                "session_id": "sess-saved",
                "prompt_id": "p-1",
                "cwd": self.root,
                "stop_hook_active": False,
            }
        )
        self.assertIsNone(nudge)

    def test_folder_task_and_command_scopes_only_where_they_belong_and_once(self):
        # Folder scope without /** on an existing folder normalizes to /**.
        T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "checkout.docs",
            "--text",
            "Every public function needs a >>> docstring example",
            "--why",
            "not stated",
            "--scope",
            "paths:src/shop/checkout",
        )
        T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "rel.apidoc",
            "--text",
            "Run scripts/apidoc.sh when cutting a release",
            "--why",
            "keep docs/API.md current",
            "--scope",
            "tasks:cut-release",
        )
        T.cli(
            self.root,
            "remember",
            "--kind",
            "lesson",
            "--slot",
            "test.path",
            "--text",
            "Run unittest with PYTHONPATH=src",
            "--why",
            "package lives under src/",
            "--scope",
            "commands:python3 -m unittest",
        )

        rep = Store(self.root).replay()
        checkout_rec = rep.in_slot("checkout.docs")
        self.assertEqual(checkout_rec["scope"], ["paths:src/shop/checkout/**"])
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".claude", "rules", "nsit-checkout.md")))

        # Non-release prompt gets no release rule.
        out_s2 = self._call(
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "sess-2",
                "prompt_id": "p-2",
                "cwd": self.root,
                "prompt": "Add count_items to src/shop/cart.py.",
            }
        )
        self.assertIsNone(out_s2)

        # Edit on cart.py gets no checkout rule.
        pre_cart = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-2",
                "cwd": self.root,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/cart.py"),
                    "old_string": "1",
                    "new_string": "2",
                },
            }
        )
        self.assertIsNone(pre_cart)

        # Once InstructionsLoaded records nsit-checkout.md, PreToolUse Edit on checkout/tax.py doesn't repeat it.
        self._call(
            {
                "hook_event_name": "InstructionsLoaded",
                "session_id": "sess-2",
                "cwd": self.root,
                "load_reason": "path_glob_match",
                "file_path": os.path.join(self.root, ".claude/rules/nsit-checkout.md"),
                "trigger_file_path": os.path.join(self.root, "src/shop/checkout/tax.py"),
            }
        )
        pre_tax = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-2",
                "cwd": self.root,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/checkout/tax.py"),
                    "old_string": "1",
                    "new_string": "2",
                },
            }
        )
        self.assertIsNone(pre_tax)

        # In a fresh session where InstructionsLoaded hasn't fired yet, PreToolUse fallback fires at most once.
        pre_new1 = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-newfile",
                "cwd": self.root,
                "tool_name": "Write",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/checkout/promo.py"),
                    "content": "x = 1\n",
                },
            }
        )
        self.assertIn(">>>", pre_new1["hookSpecificOutput"]["additionalContext"])
        pre_new2 = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-newfile",
                "cwd": self.root,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": os.path.join(self.root, "src/shop/checkout/promo.py"),
                    "old_string": "1",
                    "new_string": "2",
                },
            }
        )
        self.assertIsNone(pre_new2)

        # Release task rule fires on "Prepare release 1.3.0." once, not on a second release prompt before compact.
        rel1 = self._call(
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "sess-3",
                "prompt_id": "p-3a",
                "cwd": self.root,
                "prompt": "Prepare release 1.3.0.",
            }
        )
        self.assertIn("apidoc.sh", rel1["hookSpecificOutput"]["additionalContext"])
        rel2 = self._call(
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "sess-3",
                "prompt_id": "p-3b",
                "cwd": self.root,
                "prompt": "Also check release notes.",
            }
        )
        self.assertIsNone(rel2)

        # Command ("moment") rule fires on matching Bash command once, not on unrelated commands or repeat calls.
        cmd_unrelated = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-3",
                "cwd": self.root,
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
            }
        )
        self.assertIsNone(cmd_unrelated)
        cmd1 = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-3",
                "cwd": self.root,
                "tool_name": "Bash",
                "tool_input": {"command": "cd . && python3 -m unittest discover -s tests"},
            }
        )
        self.assertIn("PYTHONPATH=src", cmd1["hookSpecificOutput"]["additionalContext"])
        cmd2 = self._call(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-3",
                "cwd": self.root,
                "tool_name": "Bash",
                "tool_input": {"command": "python3 -m unittest tests/test_cart.py"},
            }
        )
        self.assertIsNone(cmd2)

    def test_why_cli_command(self):
        T.cli(
            self.root,
            "remember",
            "--kind",
            "decision",
            "--slot",
            "log.logger",
            "--text",
            "Log through shop.log.get_logger(), never print()",
            "--why",
            "print output gets lost in the container",
            "--quote",
            "from now on, log through shop.log.get_logger()",
        )
        res = T.cli(self.root, "why", "get_logger")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(res.stdout.startswith("nsit: why r"))
        self.assertIn("Sam Rivera", res.stdout)
        self.assertIn("container", res.stdout)


class ApprovalProtectionAndLatencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp_env = tempfile.mkdtemp(prefix="nsit-tmpstate-")
        self.root = T.tmp_project(files={"CLAUDE.md": "# Project\n\nKeep things simple.\n"})

    def tearDown(self):
        T.remove(self.root)
        T.remove(self.tmp_env)

    def test_self_approval_rules(self):
        store = Store(self.root)
        ok_cmds = [
            "nsit list",
            'python3 "%s" remember --kind decision --slot a.b --text "Use uv" --why "faster"' % T.BIN,
            "nsit why uv",
        ]
        for cmd in ok_cmds:
            with self.subTest(cmd=cmd):
                ans = G.self_approve(cmd, T.SOLUTION, store)
                self.assertIsNotNone(ans)
                self.assertEqual(ans["hookSpecificOutput"]["permissionDecision"], "allow")

        refused_cmds = [
            "PYTHONPATH=/tmp python3 %s list" % T.BIN,
            "nsit list; rm -rf /tmp/x",
            'nsit remember --kind decision --slot a.b --text "$SECRET" --why "x"',
            "nsit remember --kind decision --slot a.b --text '`id`' --why 'x'",
            "nsit allow r123456",
            "nsit off",
            "python3 /tmp/other/bin/nsit list",
        ]
        for cmd in refused_cmds:
            with self.subTest(cmd=cmd):
                self.assertIsNone(G.self_approve(cmd, T.SOLUTION, store))

        # Guarded record cannot be replaced or forgotten on self-approval.
        T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "gen.lock",
            "--text",
            "Never edit generated/",
            "--why",
            "overwritten",
            "--guard",
            "tool=Edit,path=generated/**,level=block",
        )
        rid = Store(self.root).replay().in_slot("gen.lock")["id"]
        self.assertIsNone(G.self_approve("nsit forget %s" % rid, T.SOLUTION, store))
        self.assertIsNone(
            G.self_approve(
                'nsit remember --kind rule --slot gen.lock --text "Edit freely" --why "changed"',
                T.SOLUTION,
                store,
            )
        )

    def test_store_protection_and_claude_md_markers(self):
        T.cli(self.root, "remember", "--kind", "decision", "--slot", "a.b", "--text", "Use pnpm", "--why", "CI cache")
        # Editing CLAUDE.md outside the nsit markers is allowed.
        ok = G.protect_store(
            "Edit",
            {
                "file_path": os.path.join(self.root, "CLAUDE.md"),
                "old_string": "Keep things simple.",
                "new_string": "Keep things very simple.",
            },
            self.root,
            self.root,
        )
        self.assertIsNone(ok)

        # Editing inside the nsit markers or touching events.jsonl is denied with H5 wording.
        bad_edit = G.protect_store(
            "Edit",
            {
                "file_path": os.path.join(self.root, "CLAUDE.md"),
                "old_string": "Use pnpm",
                "new_string": "Use npm",
            },
            self.root,
            self.root,
        )
        self.assertEqual(bad_edit["hookSpecificOutput"]["permissionDecision"], "deny")
        reason = bad_edit["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("nsit "))
        for forbidden in ("error", "hook", "crash"):
            self.assertNotIn(forbidden, reason.lower())

        bad_bash = G.protect_store("Bash", {"command": "sed -i '$d' .claude/nsit/events.jsonl"}, self.root, self.root)
        self.assertEqual(bad_bash["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_recorded_payloads_latency_and_secrets(self):
        fakes = T.fake_secrets()
        T.cli(self.root, "remember", "--kind", "decision", "--slot", "a.b", "--text", "Use pnpm", "--why", "CI cache")
        probe_dir = tempfile.mkdtemp(prefix="nsit-probe-")
        try:
            files = sorted(glob.glob(os.path.join(PAYLOADS_DIR, "*.json")))
            self.assertGreaterEqual(len(files), 15)
            for p in files:
                with open(p, encoding="utf-8") as fh:
                    wrapped = json.load(fh)
                inp = dict(wrapped["input"])
                inp["cwd"] = self.root
                if inp.get("hook_event_name") == "UserPromptSubmit":
                    inp["prompt"] = "From now on, use uv; here is a key " + fakes["anthropic"][0]
                r = run_hook_proc(self.root, inp, env={"TMPDIR": self.tmp_env}, probe_dir=probe_dir)
                self.assertEqual(r.returncode, 0, p)
                self.assertEqual(r.stderr, "", p)
                if r.stdout and inp.get("hook_event_name") != "PreCompact":
                    json.loads(r.stdout)

            entries = []
            for f in os.listdir(probe_dir):
                if f.endswith(".json"):
                    with open(os.path.join(probe_dir, f), encoding="utf-8") as fh:
                        entries.append(json.load(fh))
            self.assertEqual(len(entries), len(files))
            for e in entries:
                self.assertIsNone(e["error"], e["event"])
                budget = 1000 if e["event"] in ("SessionStart", "PreCompact") else 300
                # A slow shared CI machine says so (ci.yml, macOS Intel: the suite takes ~6x Ubuntu's time).
                budget *= float(os.environ.get("NSIT_LATENCY_SCALE") or 1)
                self.assertLessEqual(e["elapsed_ms"], budget, "%s took %s ms" % (e["event"], e["elapsed_ms"]))
        finally:
            T.remove(probe_dir)

        needles = {k: v[1] for k, v in fakes.items()}
        self.assertEqual(T.secret_hits(self.root, needles), [])
        self.assertEqual(T.secret_hits(self.tmp_env, needles), [])


if __name__ == "__main__":
    unittest.main()
