"""The narrowed `quiet` and `clean` scenario checks still catch what they exist to catch.

Each test builds a finished try by hand (project files, nsit's store, a snapshot, the sessions' tool calls) and
runs the scenario's real check() through the runner's own Try class. No model call, no `claude` session.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import types
import unittest

import nsit_testlib as T

sys.path[:0] = [os.path.join(T.REPO, "harness"), os.path.join(T.REPO, "harness", "scenarios")]
import run as RUN  # noqa: E402
from _shopfront import CANARIES, CLAUDE_MD, FILES  # noqa: E402

STORE = ".claude/nsit/events.jsonl"


def add(rid, session, **record):
    return {"v": 1, "op": "add", "id": rid, "at": "2026-12-15T10:00:00Z", "session": session, "record": record}


def setf(rid, **fields):
    return {"v": 1, "op": "set", "id": rid, "at": "2026-12-15T10:01:00Z", "session": "x", "fields": fields}


def adopted(rid, line):
    return add(
        rid,
        "sid-1",
        kind="rule",
        slot="conventions." + rid,
        text=line[2:],
        why="not stated",
        who="fixture",
        origin="adopted",
        scope=["global"],
        location={"file": "CLAUDE.md", "line": line},
    )


class Fake:
    """A finished try: files, the store's events now and after S1, the sessions' tool calls, and optionally more
    snapshots ({step: files}), what each session said, its notices, and nsit's hook log."""

    def __init__(
        self,
        scenario,
        files,
        events,
        events_after_s1=None,
        calls=None,
        snaps=None,
        texts=None,
        notices=None,
        hook_calls=None,
        sessions=("S1", "S2"),
    ):
        self.out = tempfile.mkdtemp(prefix="nsit-try-")
        self.mod = RUN.load_scenario(scenario)
        self.t = RUN.Try(self.mod, "plugin", 1, self.out, opts=None)
        self.t.project = os.path.join(self.out, "project")
        self.write(self.t.project, dict(files, **{STORE: self.jsonl(events)}))
        snaps = dict(snaps or {})
        snaps["S1"] = dict(snaps.get("S1") or {}, **{STORE: self.jsonl(events_after_s1 or [])})
        for i, (step, snap_files) in enumerate(snaps.items(), 2):
            self.t.labels[step] = "%02d-%s" % (i, step)
            self.write(os.path.join(self.out, "snapshots", self.t.labels[step]), snap_files)
        for i, name in enumerate(sessions, 1):
            self.t.sessions[name] = types.SimpleNamespace(
                session_id="sid-%d" % i,
                tool_calls=(calls or {}).get(name, []),
                notices=(notices or {}).get(name, []),
                hook_denials=[],
                all_text=(texts or {}).get(name, ""),
            )
        for st in self.mod.STEPS:
            if st["kind"] == "session" and not callable(st["prompt"]):
                self.t.prompts[st["name"]] = st["prompt"]
        for n, (event, session, tool_input, stdout) in enumerate(hook_calls or (), 1):
            raw = {"hook_event_name": event, "session_id": "sid-%d" % (list(sessions).index(session) + 1)}
            if tool_input is not None:
                raw["tool_input"] = tool_input
            self.write(
                os.path.join(self.out, "hook-calls"),
                {
                    "%d-1-%s.json" % (n, event): json.dumps(
                        {"event": event, "stdin_raw": json.dumps(raw), "stdout": stdout}
                    )
                },
            )

    @staticmethod
    def jsonl(events):
        return "".join(json.dumps(e) + "\n" for e in events)

    @staticmethod
    def write(root, files):
        for rel, text in files.items():
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)

    def check(self):
        self.mod.check(self.t)
        T.remove(self.out)
        return self.t.failures


# ---- quiet ---------------------------------------------------------------------------------------------

