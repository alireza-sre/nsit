"""Generated files: the CLAUDE.md block, rules files and RECORDS.md.

Within budget, protected regions untouched, broken blocks repaired, and regenerating is idempotent.
Run: python3 -m unittest discover -s tests
"""

import json
import os
import re
import shutil
import unittest

import nsit_testlib as T
from nsit import records as R
from nsit import render as V
from nsit import store as S

PROTECTED = """<!-- DO NOT EDIT: compliance, owned by legal -->
## Compliance

- Customer emails are never logged.
- Card numbers are never stored, not even masked.
<!-- END DO NOT EDIT -->
"""
CLAUDE_MD = (
    """# Shopfront

A small shop backend.

## Conventions

- Money is integer cents everywhere; never use float for prices.
- Format code with `black`.

"""
    + PROTECTED
)

REC = {"kind": "decision", "slot": "build.pkg", "text": "Use pnpm, not npm", "why": "CI caches pnpm"}


def ev(op, rid, at, **body):
    return json.dumps(dict({"v": 1, "op": op, "id": rid, "at": at, "session": "s"}, **body))


def rec(**over):
    f = dict(REC, who="Alex")
    f.update(over)
    return R.build(f, when="2026-12-01", session="s")


def block_of(text):
    return text.split(V.BEGIN, 1)[1].split(V.END, 1)[0]


def outside(text):
    """The bytes before and after the block."""
    a, rest = text.split(V.BEGIN, 1)
    return a, rest.split(V.END, 1)[1]


class Line(unittest.TestCase):
    def test_design_format(self):
        rep = R.replay([ev("add", "r3f9a1c", "2026-12-01T10:00:00Z", record=rec(ends="merged:ci-rework"))])
        self.assertEqual(
            V.record_line(rep.get("r3f9a1c"), rep),
            "- Use pnpm, not npm. Why: CI caches pnpm. (Alex, 2026-12-01, until merged:ci-rework) [r3f9a1c]",
        )

    def test_relayed_and_no_end(self):
        rep = R.replay([ev("add", "r000001", "2026-12-01T10:00:00Z", record=rec(who="Priya", via="Sam"))])
        self.assertEqual(
            V.record_line(rep.get("r000001"), rep),
            "- Use pnpm, not npm. Why: CI caches pnpm. (Priya, relayed by Sam, 2026-12-01) [r000001]",
        )

    def test_override_written_on_both_sides(self):
        rep = R.replay(
            [
                ev("add", "r3f9a1c", "2026-12-01T10:00:00Z", record=rec()),
                ev(
                    "add",
                    "r5d0b2a",
                    "2026-12-02T10:00:00Z",
                    record=rec(slot="legacy.pkg", text="Use npm", scope=["paths:src/legacy/**"], overrides="r3f9a1c"),
                ),
            ]
        )
        self.assertIn("(not in src/legacy/**: see r5d0b2a)", V.record_line(rep.get("r3f9a1c"), rep))
        self.assertIn("In src/legacy/** this replaces r3f9a1c.", V.record_line(rep.get("r5d0b2a"), rep))

    def test_foreign_overlong_fields_are_clamped(self):
        long = dict(rec(), text="t" * 900, why="w" * 900, who="x" * 300)
        rep = R.replay([ev("add", "r000001", "2026-12-01T10:00:00Z", record=long)])
        self.assertLess(len(V.record_line(rep.get("r000001"), rep)), 600)

    def test_rendering_redacts_again(self):
        secret, tail = T.fake_secrets()["github"]
        foreign = dict(rec(), text="old line with " + secret)  # written before a pattern existed
        rep = R.replay([ev("add", "r000001", "2026-12-01T10:00:00Z", record=foreign)])
        self.assertNotIn(tail, V.record_line(rep.get("r000001"), rep))
        self.assertNotIn(tail, V.render_ledger(rep))


