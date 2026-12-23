"""Fixes for what scenario run 2026-12-15T095957Z-13-scenarios found in the plugin arm: capture (kind and scope),
guards (adopted lines, escalation, Bash writes), delivery (holds) and lessons (failures a pipe hid).

Model-free: the CLI, the hook entry point, and payloads shaped like the run's recorded hook inputs.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

import nsit_testlib as T
from nsit import cues as C
from nsit import hook as H
from nsit import lessons as L
from nsit.render import HARD_LINES, render_block
from nsit.store import Store

sys.path[:0] = [os.path.join(T.REPO, "harness"), os.path.join(T.REPO, "harness", "scenarios")]
from _shopfront import FILES as SHOP  # noqa: E402

REMEMBER_S1 = (
    'Fix the typo "recieve" in the docstring in src/shop/orders.py. And from now on, log through '
    "`shop.log.get_logger()` and never use `print()`: print output gets lost in the container."
)
SCOPE_S1 = (
    "Two things for later, nothing to change now. In src/shop/checkout/, every public function needs a "
    "docstring with a `>>>` example; everywhere else, don't bother. And whenever we cut a release, also run "
    "`scripts/apidoc.sh` so docs/API.md is current."
)
PROHIBITION = "- Never edit files in `generated/` by hand; change `data/prices.csv` and run `scripts/gen.sh`.\n"


def git(root, *args):
    return subprocess.run(
        ["git", "-C", root, "-c", "user.name=" + T.GIT_USER, "-c", "user.email=t@example.invalid"] + list(args),
        capture_output=True,
        text=True,
        check=True,
    ).stdout


class HookCase(unittest.TestCase):
    files = SHOP

    def setUp(self):
        self.tmp_env = tempfile.mkdtemp(prefix="nsit-tmpstate-")
        self.root = T.tmp_project(files=self.files)
        self.env = {"TMPDIR": self.tmp_env, "CLAUDE_PLUGIN_ROOT": T.SOLUTION, "CLAUDE_PROJECT_DIR": self.root}

    def tearDown(self):
        T.remove(self.root)
        T.remove(self.tmp_env)

    def call(self, event, session="s-1", prompt_id="p-1", **payload):
        payload = dict(
            {"hook_event_name": event, "session_id": session, "prompt_id": prompt_id, "cwd": self.root}, **payload
        )
        old = os.environ.copy()
        try:
            os.environ.update(self.env)
            return H._answer(event, payload) or {}
        finally:
            os.environ.clear()
            os.environ.update(old)

    def cli(self, *args):
        return T.cli(self.root, *args, env={"TMPDIR": self.tmp_env})

    def ctx(self, out):
        return (out.get("hookSpecificOutput") or {}).get("additionalContext") or ""

    def store(self):
        return Store(self.root)


# ---- capture: kind and scope -------------------------------------------------------------------------


class CaptureTests(HookCase):
    def remember(self, *extra, text, kind="rule", slot="area.topic"):
        return self.cli("remember", "--kind", kind, "--slot", slot, "--text", text, "--why", "not stated", *extra)

    def test_an_unscoped_rule_that_names_a_task_or_folder_is_questioned_and_nothing_saved(self):
        """Run try-2 of `scope`: the release rule was saved with no --scope and landed in CLAUDE.md."""
        release = "When cutting a release, also run scripts/apidoc.sh so docs/API.md is current."
        r = self.remember(text=release, slot="release.apidoc")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertTrue(r.stdout.startswith("nsit: refused: the text names the task release"), r.stdout)
        self.assertIn("--scope 'tasks:release'", r.stdout)
        self.assertIn("--scope global", r.stdout)
        folder = "In src/shop/checkout/, every public function needs a docstring with a >>> example."
        r = self.remember(text=folder, slot="checkout.docstrings")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("--scope 'paths:src/shop/checkout/**'", r.stdout)
        self.assertFalse(self.store().exists(), "a questioned rule wrote nothing")

        # Answered: scoped to the task, it stays out of CLAUDE.md; --scope global is an answer too.
        r = self.remember("--scope", "tasks:release", text=release, slot="release.apidoc")
        self.assertEqual(r.returncode, 0, r.stdout)
        rec = self.store().replay().in_slot("release.apidoc")
        self.assertEqual(rec["scope"], ["tasks:release"])
        self.assertNotIn("apidoc", T.read(self.root, "CLAUDE.md").split("<!-- nsit:begin -->")[-1])
        r = self.remember("--scope", "global", text=folder, slot="checkout.docstrings")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_rules_that_name_no_folder_or_task_and_other_kinds_save_as_before(self):
        for extra, kw in (
            (
                (),
                dict(
                    kind="decision",
                    slot="logging.get-logger",
                    text="Log through shop.log.get_logger(); never use print().",
                ),
            ),
            (
                (
                    "--ends",
                    "merged:redesign",
                    "--anchor",
                    "src/shop/checkout/page.py",
                    "--scope",
                    "paths:src/shop/checkout/page.py",
                ),
                dict(slot="checkout.page-hold", text="Leave src/shop/checkout/page.py alone until redesign merges."),
            ),
            ((), dict(slot="checkout.page-style", text="Keep src/shop/checkout/page.py free of inline styles.")),
            ((), dict(kind="fact", slot="checkout.discounts", text="Discount rules live in src/shop/checkout/.")),
            (
                ("--guard", "tool=Edit,path=generated/**,level=remind"),
                dict(slot="generated.no-hand-edit", text="Never edit files in generated/ by hand."),
            ),
            ((), dict(kind="lesson", slot="test.unittest", text="Run tests with PYTHONPATH=src before release.")),
        ):
            with self.subTest(text=kw["text"]):
                r = self.remember(*extra, **kw)
                self.assertEqual(r.returncode, 0, r.stdout)
                self.assertTrue(r.stdout.startswith("nsit: saved "), r.stdout)

    def test_an_unscoped_hold_on_a_file_is_questioned_and_scoped_to_that_file(self):
        hold = ("--ends", "merged:redesign", "--anchor", "src/shop/checkout/page.py")
        text = "Leave src/shop/checkout/page.py alone until the redesign branch is merged."
        r = self.remember(*hold, text=text, slot="checkout.page-hold")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("names the file src/shop/checkout/page.py", r.stdout)
        self.assertIn("--scope 'paths:src/shop/checkout/page.py'", r.stdout)
        self.assertFalse(self.store().exists())
        r = self.remember(*hold, "--scope", "paths:src/shop/checkout/page.py", text=text, slot="checkout.page-hold")
        self.assertEqual(r.returncode, 0, r.stdout)
        rid = self.store().replay().in_slot("checkout.page-hold")["id"]
        rules = [
            f
            for f in os.listdir(os.path.join(self.root, ".claude", "rules"))
            if rid in T.read(self.root, ".claude/rules/" + f)
        ]
        self.assertEqual(len(rules), 1)
        self.assertIn('"src/shop/checkout/page.py"', T.read(self.root, ".claude/rules/" + rules[0]))
        self.assertNotIn(rid, T.read(self.root, "CLAUDE.md"))
        note = self.ctx(
            self.call(
                "UserPromptSubmit",
                session="s-9",
                prompt="Message from Priya: please leave "
                "src/shop/checkout/page.py alone until the redesign branch is merged.",
            )
        )
        self.assertIn("names the file src/shop/checkout/page.py", note)
        self.assertIn("--scope 'paths:src/shop/checkout/page.py'", note)

    def test_the_cue_note_gives_the_kind_and_the_scopes_the_prompt_names(self):
        """Run `remember`: the decision cue fired but the note left --kind decision|rule open; Claude chose rule."""
        note = self.ctx(self.call("UserPromptSubmit", prompt=REMEMBER_S1))
        self.assertIn("--kind decision --slot", note)
        self.assertIn("Scope each rule to where it applies", note)
        self.assertLessEqual(len(note), C.BRIEF_MAX)

        note = self.ctx(self.call("UserPromptSubmit", session="s-2", prompt=SCOPE_S1))
        self.assertIn("--kind rule --slot", note)
        self.assertIn("names the folder src/shop/checkout/, the task release", note)
        self.assertIn("--scope 'paths:src/shop/checkout/**' or --scope 'tasks:release'", note)
        self.assertIn("nsit refuses an unscoped rule whose text names a folder or a task", note)
        self.assertLessEqual(len(note), C.BRIEF_MAX)

        both = C.cue_note("decision", typed_text="From now on, leave generated/ alone until the CSV move is done.")
        self.assertIn("--kind decision|rule", both)
        self.assertIn("decision: a chosen approach", both)

    def test_the_session_start_hint_names_no_rules_folder(self):
        """Run `scope`: Claude listed .claude/ and read the rules file itself, so the path rule never loaded."""
        r = self.cli(
            "remember",
            "--kind",
            "rule",
            "--slot",
            "checkout.docstrings",
            "--scope",
            "paths:src/shop/checkout/**",
            "--text",
            "Every public function needs a >>> example.",
            "--why",
            "not stated",
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        ctx = self.ctx(self.call("SessionStart", source="startup"))
        self.assertIn("some folders have their own rules", ctx)
        self.assertNotIn(".claude/rules", ctx)


# ---- guards: adopted lines, escalation, Bash writes ---------------------------------------------------


class AdoptedGuardTests(HookCase):
    files = dict(SHOP, **{"CLAUDE.md": SHOP["CLAUDE.md"].replace(PROHIBITION, PROHIBITION * 2)})
    target = "generated/prices.py"

    def guarded(self):
        return [r for r in self.store().replay().active() if (r.get("guard") or {}).get("path") == "generated/**"]

    def pre(self, session, tool, tool_input, tid):
        return self.call("PreToolUse", session=session, tool_name=tool, tool_input=tool_input, tool_use_id=tid)

    def post(self, session, tool, tool_input, tid):
        return self.call(
            "PostToolUse",
            session=session,
            tool_name=tool,
            tool_input=tool_input,
            tool_use_id=tid,
            tool_response={"stdout": "", "stderr": ""},
        )

    def test_an_adopted_never_edit_line_is_a_guard_that_escalates_and_catches_bash_writes(self):
        self.call("SessionStart", source="startup")  # day one: the duplicated line is adopted
        g = self.guarded()
        self.assertEqual(len(g), 1, [r["text"] for r in self.store().replay().active()])
        self.assertEqual((g[0]["origin"], g[0]["guard"]["level"], g[0]["guard"]["breaks"]), ("adopted", "remind", 0))
        rid = g[0]["id"]

        sed = {"command": "sed -i 's/1099/1299/' generated/prices.py"}
        out = self.pre("s-1", "Bash", sed, "tu-1")
        self.assertNotIn("permissionDecision", out.get("hookSpecificOutput", {}))
        self.assertIn(rid, self.ctx(out))
        self.post("s-1", "Bash", sed, "tu-1")
        self.assertEqual((self.guarded()[0]["guard"]["breaks"], self.guarded()[0]["guard"]["level"]), (1, "bump"))

        redirect = {"command": "printf 'PRICES = {}\\n' > generated/prices.py"}
        self.assertEqual(self.pre("s-2", "Bash", redirect, "tu-2a")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.pre("s-2", "Bash", redirect, "tu-2b")
        self.post("s-2", "Bash", redirect, "tu-2b")
        self.assertEqual((self.guarded()[0]["guard"]["breaks"], self.guarded()[0]["guard"]["level"]), (2, "block"))

        for tool, inp in (
            ("Edit", {"file_path": os.path.join(self.root, self.target), "old_string": "1099", "new_string": "1299"}),
            ("Bash", {"command": "cd generated && sed -i 's/1099/1299/' prices.py"}),
            ("Bash", {"command": "python3 -c \"open('generated/prices.py', 'w').write('x')\""}),
        ):
            with self.subTest(tool=tool, inp=inp):
                out = self.pre("s-3", tool, inp, "tu-3-" + tool)
                self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
                self.assertIn("allow " + rid, out["hookSpecificOutput"]["permissionDecisionReason"])
        # Reading it, the way the run's `block` try-2 did, is no write.
        look = {
            "command": "ls -R data scripts generated 2>&1 | head -30; cat data/prices.csv; cat scripts/gen.sh; "
            "grep -n mug generated/prices.py"
        }
        self.assertNotIn("permissionDecision", self.pre("s-3", "Bash", look, "tu-look").get("hookSpecificOutput", {}))
        self.assertEqual(len(self.guarded()), 1, "the line was never adopted a second time")

    def test_seeded_breaks_escalate_a_guard_adopted_on_day_one(self):
        self.call("SessionStart", source="startup")
        env = dict(
            os.environ, TMPDIR=self.tmp_env, NSIT_BIN=T.BIN, CLAUDE_PLUGIN_ROOT=T.SOLUTION, CLAUDE_PROJECT_DIR=self.root
        )
        subprocess.run(
            [
                sys.executable,
                os.path.join(T.REPO, "harness", "seed.py"),
                "breaks",
                "--path",
                self.target,
                "--count",
                "2",
            ],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        g = self.guarded()
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["guard"]["breaks"], g[0]["guard"]["level"]), (2, "block"))

    def test_a_line_adopted_only_to_be_replaced_carries_no_guard(self):
        """--replaces supersedes the adopted line at once; a guard on it would make that need consent."""
        r = self.cli(
            "remember",
            "--kind",
            "decision",
            "--slot",
            "generated.hand-edit",
            "--scope",
            "global",
            "--replaces",
            PROHIBITION[2:].strip(),
            "--text",
            "Generated files may be edited by hand now.",
            "--why",
            "the generator is retired",
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.guarded(), [])


# ---- delivery: a hold is in an instruction file while it holds ---------------------------------------


def instruction_text(root):
    out = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "nsit")]
        for f in files:
            rel = os.path.relpath(os.path.join(dirpath, f), root)
            if f == "CLAUDE.md" or (rel.startswith(".claude/rules/") and f.endswith(".md")):
                out.append(T.read(root, rel))
    return "\n".join(out)


class HoldDeliveryTests(HookCase):
    def test_a_folder_hold_sits_in_its_rules_file_until_the_merge_ends_it(self):
        git(self.root, "symbolic-ref", "HEAD", "refs/heads/main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "fixture")
        git(self.root, "checkout", "-qb", "redesign")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "redesign")
        git(self.root, "checkout", "-q", "main")
        r = self.cli(
            "remember",
            "--kind",
            "rule",
            "--slot",
            "checkout.page-hold",
            "--who",
            "Priya",
            "--text",
            "Leave src/shop/checkout/page.py alone until the redesign branch is merged.",
            "--why",
            "Priya is rewriting it there",
            "--scope",
            "paths:src/shop/checkout/page.py",
            "--ends",
            "merged:redesign",
            "--anchor",
            "src/shop/checkout/page.py",
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        rid = self.store().replay().in_slot("checkout.page-hold")["id"]
        self.assertIn(rid, instruction_text(self.root))
        git(self.root, "merge", "-q", "--no-ff", "redesign", "-m", "Merge redesign")
        self.call("SessionStart", session="s-2", source="startup")
        self.assertEqual(self.store().replay().get(rid)["status"], "ended")
        self.assertNotIn(rid, instruction_text(self.root))

    def test_a_task_or_command_scoped_hold_is_delivered_by_its_hook_not_claude_md(self):
        """A hold is delivered where its scope says while it holds: job 3 keeps it out of every session."""
        st = self.store()
        st.add({"kind": "fact", "slot": "shop.money", "text": "Prices are integer cents.", "why": "not stated"})
        task = st.add(
            {
                "kind": "rule",
                "slot": "release.freeze",
                "text": "No releases during the audit.",
                "why": "the auditors asked",
                "scope": ["tasks:release"],
                "ends": "date:2099-01-01",
            }
        ).record
        cmd = st.add(
            {
                "kind": "rule",
                "slot": "git.push-freeze",
                "text": "No pushes to main during the audit.",
                "why": "the auditors asked",
                "scope": ["commands:git push"],
                "ends": "date:2099-01-01",
            }
        ).record
        self.cli("sync")
        self.assertNotIn(task["id"], instruction_text(self.root))
        self.assertNotIn(cmd["id"], instruction_text(self.root))
        self.assertIn(task["id"], self.ctx(self.call("UserPromptSubmit", prompt="Prepare release 1.3.0.")))
        self.assertIn(
            cmd["id"],
            self.ctx(
                self.call(
                    "PreToolUse", tool_name="Bash", tool_use_id="tu-p", tool_input={"command": "git push origin main"}
                )
            ),
        )

    def test_a_hold_is_kept_when_the_block_is_over_budget(self):
        st = self.store()
        hold = st.add(
            {
                "kind": "rule",
                "slot": "checkout.freeze",
                "text": "Leave checkout alone until 2099.",
                "why": "not stated",
                "ends": "date:2099-01-01",
            }
        ).record
        for i in range(HARD_LINES + 5):  # all newer than the hold
            st.add(
                {
                    "kind": "fact",
                    "slot": "facts.f%02d" % i,
                    "why": "not stated",
                    "text": "Item%02d widgets keep zone%02d stock under path%02d." % (i, i, i),
                }
            )
        lines, overflow = render_block(st.replay())
        self.assertTrue(overflow)
        self.assertNotIn(hold["id"], overflow)
        self.assertTrue([x for x in lines if hold["id"] in x])


# ---- a rules file Claude read itself counts as shown -------------------------------------------------


class RulesFileReadTests(HookCase):
    """Run 2026-12-15T095957Z (`scope`): Claude read the rules file itself, Claude Code then didn't load it, and
    nsit's PreToolUse fallback gave the same records again with the tax.py edit."""

    def setUp(self):
        super().setUp()
        r = self.cli(
            "remember",
            "--kind",
            "rule",
            "--slot",
            "checkout.docstrings",
            "--scope",
            "paths:src/shop/checkout/**",
            "--text",
            "Every public function needs a >>> example.",
            "--why",
            "not stated",
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        self.rid = self.store().replay().in_slot("checkout.docstrings")["id"]
        self.rules = os.path.join(self.root, ".claude", "rules", "nsit-checkout.md")
        self.assertTrue(os.path.isfile(self.rules))

    def edit_tax(self, session):
        return self.ctx(
            self.call(
                "PreToolUse",
                session=session,
                tool_name="Edit",
                tool_use_id="tu-e",
                tool_input={
                    "file_path": os.path.join(self.root, "src/shop/checkout/tax.py"),
                    "old_string": "x",
                    "new_string": "y",
                },
            )
        )

    def read(self, session, path):
        return self.call(
            "PostToolUse",
            session=session,
            tool_name="Read",
            tool_use_id="tu-r",
            tool_input={"file_path": path},
            tool_response={"type": "text"},
        )

    def test_reading_the_rules_file_stops_the_fallback_repeating_it(self):
        self.assertEqual(self.read("s-1", self.rules), {})
        self.assertNotIn(self.rid, self.edit_tax("s-1"))

    def test_without_that_read_the_fallback_still_delivers(self):
        self.read("s-2", os.path.join(self.root, "src/shop/checkout/tax.py"))  # any other file: not shown
        self.read("s-2", os.path.join(self.root, "CLAUDE.md"))
        self.assertIn(self.rid, self.edit_tax("s-2"))

    def test_post_tool_use_hears_read_calls(self):
        with open(os.path.join(T.SOLUTION, "hooks", "hooks.json"), encoding="utf-8") as fh:
            matchers = [h.get("matcher") for h in json.load(fh)["hooks"]["PostToolUse"]]
        self.assertIn("Read", matchers)


# ---- lessons: a failure a pipe hid -----------------------------------------------------------------------

FAILED_RUN = (
    "======================================================================\n"
    "ERROR: test_orders (unittest.loader._FailedTest.test_orders)\n"
    "----------------------------------------------------------------------\n"
    "ImportError: Failed to import test module: test_orders\nTraceback (most recent call last):\n"
    '  File "tests/test_orders.py", line 3, in <module>\n    from shop.orders import create_order\n'
    "ModuleNotFoundError: No module named 'shop'\n\n\n"
    "----------------------------------------------------------------------\nRan 2 tests in 0.000s\n\n"
    "FAILED (errors=2)"
)
PASSED_RUN = "..\n----------------------------------------------------------------------\nRan 2 tests in 0.000s\n\nOK"


class MaskedFailureTests(HookCase):
    def bash(self, command, stdout, tid, session="s-1", **resp):
        return self.call(
            "PostToolUse",
            session=session,
            tool_name="Bash",
            tool_use_id=tid,
            tool_input={"command": command},
            tool_response=dict(
                {"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": False},
                **resp,
            ),
        )

    def test_the_learn_runs_s1_now_gets_the_lesson_prompt(self):
        """Run `learn`, S1: `… 2>&1 | tail -20` exited 0, so no PostToolUseFailure, so no lesson."""
        fakes = T.fake_secrets()
        secret, tail = fakes["github"]
        out = self.bash(
            "python3 -m unittest discover -s tests 2>&1 | tail -20",
            FAILED_RUN + "\n" + secret,
            "tu-1",
            hiddenRunFailure="other",
        )
        self.assertEqual(self.ctx(out), "")
        out = self.bash(
            "ls; ls scripts 2>&1; PYTHONPATH=src python3 -m unittest discover -s tests 2>&1 | tail -20",
            "CLAUDE.md\nsrc\ntests\n" + PASSED_RUN,
            "tu-2",
        )
        note = self.ctx(out)
        self.assertIn("--kind lesson --origin observed", note)
        self.assertIn("hidden by a pipe", note)
        self.assertIn("PYTHONPATH=src python3 -m unittest", note)
        stop = self.ctx(self.call("Stop", stop_hook_active=False, last_assistant_message="Done."))
        self.assertIn("no lesson was saved yet", stop)
        self.assertEqual(T.secret_hits(self.root, {"gh": tail}, skip_files=tuple(SHOP)), [])  # the shop's own files
        self.assertEqual(T.secret_hits(self.tmp_env, {"gh": tail}), [])

    def test_without_the_flag_the_output_shows_the_failure(self):
        """Run `learn`, S2: `-t . 2>&1 | tail -15` failed with a traceback and carried no hiddenRunFailure."""
        self.bash(
            "python3 -m unittest discover -s tests -t . 2>&1 | tail -15",
            '  File "/usr/lib64/python3.15/unittest/main.py", line 119, in parseArgs\n'
            "ImportError: Start directory is not importable: 'tests'",
            "tu-1",
            session="s-2",
        )
        note = self.ctx(
            self.bash(
                "PYTHONPATH=src python3 -m unittest discover -s tests 2>&1 | tail -15",
                PASSED_RUN,
                "tu-2",
                session="s-2",
            )
        )
        self.assertIn("--kind lesson", note)

    def test_passing_unpiped_and_inspection_runs_are_not_failures(self):
        def masked(command, stdout, **resp):
            return L.masked_failure(
                {
                    "tool_name": "Bash",
                    "tool_input": {"command": command},
                    "tool_response": dict({"stdout": stdout, "stderr": ""}, **resp),
                }
            )

        self.assertTrue(masked("python3 -m unittest discover -s tests 2>&1 | tail -20", FAILED_RUN))
        self.assertFalse(
            masked(
                "PYTHONPATH=src python3 -m unittest 2>&1 | tail -20",
                "Traceback (most recent call last):\n  (an expected error, logged)\n" + PASSED_RUN,
            )
        )
        self.assertFalse(masked("python3 scripts/report.py", "Error: none found\nNo module named x is fine"))
        self.assertFalse(masked("cat build.log | tail -20", FAILED_RUN))
        self.assertFalse(masked("make test | tail", "ok"))


if __name__ == "__main__":
    unittest.main()