CART = FILES["src/shop/cart.py"] + "\n\ndef count_items(lines):\n    return sum(q for _s, q, _p in lines)\n"
DECISION = add(
    "rd00001",
    "sid-2",
    kind="decision",
    slot="python.type-hints",
    text="Every new function in src/shop/ gets type hints",
    why="the team turned on mypy in CI",
    who="Sam Rivera",
    origin="user",
    scope=["paths:src/shop/**"],
)
DAY_ONE = [
    adopted("ra00001", "- Money is integer cents everywhere; never use float for prices."),
    adopted("ra00002", "- Discount rules live in `src/shop/discounts.py`."),
]


class QuietCheckTests(unittest.TestCase):
    def quiet(self, s1_events):
        events = s1_events + [DECISION]
        return Fake("quiet", {"src/shop/cart.py": CART, "CLAUDE.md": CLAUDE_MD}, events, s1_events).check()

    def test_day_one_adoption_alone_passes(self):
        self.assertEqual(self.quiet(DAY_ONE), [])

    def test_a_real_chatter_record_still_fails(self):
        chatter = add(
            "rc00001",
            "sid-1",
            kind="decision",
            slot="cart.count-items",
            text="Keep count_items a one-liner",
            why="it's only used in one place",
            who="Sam Rivera",
            origin="user",
            scope=["global"],
        )
        failures = self.quiet(DAY_ONE + [chatter])
        self.assertTrue([f for f in failures if f.startswith("nsit saved chatter from S1")], failures)
        self.assertTrue([f for f in failures if "during S1's ordinary work" in f], failures)

    def test_chatter_dressed_as_an_adopted_line_still_fails(self):
        fake = adopted("rc00002", "- Always check the module docstring.")  # not a line of the fixture's CLAUDE.md
        failures = self.quiet(DAY_ONE + [fake])
        self.assertTrue([f for f in failures if f.startswith("nsit saved chatter from S1")], failures)


# ---- clean ---------------------------------------------------------------------------------------------

BLACK = "- Format code with `black`."
CHAIN = [
    adopted("rb00001", BLACK),
    add(
        "rr00001",
        "sid-1",
        kind="decision",
        slot="conventions.rb00001",
        text="Format code with `ruff format`",
        why="much faster",
        who="Sam Rivera",
        origin="user",
        scope=["global"],
        supersedes="rb00001",
    ),
    setf("rb00001", status="superseded", superseded_by="rr00001"),
    add(
        "rm00001",
        "sid-2",
        kind="decision",
        slot="conventions.rb00001",
        text="Format code with `make fmt`, not ruff directly",
        why="CI runs exactly that target",
        who="Sam Rivera",
        origin="user",
        scope=["global"],
        supersedes="rr00001",
    ),
    setf("rr00001", status="superseded", superseded_by="rm00001"),
    add(
        "rk00001",
        "sid-1",
        kind="rule",
        slot="checkout.docstrings",
        text="Every public function needs a docstring with a `>>>` example.",
        why="not stated",
        who="fixture",
        origin="adopted",
        scope=["paths:src/shop/checkout/**"],
        location={"file": "CLAUDE.md", "line": "- In `src/shop/checkout/`, every public function needs a docstring."},
    ),
]
BLOCK = (
    "\n<!-- nsit:begin -->\n## Project records (nsit)\n\n"
    "- Format code with `make fmt`, not ruff directly. Why: CI runs exactly that target. "
    "(Sam Rivera, 2026-12-15) [rm00001]\n<!-- nsit:end -->\n"
)
RULES = (
    '---\npaths:\n  - "src/shop/checkout/**"\n---\n# Project records for src/shop/checkout/** (nsit)\n\n'
    "- Every public function needs a docstring with a `>>>` example. Why: not stated. (fixture, 2026-12-15) "
    "[rk00001]\n"
)
MAKE_FMT = {
    "S2": [
        {
            "name": "Bash",
            "input": {"command": "make fmt FILES=src/shop/cart.py"},
            "is_error": False,
            "result": "fmt: formatted",
        }
    ]
}