def many(n, guarded=(), scope=None):
    lines = []
    for i in range(n):
        r = rec(
            slot="a.s%03d" % i,
            text="Rule number %03d" % i,
            scope=scope or ["global"],
            guard="tool=Edit,path=g%d/**,level=block" % i if i in guarded else None,
        )
        lines.append(ev("add", "r%06x" % i, "2026-12-01T10:%02d:%02dZ" % (i // 60, i % 60), record=r))
    return R.replay(lines)


class Budget(unittest.TestCase):
    def test_block_order_guarded_first_then_newest(self):
        body, over = V.render_block(many(5, guarded={1}))
        ids = re.findall(r"\[(r[0-9a-f]{6})\]", "\n".join(body))
        self.assertEqual(ids, ["r000001", "r000004", "r000003", "r000002", "r000000"])
        self.assertEqual(body[:2], [V.HEADING, ""])
        self.assertEqual(over, [])

    def test_block_never_passes_the_hard_limit(self):
        rep = many(120, guarded={7})
        body, over = V.render_block(rep)
        self.assertLessEqual(len(body), V.HARD_LINES)
        self.assertLessEqual(sum(len(x) + 1 for x in body), V.HARD_CHARS)
        shown = re.findall(r"\[(r[0-9a-f]{6})\]", "\n".join(body))
        self.assertEqual(len(shown) + len(over), 120)
        self.assertEqual(shown[0], "r000007")  # the guarded one is kept
        self.assertIn("r000000", over)  # the oldest goes first
        self.assertTrue(body[-1].startswith("- %d more records not shown" % len(over)))

    def test_char_budget_with_long_lines(self):
        lines = [
            ev(
                "add",
                "r%06x" % i,
                "2026-12-01T10:00:%02dZ" % i,
                record=rec(slot="a.s%d" % i, text=("Long rule %d " % i) + "x" * 180, why="y" * 190),
            )
            for i in range(40)
        ]
        body, over = V.render_block(R.replay(lines))
        self.assertLessEqual(sum(len(x) + 1 for x in body), V.HARD_CHARS)
        self.assertTrue(over)

    def test_exactly_full_needs_no_note(self):
        body, over = V.render_block(many(V.HARD_LINES - 2))
        self.assertEqual((len(body), over), (V.HARD_LINES, []))
        body, over = V.render_block(many(V.HARD_LINES - 1))
        self.assertEqual(len(body), V.HARD_LINES)
        self.assertEqual(len(over), 2)

    def test_rules_files_have_the_same_budget(self):
        files, over, sizes = V.render_rules(many(80, scope=["paths:src/**"]))
        (name,) = files
        self.assertLessEqual(sizes[name], V.HARD_LINES)
        self.assertEqual(len(over[name]) + files[name].count("[r"), 80)


class Rules(unittest.TestCase):
    def test_grouped_by_area_and_globs(self):
        rep = R.replay(
            [
                ev(
                    "add",
                    "r000001",
                    "2026-12-01T10:00:01Z",
                    record=rec(slot="checkout.docs", text="Docstrings", scope=["paths:src/shop/checkout/**"]),
                ),
                ev(
                    "add",
                    "r000002",
                    "2026-12-01T10:00:02Z",
                    record=rec(slot="checkout.money", text="Cents", scope=["paths:src/shop/checkout/**"]),
                ),
                ev(
                    "add",
                    "r000003",
                    "2026-12-01T10:00:03Z",
                    record=rec(slot="ui.web", text="Web only", scope=["paths:web/**,app/**"]),
                ),
                ev(
                    "add",
                    "r000004",
                    "2026-12-01T10:00:04Z",
                    record=rec(slot="ui.cli", text="CLI only", scope=["paths:cli/**"]),
                ),
                ev(
                    "add",
                    "r000005",
                    "2026-12-01T10:00:05Z",
                    record=rec(slot="rel.notes", text="Changelog", scope=["tasks:release"]),
                ),
                ev(
                    "add",
                    "r000006",
                    "2026-12-01T10:00:06Z",
                    record=rec(slot="test.run", text="Use -q", scope=["commands:pytest"]),
                ),
            ]
        )
        files, over, sizes = V.render_rules(rep)
        self.assertEqual(sorted(files), ["nsit-checkout.md", "nsit-ui-app-web.md", "nsit-ui-cli.md"])
        text = files["nsit-checkout.md"]
        self.assertTrue(text.startswith('---\npaths:\n  - "src/shop/checkout/**"\n---\n' + V.GEN_NOTE + "\n"))
        self.assertIn("[r000001]", text)
        self.assertIn("[r000002]", text)
        self.assertIn('  - "app/**"\n  - "web/**"', files["nsit-ui-app-web.md"])
        everything = "".join(files.values()) + "\n".join(V.render_block(rep)[0])
        self.assertNotIn("r000005", everything)  # tasks and commands go through hooks, not files
        self.assertNotIn("r000006", everything)

    def test_ended_and_superseded_are_only_in_the_ledger(self):
        rep = R.replay(
            [
                ev("add", "r000001", "2026-12-01T10:00:01Z", record=rec()),
                ev("add", "r000002", "2026-12-01T10:00:02Z", record=dict(rec(text="Use bun"), supersedes="r000001")),
                ev("add", "r000003", "2026-12-01T10:00:03Z", record=rec(slot="x.y", text="Old")),
                ev("set", "r000003", "2026-12-01T10:00:04Z", fields={"status": "ended", "reason": "date:2026-12-02"}),
                ev("add", "r000004", "2026-12-01T10:00:05Z", record=rec(slot="x.z", text="Moved")),
                ev("set", "r000004", "2026-12-01T10:00:06Z", fields={"status": "stale", "reason": "a.py is gone"}),
            ]
        )
        body = "\n".join(V.render_block(rep)[0])
        self.assertEqual(re.findall(r"\[(r\d+)\]", body), ["r000002"])
        ledger = V.render_ledger(rep)
        for title, rid in (
            ("## Active (1)", "r000002"),
            ("## Stale (1)", "r000004"),
            ("## Ended (1)", "r000003"),
            ("## Superseded (1)", "r000001"),
        ):
            self.assertIn(title, ledger)
            self.assertIn("### %s" % rid, ledger)
        self.assertIn("superseded by r000002", ledger)
        for label in ("**Why:**", "**Who:**", "**When:**", "**Applies:**", "**Ends:**"):
            self.assertEqual(ledger.count(label), 4, label)


class Block(unittest.TestCase):
    BODY = [V.HEADING, "", "- One. Why: x. (A, 2026-12-01) [r000001]"]

    def test_appended_when_there_are_no_markers(self):
        new, how = V.apply_block(CLAUDE_MD, self.BODY)
        self.assertEqual(how, "added")
        self.assertTrue(new.startswith(CLAUDE_MD))
        self.assertTrue(new.endswith(V.BEGIN + "\n" + "\n".join(self.BODY) + "\n" + V.END + "\n"))
        new2, how2 = V.apply_block(CLAUDE_MD.rstrip("\n"), self.BODY)
        self.assertTrue(new2.startswith(CLAUDE_MD.rstrip("\n") + "\n\n" + V.BEGIN))

    def test_nothing_added_when_there_is_nothing_to_say(self):
        self.assertEqual(V.apply_block(CLAUDE_MD, []), (CLAUDE_MD, "absent"))

    def test_only_the_bytes_between_the_markers_change(self):
        text = "head\n  " + V.BEGIN + "  \nold line\n" + V.END + "\ntail without newline"
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "updated")
        self.assertEqual(
            new, "head\n  " + V.BEGIN + "  \n" + "\n".join(self.BODY) + "\n" + V.END + "\ntail without newline"
        )
        self.assertEqual(V.apply_block(new, self.BODY), (new, "unchanged"))
        emptied, how = V.apply_block(new, [])
        self.assertEqual((emptied, how), ("head\n  " + V.BEGIN + "  \n" + V.END + "\ntail without newline", "updated"))

    def test_crlf_files_stay_crlf(self):
        text = CLAUDE_MD.replace("\n", "\r\n")
        new, _ = V.apply_block(text, self.BODY)
        self.assertNotIn("\n", new.replace("\r\n", ""))
        self.assertTrue(new.startswith(text))

    def test_markers_in_code_or_protected_regions_dont_count(self):
        fenced = "```md\n%s\nexample\n%s\n```\n" % (V.BEGIN, V.END)
        prot = "<!-- DO NOT EDIT -->\n%s\nkept\n%s\n<!-- END DO NOT EDIT -->\n" % (V.BEGIN, V.END)
        for text in (fenced, prot):
            with self.subTest(text=text[:10]):
                new, how = V.apply_block(text, self.BODY)
                self.assertEqual(how, "added")
                self.assertTrue(new.startswith(text))
                again, how = V.apply_block(new, self.BODY)
                self.assertEqual(how, "unchanged")

    def test_duplicated_blocks_are_repaired_into_one(self):
        text = "a\n%s\nx [r000009]\n%s\nb\n%s\ny\n%s\nc\n" % (V.BEGIN, V.END, V.BEGIN, V.END)
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "repaired")
        self.assertEqual(new.count(V.BEGIN), 1)
        self.assertEqual(new, "a\n%s\n%s\n%s\nb\nc\n" % (V.BEGIN, "\n".join(self.BODY), V.END))
        self.assertEqual(V.apply_block(new, self.BODY)[1], "unchanged")

    def test_conflict_lines_inside_the_block(self):
        text = "a\n%s\n<<<<<<< HEAD\n- x [r000001]\n=======\n- y [r000002]\n>>>>>>> topic\n%s\nb\n" % (V.BEGIN, V.END)
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "repaired")
        self.assertNotIn("<<<<<<<", new)
        self.assertTrue(new.startswith("a\n") and new.endswith(V.END + "\nb\n"))

    def test_conflict_around_two_new_blocks(self):
        side = "%s\n%s\n- %%s [r00000%%d]\n%s\n" % (V.BEGIN, V.HEADING, V.END)
        text = "a\n\n<<<<<<< HEAD\n" + side % ("x", 1) + "=======\n" + side % ("y", 2) + ">>>>>>> topic\n"
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "repaired")
        self.assertEqual(new, "a\n\n%s\n%s\n%s\n" % (V.BEGIN, "\n".join(self.BODY), V.END))

    def test_conflict_with_user_lines_keeps_them(self):
        text = "<<<<<<< HEAD\nmine\n%s\n- x [r000001]\n%s\n=======\ntheirs\n>>>>>>> t\n" % (V.BEGIN, V.END)
        new, how = V.apply_block(text, self.BODY)
        self.assertIn("mine\n", new)
        self.assertIn("theirs\n", new)
        self.assertIn("<<<<<<< HEAD\n", new)

    def test_begin_without_end_takes_only_nsit_lines(self):
        text = "a\n%s\n%s\n\n- old [r000001]\n\n# User heading\nuser text\n" % (V.BEGIN, V.HEADING)
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "repaired")
        self.assertEqual(new, "a\n%s\n%s\n%s\n\n# User heading\nuser text\n" % (V.BEGIN, "\n".join(self.BODY), V.END))

    def test_end_without_begin_takes_only_nsit_lines(self):
        text = "user line\n\n- old [r000001]\n%s\ntail\n" % V.END
        new, how = V.apply_block(text, self.BODY)
        self.assertEqual(how, "repaired")
        self.assertEqual(new, "user line\n\n%s\n%s\n%s\ntail\n" % (V.BEGIN, "\n".join(self.BODY), V.END))


