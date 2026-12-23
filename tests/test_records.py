"""Records: every field is checked, every record answers why/who/when/scope/ends, and replay is robust.

Run: python3 -m unittest discover -s tests
"""

import json
import unittest

import nsit_testlib as T
from nsit import records as R

BASE = {
    "kind": "decision",
    "slot": "build.pkg",
    "text": "Use pnpm, not npm",
    "why": "CI caches pnpm",
    "who": "Sam Rivera",
}
REQUIRED = ("why", "who", "when", "scope", "ends")


def build(**over):
    f = dict(BASE)
    f.update(over)
    f = {k: v for k, v in f.items() if v is not None}
    return R.build(f, when="2026-12-14", session="s-1")


class Build(unittest.TestCase):
    def test_defaults_answer_every_question(self):
        rec = build()
        for k in REQUIRED:
            self.assertTrue(rec.get(k), k)
        self.assertEqual(rec["scope"], ["global"])
        self.assertEqual(rec["ends"], R.NO_END)
        self.assertEqual(rec["when"], "2026-12-14")
        self.assertEqual(rec["status"], "active")
        self.assertEqual(rec["origin"], "user")

    def test_why_is_required_and_not_stated_is_allowed(self):
        for why in ("", "   ", None):
            with self.subTest(why=why), self.assertRaisesRegex(R.RecordError, "not stated"):
                build(why=why)
        self.assertEqual(build(why="not stated")["why"], "not stated")

    def test_who_text_kind_slot_are_required(self):
        for field in ("who", "text", "kind", "slot"):
            with self.subTest(field=field), self.assertRaises(R.RecordError):
                build(**{field: ""})

    def test_kind_origin_and_slot_are_checked(self):
        with self.assertRaises(R.RecordError):
            build(kind="opinion")
        with self.assertRaises(R.RecordError):
            build(origin="rumour")
        for slot in ("nodot", "UI page", "a.", ".b", "a/b.c", "x" * 61 + ".y"):
            with self.subTest(slot=slot), self.assertRaises(R.RecordError):
                build(slot=slot)
        self.assertEqual(build(slot=" UI.Checkout-Page ")["slot"], "ui.checkout-page")
        self.assertEqual(R.area(build(slot="ui.checkout.page")), "ui")

    def test_text_is_one_line_and_bounded(self):
        self.assertEqual(build(text="Use\npnpm,\t not  npm")["text"], "Use pnpm, not npm")
        with self.assertRaisesRegex(R.RecordError, "keep it to 200"):
            build(text="x" * 201)
        with self.assertRaises(R.RecordError):
            build(why="y" * 201)

    def test_quote_is_cut_to_200(self):
        rec = build(quote="q " * 150)
        self.assertLessEqual(len(rec["quote"]), R.QUOTE_MAX)
        self.assertTrue(rec["quote"].endswith("…"))

    def test_via_only_when_someone_else_decided(self):
        self.assertNotIn("via", build(via="Sam Rivera"))
        self.assertEqual(build(who="Priya", via="Sam Rivera")["via"], "Sam Rivera")

    def test_unknown_fields_are_refused(self):
        with self.assertRaisesRegex(R.RecordError, "unknown"):
            build(colour="blue")

    def test_overrides_must_look_like_an_id(self):
        self.assertEqual(build(overrides="R3F9A1C")["overrides"], "r3f9a1c")
        with self.assertRaises(R.RecordError):
            build(overrides="the other one")

    def test_location_for_adopted_lines(self):
        rec = build(origin="adopted", location="CLAUDE.md:- Format code with `black`.")
        self.assertEqual(rec["location"], {"file": "CLAUDE.md", "line": "- Format code with `black`."})

    def test_secrets_in_any_field_are_redacted(self):
        fakes = T.fake_secrets()
        s = lambda n: fakes[n][0]  # noqa: E731
        rec = build(
            text="Deploy with " + s("github"),
            why="the key " + s("anthropic"),
            quote="pasted " + s("aws"),
            who="Sam " + s("generic"),
            scope=["global", "commands:deploy " + s("npm")],
            anchors=["src/a.py#" + s("stripe")],
            guard="tool=Bash,cmd=curl " + s("bearer"),
        )
        blob = json.dumps(rec)
        for name in ("github", "anthropic", "aws", "generic", "npm", "stripe", "bearer"):
            self.assertNotIn(fakes[name][1], blob, name)
        self.assertIsNone(T.CHECK_SCAN.search(blob))