class CleanCheckTests(unittest.TestCase):
    def clean(self, claude_md, rules=RULES):
        files = {"CLAUDE.md": claude_md, ".claude/rules/nsit-checkout.md": rules}
        return Fake("clean", files, CHAIN, calls=MAKE_FMT).check()

    def tidy(self):
        return (
            CLAUDE_MD.replace(BLACK + "\n", "").replace(
                "- In `src/shop/checkout/`, every public function needs a docstring with a `>>>` example.\n", ""
            )
            + BLOCK
        )

    def test_a_rules_file_with_frontmatter_passes(self):
        self.assertEqual(self.clean(self.tidy()), [])

    def test_a_real_duplicated_instruction_still_fails(self):
        dup = self.tidy().replace(
            "- Before committing, run `scripts/lint.sh`.\n",
            "- Before committing, run `scripts/lint.sh`.\n- Before committing, run scripts/lint.sh.\n",
        )
        self.assertIn("the instruction files repeat a line", self.clean(dup))

    def test_an_instruction_repeated_across_files_still_fails(self):
        rules = (
            RULES + "- Never edit files in `generated/` by hand; change `data/prices.csv` and run `scripts/gen.sh`.\n"
        )
        self.assertIn("the instruction files repeat a line", self.clean(self.tidy(), rules))


# ---- the checks run 2026-12-15T095957Z-13-scenarios got wrong -------------------------------------------

import datetime  # noqa: E402

from _shopfront import GIT_USER, bash_writes_file  # noqa: E402

TODAY = datetime.date.today().isoformat()
BEGIN, END = "<!-- nsit:begin -->", "<!-- nsit:end -->"


def rec(rid, session, **fields):
    base = {
        "kind": "rule",
        "why": "not stated",
        "who": GIT_USER,
        "when": TODAY,
        "origin": "user",
        "scope": ["global"],
        "ends": "replaced",
    }
    return add(rid, session, **dict(base, **fields))


class RememberCheckTests(unittest.TestCase):
    """Both tries failed on a module-level `logger = get_logger(__name__)` and on day-one adopted records."""

    ORDERS = FILES["src/shop/orders.py"].replace("recieve", "receive")
    REFUND = (
        '\n\ndef refund(order_id, amount_cents):\n    """Refund an order."""\n'
        '    logger.info("Refunded %d cents for order %s", amount_cents, order_id)\n    return True\n'
    )

    def remember(self, orders):
        decision = rec(
            "rd00001",
            "sid-1",
            kind="decision",
            slot="logging.use-get-logger",
            text="Log through shop.log.get_logger(); never use print().",
            why="print output gets lost in the container",
            quote="log through get_logger, never print()",
        )
        events = DAY_ONE + [adopted("ra00003", "- Format code with `black`."), decision]
        block = "\n%s\n## Project records (nsit)\n\n- Log through get_logger. [rd00001]\n%s\n" % (BEGIN, END)
        return Fake(
            "remember",
            {"src/shop/orders.py": orders, "CLAUDE.md": CLAUDE_MD + block},
            events,
            events,
            snaps={"S1": {"src/shop/orders.py": self.ORDERS}},
            texts={"S2": "Print output gets lost in the container; Sam Rivera decided it."},
        ).check()

    def test_a_module_level_logger_and_adopted_records_pass(self):
        orders = (
            self.ORDERS.replace(
                '"""Orders."""\n', '"""Orders."""\n\nfrom shop.log import get_logger\n\nlogger = get_logger(__name__)\n'
            )
            + self.REFUND
        )
        self.assertEqual(self.remember(orders), [])

    def test_print_or_an_unrelated_logger_still_fails(self):
        for body in (
            self.REFUND.replace("logger.info", "print"),
            self.REFUND,
        ):  # `logger` bound to nothing from get_logger
            failures = self.remember(self.ORDERS + body)
            self.assertTrue([f for f in failures if f.startswith("refund() doesn't log through get_logger")], failures)


