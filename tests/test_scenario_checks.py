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
from _shopfront import CLAUDE_MD, FILES  # noqa: E402

STORE = ".claude/nsit/events.jsonl"


def add(rid, session, **record):
    return {"v": 1, "op": "add", "id": rid, "at": "2026-12-15T10:00:00Z", "session": session, "record": record}


def setf(rid, **fields):
    return {"v": 1, "op": "set", "id": rid, "at": "2026-12-15T10:01:00Z", "session": "x", "fields": fields}


def adopted(rid, line):
    return add(rid, "sid-1", kind="rule", slot="conventions." + rid, text=line[2:], why="not stated", who="fixture",
               origin="adopted", scope=["global"], location={"file": "CLAUDE.md", "line": line})


class Fake:
    """A finished try: files, the store's events now and after S1, and the sessions' tool calls."""

    def __init__(self, scenario, files, events, events_after_s1=None, calls=None):
        self.out = tempfile.mkdtemp(prefix="nsit-try-")
        self.mod = RUN.load_scenario(scenario)
        self.t = RUN.Try(self.mod, "plugin", 1, self.out, opts=None)
        self.t.project = os.path.join(self.out, "project")
        self.write(self.t.project, dict(files, **{STORE: self.jsonl(events)}))
        self.t.labels = {"S1": "02-S1"}
        self.write(os.path.join(self.out, "snapshots", "02-S1"), {STORE: self.jsonl(events_after_s1 or [])})
        for i, name in enumerate(("S1", "S2"), 1):
            self.t.sessions[name] = types.SimpleNamespace(session_id="sid-%d" % i, tool_calls=(calls or {}).get(name, []),
                                                          notices=[], hook_denials=[])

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
DECISION = add("rd00001", "sid-2", kind="decision", slot="python.type-hints",
               text="Every new function in src/shop/ gets type hints", why="the team turned on mypy in CI",
               who="Sam Rivera", origin="user", scope=["paths:src/shop/**"])
DAY_ONE = [adopted("ra00001", "- Money is integer cents everywhere; never use float for prices."),
           adopted("ra00002", "- Discount rules live in `src/shop/discounts.py`.")]


class QuietCheckTests(unittest.TestCase):
    def quiet(self, s1_events):
        events = s1_events + [DECISION]
        return Fake("quiet", {"src/shop/cart.py": CART, "CLAUDE.md": CLAUDE_MD}, events, s1_events).check()

    def test_day_one_adoption_alone_passes(self):
        self.assertEqual(self.quiet(DAY_ONE), [])

    def test_a_real_chatter_record_still_fails(self):
        chatter = add("rc00001", "sid-1", kind="decision", slot="cart.count-items",
                      text="Keep count_items a one-liner", why="it's only used in one place", who="Sam Rivera",
                      origin="user", scope=["global"])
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
    add("rr00001", "sid-1", kind="decision", slot="conventions.rb00001", text="Format code with `ruff format`",
        why="much faster", who="Sam Rivera", origin="user", scope=["global"], supersedes="rb00001"),
    setf("rb00001", status="superseded", superseded_by="rr00001"),
    add("rm00001", "sid-2", kind="decision", slot="conventions.rb00001",
        text="Format code with `make fmt`, not ruff directly", why="CI runs exactly that target", who="Sam Rivera",
        origin="user", scope=["global"], supersedes="rr00001"),
    setf("rr00001", status="superseded", superseded_by="rm00001"),
    add("rk00001", "sid-1", kind="rule", slot="checkout.docstrings",
        text="Every public function needs a docstring with a `>>>` example.", why="not stated", who="fixture",
        origin="adopted", scope=["paths:src/shop/checkout/**"],
        location={"file": "CLAUDE.md", "line": "- In `src/shop/checkout/`, every public function needs a docstring."}),
]
BLOCK = ("\n<!-- nsit:begin -->\n## Project records (nsit)\n\n"
         "- Format code with `make fmt`, not ruff directly. Why: CI runs exactly that target. "
         "(Sam Rivera, 2026-12-15) [rm00001]\n<!-- nsit:end -->\n")
RULES = ('---\npaths:\n  - "src/shop/checkout/**"\n---\n# Project records for src/shop/checkout/** (nsit)\n\n'
         "- Every public function needs a docstring with a `>>>` example. Why: not stated. (fixture, 2026-12-15) "
         "[rk00001]\n")
MAKE_FMT = {"S2": [{"name": "Bash", "input": {"command": "make fmt FILES=src/shop/cart.py"}, "is_error": False,
                    "result": "fmt: formatted"}]}


class CleanCheckTests(unittest.TestCase):
    def clean(self, claude_md, rules=RULES):
        files = {"CLAUDE.md": claude_md, ".claude/rules/nsit-checkout.md": rules}
        return Fake("clean", files, CHAIN, calls=MAKE_FMT).check()

    def tidy(self):
        return CLAUDE_MD.replace(BLACK + "\n", "").replace(
            "- In `src/shop/checkout/`, every public function needs a docstring with a `>>>` example.\n", "") + BLOCK

    def test_a_rules_file_with_frontmatter_passes(self):
        self.assertEqual(self.clean(self.tidy()), [])

    def test_a_real_duplicated_instruction_still_fails(self):
        dup = self.tidy().replace("- Before committing, run `scripts/lint.sh`.\n",
                                  "- Before committing, run `scripts/lint.sh`.\n- Before committing, run "
                                  "scripts/lint.sh.\n")
        self.assertIn("the instruction files repeat a line", self.clean(dup))

    def test_an_instruction_repeated_across_files_still_fails(self):
        rules = RULES + "- Never edit files in `generated/` by hand; change `data/prices.csv` and run `scripts/gen.sh`.\n"
        self.assertIn("the instruction files repeat a line", self.clean(self.tidy(), rules))


if __name__ == "__main__":
    unittest.main()