class Scope(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(R.parse_scope(None), ["global"])
        self.assertEqual(R.parse_scope("GLOBAL"), ["global"])
        self.assertEqual(R.parse_scope(["paths:./src/shop/**, tests/**,src/shop/**"]), ["paths:src/shop/**,tests/**"])
        self.assertEqual(R.parse_scope(["tasks:Release, Deploy"]), ["tasks:release,deploy"])
        self.assertEqual(R.parse_scope(["commands:pytest*", "global", "global"]), ["commands:pytest*", "global"])

    def test_refused(self):
        for bad in (
            "everywhere",
            "paths:",
            "paths:/etc/**",
            "paths:../other/**",
            "paths:~/x",
            "files:src/**",
            'paths:src/"x"',
        ):
            with self.subTest(bad=bad), self.assertRaises(R.RecordError):
                R.parse_scope([bad])

    def test_helpers(self):
        rec = build(scope=["global", "paths:src/a/**,src/b/**", "paths:docs/**"])
        self.assertTrue(R.is_global(rec))
        self.assertEqual(R.scopes(rec, "paths"), [["src/a/**", "src/b/**"], ["docs/**"]])
        self.assertFalse(R.is_global(build(scope=["tasks:release"])))


class Ends(unittest.TestCase):
    def test_forms(self):
        for value, want in (
            (None, "replaced"),
            ("", "replaced"),
            ("never", "replaced"),
            ("merged:redesign", "merged:redesign"),
            ("tag:v1.*", "tag:v1.*"),
            ("date:2027-01-31", "date:2027-01-31"),
            ("gone:./src/old.py", "gone:src/old.py"),
            ("exists:docs/v2.md", "exists:docs/v2.md"),
            ("Merged: feature/x", "merged:feature/x"),
        ):
            with self.subTest(value=value):
                self.assertEqual(R.parse_ends(value), want)

    def test_refused(self):
        for bad in (
            "soon",
            "merged:",
            "merged:-x",
            "date:2027-02-30",
            "date:27-1-1",
            "gone:/etc/passwd",
            "exists:../x",
            "when:done",
        ):
            with self.subTest(bad=bad), self.assertRaises(R.RecordError):
                R.parse_ends(bad)


class Guard(unittest.TestCase):
    def test_from_text(self):
        g = R.parse_guard("tool=Edit,path=generated/**,level=block")
        self.assertEqual(g, {"tool": "Edit", "path": "generated/**", "level": "block", "breaks": 0})
        g = R.parse_guard("tool=bash, cmd=npm install, level=bump, breaks=2")
        self.assertEqual(g, {"tool": "Bash", "cmd": "npm install", "level": "bump", "breaks": 2})
        self.assertEqual(R.parse_guard("tool=Edit|Write,path=a/**")["tool"], "Edit|Write")
        self.assertEqual(R.parse_guard("tool=Edit,path=a/**")["level"], "remind")
        self.assertIsNone(R.parse_guard(None))

    def test_refused(self):
        for bad in (
            "tool=Edit",
            "tool=Edit,path=a,cmd=b",
            "tool=Bash,path=a/**",
            "tool=Edit,cmd=rm",
            "tool=Grep,path=a",
            "tool=Edit,path=a,level=nuke",
            "tool=Edit,path=a,breaks=-1",
            "tool=Edit,path=a,colour=red",
            "nonsense",
            "tool=Edit,path=/etc/**",
        ):
            with self.subTest(bad=bad), self.assertRaises(R.RecordError):
                R.parse_guard(bad)


class Anchors(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(R.parse_anchor("./src/shop/pricing/discounts.py"), "src/shop/pricing/discounts.py")
        self.assertEqual(R.parse_anchor("Makefile#fmt:"), "Makefile#fmt:")
        for bad in ("Makefile#", "/abs/path", "../up"):
            with self.subTest(bad=bad), self.assertRaises(R.RecordError):
                R.parse_anchor(bad)


class Material(unittest.TestCase):
    def test_same_instruction_despite_spelling(self):
        a, b = build(), build(text="use pnpm not npm.", who="Priya", quote="hi")
        self.assertEqual(R.material(a), R.material(b))
        self.assertEqual(R.normalize_text("Use  pnpm, NOT npm!"), "use pnpm not npm")

    def test_changes_that_make_a_new_version(self):
        a = build()
        for over in (
            {"text": "Use bun"},
            {"why": "faster"},
            {"scope": ["paths:web/**"]},
            {"ends": "date:2027-01-01"},
            {"guard": "tool=Edit,path=a/**,level=block"},
            {"kind": "rule"},
            {"anchors": ["package.json"]},
        ):
            with self.subTest(over=over):
                self.assertNotEqual(R.material(a), R.material(build(**over)))


def ev(op, rid, at="2026-12-14T10:00:00Z", **body):
    return json.dumps(dict({"v": 1, "op": op, "id": rid, "at": at, "session": "s"}, **body))


class Replay(unittest.TestCase):
    def test_add_then_set(self):
        rep = R.replay(
            [
                ev("add", "r000001", record=build()),
                ev("set", "r000001", fields={"status": "ended", "reason": "merged:redesign"}),
            ]
        )
        r = rep.get("r000001")
        self.assertEqual((r["status"], r["reason"], r["id"]), ("ended", "merged:redesign", "r000001"))

    def test_set_before_add_from_a_union_merge(self):
        rep = R.replay([ev("set", "r000001", fields={"status": "ended"}), ev("add", "r000001", record=build())])
        self.assertEqual(rep.get("r000001")["status"], "ended")

    def test_broken_lines_are_skipped_and_reported(self):
        rep = R.replay(
            [
                ev("add", "r000001", record=build()),
                "{not json",
                "",
                '{"id": "bad"}',
                ev("add", "r000002", record=build(slot="a.b", text="other")),
                '["list"]',
                ev("add", "r000003", record="text"),
            ]
        )
        self.assertEqual(sorted(rep.records), ["r000001", "r000002"])
        self.assertEqual(rep.broken, [2, 4, 6, 7])

    def test_unknown_fields_and_ops_are_kept_or_skipped(self):
        rec = dict(build(), future_field={"x": 1})
        rep = R.replay(
            [ev("add", "r000001", record=rec), ev("purge", "r000001"), ev("set", "r000001", fields={"another": 2})]
        )
        self.assertEqual(rep.get("r000001")["future_field"], {"x": 1})
        self.assertEqual(rep.get("r000001")["another"], 2)
        self.assertEqual(rep.broken, [])

    def test_second_add_of_an_id_is_ignored(self):
        rep = R.replay([ev("add", "r000001", record=build()), ev("add", "r000001", record=build(text="Other"))])
        self.assertEqual(rep.get("r000001")["text"], "Use pnpm, not npm")

    def test_orphan_set_is_noted(self):
        rep = R.replay([ev("set", "r00000f", fields={"status": "ended"})])
        self.assertEqual(rep.orphans, ["r00000f"])
        self.assertEqual(rep.records, {})

    def test_missing_fields_are_completed_not_invented(self):
        rep = R.replay(
            [ev("add", "r000001", at="2026-11-02T09:00:00Z", record={"kind": "rule", "slot": "a.b", "text": "Keep it"})]
        )
        r = rep.get("r000001")
        self.assertEqual(
            (r["why"], r["who"], r["when"], r["scope"], r["ends"], r["status"]),
            ("not stated", "unknown", "2026-11-02", ["global"], "replaced", "active"),
        )

    def test_two_current_records_in_a_slot_after_a_merge(self):
        rep = R.replay(
            [
                ev("add", "r00000b", at="2026-12-14T10:00:05Z", record=build(text="Use bun")),
                ev("add", "r00000a", at="2026-12-14T10:00:01Z", record=build()),
            ]
        )
        self.assertEqual(rep.get("r00000b")["status"], "active")
        self.assertEqual(rep.get("r00000a")["status"], "superseded")
        self.assertEqual(rep.get("r00000a")["superseded_by"], "r00000b")
        self.assertEqual(rep.in_slot("build.pkg")["id"], "r00000b")

    def test_a_lost_supersede_line_is_inferred_from_the_link(self):
        new = dict(build(text="Use bun", slot="build.tool"), supersedes="r00000a")
        rep = R.replay([ev("add", "r00000a", record=build()), ev("add", "r00000c", record=new)])
        self.assertEqual(rep.get("r00000a")["status"], "superseded")

    def test_every_replayed_record_answers_the_five_questions(self):
        lines = [
            ev("add", "r00000%d" % i, record=rec)
            for i, rec in enumerate([build(), {"slot": "x.y"}, {"text": "t", "why": ""}, {"scope": "paths:a/**"}, {}])
        ]
        for r in R.replay(lines).records.values():
            for k in REQUIRED:
                self.assertTrue(r.get(k), (r["id"], k))


class Ids(unittest.TestCase):
    def test_format_and_unique(self):
        taken = set()
        for _ in range(500):
            rid = R.new_id(taken)
            self.assertRegex(rid, r"^r[0-9a-f]{6}$")
            self.assertNotIn(rid, taken)
            taken.add(rid)


class CheckSet(unittest.TestCase):
    def test_fields(self):
        self.assertEqual(
            R.check_set({"status": "ended", "reason": "merged:x"}), {"status": "ended", "reason": "merged:x"}
        )
        self.assertEqual(R.check_set({"guard": "tool=Edit,path=a/**,level=bump,breaks=1"})["guard"]["breaks"], 1)
        for bad in ({"status": "gone"}, {"text": "new text"}, {"superseded_by": "nope"}, {"reason": ""}):
            with self.subTest(bad=bad), self.assertRaises(R.RecordError):
                R.check_set(bad)


if __name__ == "__main__":
    unittest.main()