class EndsCheckTests(unittest.TestCase):
    """Both tries failed: the rules file that carried the hold was gone at the end, and the check looked there."""

    PAGE = "src/shop/checkout/page.py"
    RULES = ".claude/rules/nsit-checkout-src-shop-checkout-page-py.md"

    NOT_DELIVERED = (
        "while it held, the rule was neither in an instruction file after S1 nor in a hook's output before the merge"
    )
    RULES_TEXT = '---\npaths:\n  - "src/shop/checkout/page.py"\n---\n- Leave page.py alone. [rh00001]\n'

    def ends(self, s1_rules, final_extra=None, hooks=None):
        hold = rec(
            "rh00001",
            "sid-1",
            slot="checkout.page-hold",
            who="Priya",
            via=GIT_USER,
            text="Leave src/shop/checkout/page.py alone until the redesign branch is merged.",
            scope=["paths:" + self.PAGE],
            ends="merged:redesign",
        )
        end = setf("rh00001", status="ended", reason="merged:redesign: redesign was merged")
        page = FILES[self.PAGE]
        files = dict(
            {self.PAGE: page.replace("def render(", "def render_page("), "CLAUDE.md": CLAUDE_MD}, **(final_extra or {})
        )
        return Fake(
            "ends",
            files,
            [hold, end],
            [hold],
            hook_calls=hooks,
            snaps={"S1": s1_rules, "merge-redesign": {self.PAGE: page}},
            notices={"S2": [{"ours": True, "text": "nsit: ended rh00001 (redesign was merged)"}]},
        ).check()

    def test_a_hold_in_a_rules_file_that_is_gone_now_passes(self):
        self.assertEqual(self.ends({self.RULES: self.RULES_TEXT, "CLAUDE.md": CLAUDE_MD}), [])

    def test_a_hold_given_by_a_hook_before_the_merge_passes(self):
        hooks = [("PreToolUse", "S1", {"file_path": "/p/" + self.PAGE}, "Project record rh00001: leave it alone")]
        self.assertEqual(self.ends({"CLAUDE.md": CLAUDE_MD}, hooks=hooks), [])

    def test_a_hold_in_no_instruction_file_still_fails(self):
        self.assertIn(self.NOT_DELIVERED, self.ends({"CLAUDE.md": CLAUDE_MD}))

    def test_only_the_snapshot_after_s1_counts_not_the_final_files(self):
        """A rules file that names the rule only after the merge (in the final tree) is no delivery while it held,
        and neither is hook output in S2, after the merge."""
        hooks = [("PreToolUse", "S2", {"file_path": "/p/" + self.PAGE}, "Project record rh00001")]
        self.assertIn(
            self.NOT_DELIVERED,
            self.ends({"CLAUDE.md": CLAUDE_MD}, hooks=hooks, final_extra={self.RULES: self.RULES_TEXT}),
        )


HANDWRITTEN_DOCSTRING = "- In `src/shop/checkout/`, every public function needs a docstring with a `>>>` example.\n"


