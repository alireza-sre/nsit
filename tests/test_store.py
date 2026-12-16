"""The store: lazy creation, one current record per slot, duplicates refused, secrets never written.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import unittest
from unittest import mock

import nsit_testlib as T
from nsit import records as R
from nsit import store as S
from nsit.redact import PLACEHOLDER

REC = {"kind": "decision", "slot": "build.pkg", "text": "Use pnpm, not npm", "why": "CI caches pnpm"}


def raw_events(st):
    return [json.loads(x) for x in st.read_lines() if x.strip()]


class Base(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project()
        self.st = S.Store(self.root)

    def tearDown(self):
        T.remove(self.root)

    def add(self, **over):
        f = dict(REC)
        f.update(over)
        return self.st.add({k: v for k, v in f.items() if v is not None}, session="sess-1")


class Lazy(Base):
    def test_nothing_is_written_before_the_first_record(self):
        before = T.written_files(self.root)
        self.assertFalse(self.st.exists())
        self.assertEqual(self.st.replay().records, {})
        with self.assertRaises(R.RecordError):
            self.st.set("r000001", {"status": "ended"})
        with self.assertRaises(R.RecordError):
            self.add(why="")
        self.assertEqual(T.written_files(self.root), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))

    def test_first_record_creates_the_store(self):
        self.add()
        d = os.path.join(self.root, ".claude", "nsit")
        self.assertEqual(T.read(d, ".gitignore"), "state/\n")
        self.assertEqual(T.read(d, ".gitattributes"), "events.jsonl merge=union\nRECORDS.md merge=union\n")
        self.assertTrue(os.path.isdir(os.path.join(d, "state")))
        self.assertTrue(self.st.exists())


class Kept(Base):
    def test_event_shape(self):
        res = self.add()
        (e,) = raw_events(self.st)
        self.assertEqual(list(e), ["v", "op", "id", "at", "session", "record"])
        self.assertEqual((e["v"], e["op"], e["id"], e["session"]), (1, "add", res.id, "sess-1"))
        self.assertRegex(e["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertNotIn("id", e["record"])

    def test_every_kept_record_has_why_who_when_scope_ends(self):
        self.add()
        self.add(slot="a.b", text="Ask before deploying", why="not stated", origin="agent")
        self.add(
            slot="a.c", text="Docstrings need examples", scope=["paths:src/**"], ends="merged:redesign", who="Priya"
        )
        self.add(slot="a.d", text="pytest -q is slow here", kind="lesson", origin="observed", scope=["commands:pytest"])
        events = raw_events(self.st)
        self.assertEqual(len(events), 4)
        for e in events:
            rec = e["record"]
            for k in ("why", "who", "when", "scope", "ends"):
                self.assertTrue(rec.get(k), (rec["slot"], k))
        by_slot = {e["record"]["slot"]: e["record"] for e in events}
        self.assertEqual(by_slot["build.pkg"]["who"], T.GIT_USER)
        self.assertEqual(by_slot["a.b"]["who"], "claude")
        self.assertEqual(by_slot["a.d"]["who"], "claude")
        self.assertEqual((by_slot["a.c"]["who"], by_slot["a.c"]["via"]), ("Priya", T.GIT_USER))
        self.assertNotIn("via", by_slot["build.pkg"])
        self.assertEqual(by_slot["a.c"]["ends"], "merged:redesign")
        self.assertEqual(by_slot["build.pkg"]["ends"], "replaced")

    def test_who_without_git(self):
        with mock.patch.object(S, "git_user", return_value=""):
            res = self.add()
        self.assertEqual(res.record["who"], "unknown")

    def test_when_is_the_local_date(self):
        st = S.Store(self.root, today=lambda: "2027-03-04")
        res = st.add(dict(REC))
        self.assertEqual(res.record["when"], "2027-03-04")


class Versions(Base):
    def test_new_version_replaces_the_old(self):
        a = self.add()
        b = self.add(text="Use bun", why="faster installs")
        self.assertEqual((b.verb, b.replaced), ("saved", a.id))
        rep = self.st.replay()
        self.assertEqual(rep.get(a.id)["status"], "superseded")
        self.assertEqual(rep.get(a.id)["superseded_by"], b.id)
        self.assertEqual(rep.get(b.id)["supersedes"], a.id)
        self.assertEqual([r["id"] for r in rep.live() if r["slot"] == "build.pkg"], [b.id])

    def test_the_replace_is_one_write_of_two_lines(self):
        self.add()
        with mock.patch.object(S.os, "write", wraps=os.write) as w:
            self.add(text="Use bun")
        writes = [c for c in w.call_args_list if c.args[1].count(b"\n") == 2]
        self.assertEqual(len(writes), 1)

    def test_a_chain_black_ruff_make_fmt(self):
        black = self.add(
            slot="fmt.tool",
            text="Format code with black",
            origin="adopted",
            location="CLAUDE.md:- Format code with `black`.",
        )
        ruff = self.add(slot="fmt.tool", text="Format code with ruff format", why="faster")
        fmt = self.add(slot="fmt.tool", text="Run make fmt", why="it pins the formatter CI uses")
        rep = self.st.replay()
        self.assertEqual(rep.get(fmt.id)["supersedes"], ruff.id)
        self.assertEqual(rep.get(ruff.id)["supersedes"], black.id)
        self.assertEqual(
            [rep.get(x)["status"] for x in (black.id, ruff.id, fmt.id)], ["superseded", "superseded", "active"]
        )

    def test_a_new_why_alone_is_a_new_version(self):
        a = self.add()
        b = self.add(why="CI caches pnpm and the lockfile is pnpm's")
        self.assertEqual((b.verb, b.replaced), ("saved", a.id))

    def test_ending_frees_the_text_for_a_new_record(self):
        a = self.add()
        self.st.set(a.id, {"status": "ended", "reason": "forgotten"})
        b = self.add(slot="tools.pkg")
        self.assertEqual(b.verb, "saved")

    def test_stale_record_in_the_slot_is_replaced(self):
        a = self.add(anchors=["package.json"])
        self.st.set(a.id, {"status": "stale", "reason": "package.json is gone"})
        b = self.add(anchors=["web/package.json"])
        self.assertEqual(b.replaced, a.id)


class Duplicates(Base):
    def test_same_instruction_same_slot_is_refused(self):
        a = self.add()
        before = T.read(self.root, ".claude/nsit/events.jsonl")
        for over in ({}, {"text": "use pnpm not npm."}, {"who": "Priya", "quote": "pnpm please"}):
            with self.subTest(over=over):
                res = self.add(**over)
                self.assertEqual((res.verb, res.duplicate_of), ("duplicate", a.id))
        self.assertEqual(T.read(self.root, ".claude/nsit/events.jsonl"), before)

    def test_same_text_in_another_slot_is_refused(self):
        a = self.add()
        res = self.add(slot="tools.installer", text="USE PNPM, not npm!", why="other reason")
        self.assertEqual((res.verb, res.duplicate_of), ("duplicate", a.id))
        self.assertEqual(len(raw_events(self.st)), 1)

    def test_new_version_that_repeats_another_slot_is_refused(self):
        self.add(slot="fmt.tool", text="Use black")
        b = self.add(slot="lint.tool", text="Use ruff")
        res = self.add(slot="lint.tool", text="use black")
        self.assertEqual(res.verb, "duplicate")
        self.assertEqual(self.st.replay().in_slot("lint.tool")["id"], b.id)


class Guards(Base):
    def test_replacing_a_guarded_record_needs_consent(self):
        g = self.add(
            slot="gen.hand-edit",
            text="Never edit generated/ by hand",
            why="gen.sh overwrites it",
            guard="tool=Edit,path=generated/**,level=block",
        )
        self.assertEqual(g.record["guard"], {"tool": "Edit", "path": "generated/**", "level": "block", "breaks": 0})
        with self.assertRaises(S.NeedsConsent):
            self.add(slot="gen.hand-edit", text="Edit generated/ freely", why="x")
        res = self.st.add(dict(REC, slot="gen.hand-edit", text="Edit generated/ freely"), consent={g.id})
        self.assertEqual(res.replaced, g.id)

    def test_set_guard_breaks(self):
        g = self.add(guard="tool=Edit,path=generated/**,level=remind")
        self.st.set(g.id, {"guard": dict(g.record["guard"], breaks=1, level="bump")})
        self.assertEqual(self.st.replay().get(g.id)["guard"]["breaks"], 1)


class Overrides(Base):
    def test_must_name_a_current_record(self):
        a = self.add()
        b = self.add(slot="legacy.pkg", text="Use npm in legacy/", scope=["paths:legacy/**"], overrides=a.id)
        self.assertEqual(b.record["overrides"], a.id)
        with self.assertRaisesRegex(R.RecordError, "no current record"):
            self.add(slot="x.y", text="t", overrides="r000000")


class Set(Base):
    def test_set_changes_status(self):
        a = self.add()
        self.st.set(a.id, {"status": "ended", "reason": "merged:redesign"}, session="s2")
        r = self.st.replay().get(a.id)
        self.assertEqual((r["status"], r["reason"]), ("ended", "merged:redesign"))

    def test_set_refuses_unknown_records_and_fields(self):
        self.add()
        with self.assertRaises(R.RecordError):
            self.st.set("r000000", {"status": "ended"})
        rid = self.st.replay().active()[0]["id"]
        with self.assertRaises(R.RecordError):
            self.st.set(rid, {"text": "rewritten"})


class Append(Base):
    def test_a_line_left_unfinished_is_not_glued_onto(self):
        self.add()
        with open(self.st.events_path, "a") as fh:
            fh.write('{"v":1,"op":"add","id":"r00000f"')  # cut off, no newline
        self.add(slot="a.b", text="Next")
        rep = self.st.replay()
        self.assertEqual(len(rep.broken), 1)
        self.assertEqual(len(rep.active()), 2)

    def test_unicode_line_separators_stay_inside_one_line(self):
        self.add(text="Keep\u2028this together", quote="a\u2029b")
        self.assertEqual(len([x for x in self.st.read_lines() if x.strip()]), 1)
        self.assertEqual(self.st.replay().active()[0]["text"], "Keep this together")


class Secrets(Base):
    def test_no_secret_reaches_any_file_through_any_field(self):
        fakes = T.fake_secrets()
        with open(os.path.join(self.root, ".env"), "w") as fh:
            fh.write("SHOP_DB=unused\n")
        st = S.Store(self.root)
        s = {k: v[0] for k, v in fakes.items()}
        for i, (_name, secret) in enumerate(s.items()):
            st.add(
                {
                    "kind": "fact",
                    "slot": "s.n%d" % i,
                    "text": "Text %d %s" % (i, secret),
                    "why": "because " + secret,
                    "who": "Sam " + secret,
                    "via": secret,
                    "quote": "said " + secret,
                    "scope": ["paths:src/%d/**" % i, "commands:run " + secret, "tasks:" + secret],
                    "ends": "date:2030-01-01",
                    "anchors": ["src/x.py#" + secret],
                    "location": "CLAUDE.md:" + secret,
                    "origin": "adopted",
                },
                session="sess " + secret,
            )
        rid = st.replay().active()[0]["id"]
        st.set(rid, {"reason": "ended because " + s["github"], "status": "ended"}, session=s["aws"])
        st.set(st.replay().active()[0]["id"], {"guard": "tool=Bash,cmd=curl " + s["bearer"]})
        st.add({"kind": "fact", "slot": "env.db", "text": "connect with SHOP_DB=pa55w0rdX", "why": "x"})
        from nsit.render import regenerate

        regenerate(st)
        needles = {k: v[1] for k, v in fakes.items()}
        needles["env-value"] = "pa55w0rdX"
        self.assertEqual(T.secret_hits(self.root, needles), [])
        self.assertIn(PLACEHOLDER, T.read(self.root, ".claude/nsit/events.jsonl"))

    def test_a_line_that_still_looks_secret_is_not_written(self):
        self.add()
        before = T.read(self.root, ".claude/nsit/events.jsonl")
        same = lambda x, names=(): x  # noqa: E731  (redaction switched off upstream of the last check)
        with mock.patch.object(S, "redact_obj", side_effect=same), mock.patch.object(R, "redact", side_effect=same):
            with self.assertRaises(S.SecretRefused):
                self.add(slot="a.b", text="key " + T.fake_secrets()["anthropic"][0])
        self.assertEqual(T.read(self.root, ".claude/nsit/events.jsonl"), before)

    def test_error_log_keeps_class_and_line_never_the_message(self):
        self.add()
        secret, tail = T.fake_secrets()["github"]
        try:
            raise ValueError("bad value " + secret)
        except ValueError as exc:
            self.st.log_error(exc)
        log = T.read(self.root, ".claude/nsit/state/errors.log")
        self.assertIn("ValueError at test_store.py:", log)
        self.assertNotIn(tail, log)
        self.assertNotIn("bad value", log)

    def test_error_log_waits_for_the_store(self):
        try:
            raise KeyError("x")
        except KeyError as exc:
            self.st.log_error(exc)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))


class Root(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project()

    def tearDown(self):
        T.remove(self.root)

    def test_nearest_store_then_git_top_then_start(self):
        sub = os.path.join(self.root, "pkg", "web")
        os.makedirs(sub)
        self.assertEqual(S.find_root(sub), self.root)  # git top level
        os.makedirs(os.path.join(self.root, "pkg", ".claude", "nsit"))
        self.assertEqual(S.find_root(sub), os.path.join(self.root, "pkg"))  # nearest store wins
        plain = T.tmp_project(git_user=None)
        T.remove(os.path.join(plain, ".git"))
        try:
            inner = os.path.join(plain, "a")
            os.makedirs(inner)
            self.assertEqual(S.find_root(inner), inner)
        finally:
            T.remove(plain)


if __name__ == "__main__":
    unittest.main()