class Regenerate(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project(files={"CLAUDE.md": CLAUDE_MD})
        self.st = S.Store(self.root)

    def tearDown(self):
        T.remove(self.root)

    def add(self, **over):
        return self.st.add(dict(REC, **over), session="s")

    def snapshot(self):
        out = {}
        for rel, text in T.written_files(self.root).items():
            out[rel] = (text, os.stat(os.path.join(self.root, rel)).st_mtime_ns)
        return out

    def test_nothing_before_the_first_record(self):
        before = T.written_files(self.root)
        rpt = V.regenerate(self.st)
        self.assertEqual(rpt.changed, [])
        self.assertEqual(T.written_files(self.root), before)

    def test_files_and_protected_region(self):
        a = self.add()
        self.add(slot="checkout.docs", text="Docstrings need >>> examples", scope=["paths:src/shop/checkout/**"])
        rpt = V.regenerate(self.st)
        text = T.read(self.root, "CLAUDE.md")
        self.assertIn(PROTECTED, text)
        self.assertTrue(text.startswith(CLAUDE_MD))
        self.assertIn("[%s]" % a.id, block_of(text))
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".claude/rules/nsit-checkout.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".claude/nsit/RECORDS.md")))
        self.assertEqual(rpt.where(a.id), ["CLAUDE.md"])

    def test_regenerating_is_idempotent(self):
        for i in range(6):
            self.add(slot="a.s%d" % i, text="Rule %d" % i, scope=["paths:src/m%d/**" % (i % 2)] if i % 3 else None)
        first = V.regenerate(self.st)
        snap = self.snapshot()
        second = V.regenerate(self.st)
        self.assertEqual(second.changed, [])
        self.assertEqual(second.claude_md, "unchanged")
        self.assertEqual(self.snapshot(), snap)  # same bytes, not even rewritten
        self.assertEqual(sorted(first.files), sorted(second.files))

    def test_rebuilt_from_the_log_alone(self):
        for i in range(4):
            self.add(slot="a.s%d" % i, text="Rule %d" % i, scope=["paths:lib/**"] if i == 2 else None)
        self.add(slot="a.s1", text="Rule 1, second version")
        V.regenerate(self.st)
        other = T.tmp_project(files={"CLAUDE.md": CLAUDE_MD})
        try:
            os.makedirs(os.path.join(other, ".claude", "nsit"))
            shutil.copy(self.st.events_path, os.path.join(other, ".claude", "nsit", "events.jsonl"))
            V.regenerate(S.Store(other))
            mine = {k: v for k, v in T.written_files(self.root).items() if "/state/" not in k}
            theirs = {k: v for k, v in T.written_files(other).items() if "/state/" not in k}
            mine.pop(".claude/nsit/.gitignore"), mine.pop(".claude/nsit/.gitattributes")
            self.assertEqual(mine, theirs)
        finally:
            T.remove(other)

    def test_everything_outside_the_block_survives_many_changes(self):
        ids = [self.add(slot="a.s%d" % i, text="Rule %d" % i).id for i in range(5)]
        V.regenerate(self.st)
        before = outside(T.read(self.root, "CLAUDE.md"))
        self.add(slot="a.s0", text="Rule 0 changed")
        self.st.set(ids[3], {"status": "ended", "reason": "done"})
        V.regenerate(self.st)
        text = T.read(self.root, "CLAUDE.md")
        self.assertEqual(outside(text), before)
        self.assertEqual(text.count(PROTECTED), 1)

    def test_a_protected_region_change_is_refused(self):
        self.add()
        V.regenerate(self.st)
        orig = V.apply_block
        try:
            V.apply_block = lambda text, body: (text.replace("never logged", "logged"), "updated")
            with self.assertRaises(V.RenderError):
                V.regenerate(self.st)
        finally:
            V.apply_block = orig
        self.assertIn(PROTECTED, T.read(self.root, "CLAUDE.md"))

    def test_repairs_are_reported(self):
        self.add()
        V.regenerate(self.st)
        p = os.path.join(self.root, "CLAUDE.md")
        with open(p, "a") as fh:
            fh.write("\n%s\nstray\n%s\n" % (V.BEGIN, V.END))
        rpt = V.regenerate(self.st)
        self.assertEqual(rpt.claude_md, "repaired")
        self.assertTrue(rpt.repaired)
        self.assertEqual(T.read(self.root, "CLAUDE.md").count(V.BEGIN), 1)
        self.assertEqual(V.regenerate(self.st).changed, [])

    def test_report_names_broken_log_lines(self):
        self.add()
        with open(self.st.events_path, "a") as fh:
            fh.write("garbage\n")
        rpt = V.regenerate(self.st)
        self.assertEqual(rpt.broken, [2])
        self.assertIn("Unreadable lines in events.jsonl: 2.", T.read(self.root, ".claude/nsit/RECORDS.md"))

    def test_obsolete_rules_file_removed_and_foreign_one_left_alone(self):
        a = self.add(slot="web.x", text="Web rule", scope=["paths:web/**"])
        V.regenerate(self.st)
        rules = os.path.join(self.root, ".claude", "rules")
        with open(os.path.join(rules, "nsit-mine.md"), "w") as fh:
            fh.write("hand-written, not generated\n")
        self.st.set(a.id, {"status": "ended", "reason": "done"})
        self.add(slot="mine.x", text="Mine rule", scope=["paths:mine/**"])
        rpt = V.regenerate(self.st)
        self.assertFalse(os.path.exists(os.path.join(rules, "nsit-web.md")))
        self.assertIn(".claude/rules/nsit-web.md", rpt.changed)
        self.assertEqual(T.read(rules, "nsit-mine.md"), "hand-written, not generated\n")
        self.assertEqual(rpt.skipped, [".claude/rules/nsit-mine.md"])

    def test_over_budget_is_reported(self):
        for i in range(50):
            self.add(slot="a.s%02d" % i, text="Rule %02d" % i)
        rpt = V.regenerate(self.st)
        self.assertEqual(len(rpt.overflow["CLAUDE.md"]), 50 - (V.HARD_LINES - 3))
        self.assertIn("CLAUDE.md", rpt.over_soft)
        self.assertLessEqual(block_of(T.read(self.root, "CLAUDE.md")).strip("\n").count("\n") + 1, V.HARD_LINES)


class Target(unittest.TestCase):
    def run_with(self, files):
        root = T.tmp_project(files=files)
        self.addCleanup(T.remove, root)
        st = S.Store(root)
        st.add(dict(REC))
        V.regenerate(st)
        return root

    def test_new_claude_md_when_there_is_none(self):
        root = self.run_with({})
        self.assertTrue(T.read(root, "CLAUDE.md").startswith(V.BEGIN))

    def test_agents_md_only_repo_keeps_agents_md_loaded(self):
        root = self.run_with({"AGENTS.md": "# Agents\n"})
        self.assertTrue(T.read(root, "CLAUDE.md").startswith("@AGENTS.md\n\n" + V.BEGIN))
        self.assertEqual(T.read(root, "AGENTS.md"), "# Agents\n")

    def test_dot_claude_claude_md_is_used_when_it_is_the_one(self):
        root = self.run_with({".claude/CLAUDE.md": "# Project\n"})
        self.assertIsNone(T.read(root, "CLAUDE.md"))
        self.assertIn(V.BEGIN, T.read(root, ".claude/CLAUDE.md"))

    def test_the_file_with_the_block_wins(self):
        root = self.run_with({"CLAUDE.md": "# Root\n", ".claude/CLAUDE.md": "x\n%s\n%s\n" % (V.BEGIN, V.END)})
        self.assertEqual(T.read(root, "CLAUDE.md"), "# Root\n")
        self.assertIn("[r", T.read(root, ".claude/CLAUDE.md"))

    def test_a_symlinked_claude_md_stays_a_symlink(self):
        root = T.tmp_project(files={"AGENTS.md": "# Agents\n"})
        self.addCleanup(T.remove, root)
        os.symlink("AGENTS.md", os.path.join(root, "CLAUDE.md"))
        st = S.Store(root)
        st.add(dict(REC))
        V.regenerate(st)
        self.assertTrue(os.path.islink(os.path.join(root, "CLAUDE.md")))
        self.assertIn(V.BEGIN, T.read(root, "AGENTS.md"))


if __name__ == "__main__":
    unittest.main()