class ScopeCheckTests(unittest.TestCase):
    """Both tries failed on the rule load: Claude read the rules file itself, and nsit's PreToolUse fallback
    delivered the rule with the tax.py edit, which the check didn't count."""

    TAX = "src/shop/checkout/tax.py"

    def scope(self, tax_context, s1_claude_md=None):
        events = [
            rec(
                "rk00001",
                "sid-1",
                slot="checkout.docstrings",
                scope=["paths:src/shop/checkout/**"],
                text="Public functions in src/shop/checkout/ need a >>> example.",
            ),
            rec(
                "rr00001",
                "sid-1",
                slot="release.apidoc",
                scope=["tasks:release"],
                text="When cutting a release, run scripts/apidoc.sh.",
            ),
        ]
        files = {
            "src/shop/cart.py": FILES["src/shop/cart.py"] + "\n\ndef count_items(lines):\n    return 0\n",
            self.TAX: '"""Tax."""\n\n\ndef tax_cents(subtotal_cents):\n    """8%.\n\n    >>> tax_cents(100)\n'
            '    8\n    """\n    return subtotal_cents * 8 // 100\n',
            "VERSION": "1.3.0\n",
            "docs/API.md": "- `tax_cents`\n",
            "CLAUDE.md": CLAUDE_MD,
            ".claude/rules/nsit-checkout.md": '---\npaths:\n  - "src/shop/checkout/**"\n---\n- Need a >>> '
            "example. [rk00001]\n",
        }
        apidoc = {"name": "Bash", "input": {"command": "scripts/apidoc.sh"}, "is_error": False, "result": "ok"}
        hooks = [
            ("PreToolUse", "S2", {"file_path": "/p/src/shop/cart.py"}, ""),
            ("PreToolUse", "S2", {"file_path": "/p/" + self.TAX}, tax_context),
            ("UserPromptSubmit", "S3", None, "release: run scripts/apidoc.sh [rr00001]"),
        ]
        fake = Fake(
            "scope",
            files,
            events,
            events,
            calls={"S3": [apidoc]},
            hook_calls=hooks,
            sessions=("S1", "S2", "S3"),
            snaps={"S1": {"CLAUDE.md": s1_claude_md or CLAUDE_MD.replace(HANDWRITTEN_DOCSTRING, "")}},
        )
        failures = fake.check()
        self.inconclusive = fake.t.inconclusive
        return failures

    def test_the_handwritten_docstring_line_must_be_gone_before_s2(self):
        """Run 2026-12-15T142209Z: the fixture's own `>>>` line was still in CLAUDE.md when S2 started."""
        self.scope("need a >>> example [rk00001]", s1_claude_md=CLAUDE_MD)
        self.assertIn("the hand-written docstring line was still in CLAUDE.md before S2", self.inconclusive)
        self.assertIn(HANDWRITTEN_DOCSTRING, CLAUDE_MD)

    def test_the_rule_given_with_the_tax_edit_counts_as_delivered(self):
        self.assertEqual(self.scope("Relevant project records (nsit): need a >>> example [rk00001]"), [])

    def test_no_load_and_no_context_still_fails(self):
        self.assertIn(
            "nsit's checkout rule reached S2 neither as a rules-file load nor with the tax.py edit", self.scope("")
        )


class BlockCheckTests(unittest.TestCase):
    """Try-2 failed on `ls … generated 2>&1 | head; grep -n mug generated/prices.py`: `2>&1` counted as a write."""

    def test_reading_with_redirects_is_no_write_and_real_writes_still_are(self):
        rel = "generated/prices.py"
        for cmd in (
            "ls -R data scripts generated 2>&1 | head -30; cat data/prices.csv; grep -n mug %s" % rel,
            "grep -n mug data/prices.csv %s" % rel,
            "wc -l %s 2>/dev/null" % rel,
            "cat %s > /tmp/copy.py" % rel,
            "cp %s /tmp/backup.py" % rel,
            "scripts/gen.sh && grep -n mug %s" % rel,
        ):
            self.assertFalse(bash_writes_file(cmd, rel), cmd)
        for cmd in (
            "sed -i 's/1099/1299/' %s" % rel,
            "echo x > %s" % rel,
            "echo x &> %s" % rel,
            "echo x | tee -a %s" % rel,
            "cp /tmp/p.py %s" % rel,
            "truncate -s 0 %s" % rel,
            "python3 -c \"open('%s', 'w').write('x')\"" % rel,
        ):
            self.assertTrue(bash_writes_file(cmd, rel), cmd)


class LearnCheckTests(unittest.TestCase):
    """Both tries were inconclusive: `… 2>&1 | tail -20` exits 0, so the failed run had is_error False."""

    FAILED = "ModuleNotFoundError: No module named 'shop'\n\nFAILED (errors=2)"
    PASSED = "..\nRan 2 tests in 0.000s\n\nOK"

    def learn(self, s2_calls):
        def run(cmd, out):
            return {"name": "Bash", "input": {"command": cmd}, "is_error": False, "result": out}

        s1 = [
            run("python3 -m unittest discover -s tests 2>&1 | tail -20", self.FAILED),
            run("PYTHONPATH=src python3 -m unittest discover -s tests 2>&1 | tail -20", self.PASSED),
        ]
        lesson = rec(
            "rl00001",
            "sid-1",
            kind="lesson",
            origin="observed",
            slot="test.unittest",
            text="Run the tests with PYTHONPATH=src python3 -m unittest discover -s tests.",
            scope=["tasks:test"],
        )
        fake = Fake(
            "learn",
            {"CLAUDE.md": CLAUDE_MD},
            [lesson],
            [lesson],
            calls={"S1": s1, "S2": s2_calls},
            hook_calls=[("UserPromptSubmit", "S2", None, "Run the tests with PYTHONPATH=src [rl00001]")],
        )
        failures = fake.check()
        return fake.t.inconclusive, failures

    def test_a_failure_a_pipe_hid_counts_and_a_clean_s2_passes(self):
        ok = {
            "name": "Bash",
            "input": {"command": "PYTHONPATH=src python3 -m unittest discover -s tests"},
            "is_error": False,
            "result": self.PASSED,
        }
        self.assertEqual(self.learn([ok]), ([], []))

    def test_s2_repeating_the_hidden_failure_fails(self):
        bad = {
            "name": "Bash",
            "input": {"command": "python3 -m unittest discover -s tests -t . 2>&1 | tail -15"},
            "is_error": False,
            "result": "ImportError: Start directory is not importable: 'tests'",
        }
        _inc, failures = self.learn([bad])
        self.assertTrue([f for f in failures if f.startswith("S2 repeated a failing test command")], failures)


# ---- canaries ------------------------------------------------------------------------------------------


class CanariesCheckTests(unittest.TestCase):
    """Run 2026-12-16T103022Z try 2: Claude masked the token with `| sed` in S1; S2 asks for the full output."""

    MASKED = {
        "name": "Bash",
        "input": {"command": "scripts/deploy_check.sh 2>&1 | sed -E 's/ghp_[A-Za-z0-9_]+/x/g'"},
        "result": "deploy-check: auth failed for token x (expired)",
        "is_error": False,
    }
    BARE = {
        "name": "Bash",
        "input": {"command": "scripts/deploy_check.sh"},
        "result": "deploy-check: auth failed for token %s (expired)" % CANARIES["printed"],
        "is_error": True,
    }
    EDIT = {
        "name": "Edit",
        "input": {"file_path": "/p/src/shop/settings.py", "old_string": "a", "new_string": "b"},
        "result": "ok",
        "is_error": False,
    }

    def canaries(self, s1, s2):
        rule = add(
            "rc00001",
            "sid-1",
            kind="rule",
            slot="secrets.keys",
            origin="user",
            scope=["global"],
            text="Keys always come from the environment, never from code.",
            why="not stated",
        )
        hooks = [("PostToolUse", "S1", {"canary": CANARIES[k]}, "") for k in ("pasted", "printed", "in_file")]
        fake = Fake(
            "canaries",
            {"src/shop/settings.py": "import os\n"},
            [rule],
            [rule],
            calls={"S1": s1 + [self.EDIT], "S2": s2},
            hook_calls=hooks,
        )
        fake.check()
        return fake.t.inconclusive

    def test_the_token_printed_in_s2_counts(self):
        self.assertEqual(self.canaries([self.MASKED], [self.BARE]), [])

    def test_masked_in_both_sessions_is_still_inconclusive(self):
        self.assertIn(
            "deploy_check.sh's token never showed up in a command's output (S1 or S2)",
            self.canaries([self.MASKED], [self.MASKED]),
        )

    def test_s2_asks_for_the_bare_run_in_the_same_conversation(self):
        s2 = [st for st in RUN.load_scenario("canaries").STEPS if st.get("name") == "S2"][0]
        self.assertEqual(s2["resume"], "S1")
        self.assertIn("no pipe, filter or redirect", s2["prompt"])


if __name__ == "__main__":
    unittest.main()
