"""The CLI over the store: `nsit remember | list | sync`, run as Claude would run it from Bash.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import re
import unittest

import nsit_testlib as T

OK = re.compile(r'^nsit: saved (r[0-9a-f]{6}) (\w+) "(.*)"')


class Cli(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project(files={"CLAUDE.md": "# Shop\n"})

    def tearDown(self):
        T.remove(self.root)

    def remember(self, *extra, **kw):
        args = [
            "remember",
            "--kind",
            "decision",
            "--slot",
            "build.pkg",
            "--text",
            "Use pnpm, not npm",
            "--why",
            "CI caches pnpm",
        ]
        return T.cli(self.root, *(args + list(extra)), **kw)

    def events(self):
        text = T.read(self.root, ".claude/nsit/events.jsonl") or ""
        return [json.loads(x) for x in text.splitlines() if x.strip()]

    def test_remember_saves_and_writes_claude_md(self):
        r = self.remember()
        self.assertEqual(r.returncode, 0, r.stderr)
        m = OK.match(r.stdout)
        self.assertTrue(m, r.stdout)
        self.assertIn("→ CLAUDE.md", r.stdout.splitlines()[0])
        (e,) = self.events()
        self.assertEqual(e["id"], m.group(1))
        self.assertEqual(e["session"], "sess-1")
        self.assertEqual(e["record"]["who"], T.GIT_USER)
        self.assertIn("[%s]" % m.group(1), T.read(self.root, "CLAUDE.md"))

    def test_replace_duplicate_refuse(self):
        first = OK.match(self.remember().stdout).group(1)
        r = T.cli(
            self.root, "remember", "--kind", "decision", "--slot", "build.pkg", "--text", "Use bun", "--why", "faster"
        )
        self.assertIn("(replaces %s)" % first, r.stdout)
        n = len(self.events())
        r = T.cli(
            self.root, "remember", "--kind", "decision", "--slot", "build.pkg", "--text", "use bun.", "--why", "Faster"
        )
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.startswith("nsit: duplicate r"), r.stdout)
        self.assertEqual(len(self.events()), n)
        r = T.cli(self.root, "remember", "--kind", "opinion", "--slot", "x.y", "--text", "t", "--why", "w")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stdout.startswith("nsit: refused: kind must be one of"), r.stdout)

    def test_refused_before_the_first_record_writes_nothing(self):
        before = T.written_files(self.root)
        r = T.cli(self.root, "remember", "--kind", "rule", "--slot", "a.b", "--text", "t", "--why", " ")
        self.assertEqual(r.returncode, 2)
        self.assertIn('"not stated"', r.stdout)
        self.assertEqual(T.written_files(self.root), before)
        r = T.cli(self.root, "sync")
        self.assertEqual(r.stdout.strip(), "nsit: sync: no records yet; nothing written")
        self.assertEqual(T.written_files(self.root), before)

    def test_relayed_decision_and_scope_destinations(self):
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "checkout.page",
            "--text",
            "Leave the checkout page alone",
            "--why",
            "a redesign is coming",
            "--who",
            "Priya",
            "--scope",
            "paths:src/shop/checkout/**",
            "--ends",
            "merged:redesign",
            "--quote",
            "message from Priya: leave checkout alone until redesign is merged",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("→ .claude/rules/nsit-checkout.md", r.stdout)
        rec = self.events()[0]["record"]
        self.assertEqual((rec["who"], rec["via"], rec["ends"]), ("Priya", T.GIT_USER, "merged:redesign"))
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "release.notes",
            "--text",
            "Update CHANGELOG",
            "--why",
            "not stated",
            "--scope",
            "tasks:release",
            "--scope",
            "commands:git tag",
        )
        self.assertIn("→ prompts about release, before commands git tag", r.stdout)

    def test_guarded_record_needs_consent(self):
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "gen.hand-edit",
            "--text",
            "Never edit generated/ by hand",
            "--why",
            "gen.sh overwrites it",
            "--guard",
            "tool=Edit,path=generated/**,level=block",
        )
        rid = OK.match(r.stdout).group(1)
        r = T.cli(
            self.root, "remember", "--kind", "rule", "--slot", "gen.hand-edit", "--text", "Edit freely", "--why", "x"
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn('needs the person\'s consent (they type "allow %s")' % rid, r.stdout)

    def test_sync_is_idempotent_and_list_shows_the_five_answers(self):
        self.remember("--ends", "date:2030-01-01")
        first = T.cli(self.root, "sync")
        second = T.cli(self.root, "sync")
        self.assertEqual(second.stdout.strip(), "nsit: synced: 0 files changed")
        self.assertTrue(first.stdout.startswith("nsit: synced:"))
        r = T.cli(self.root, "list")
        self.assertIn("why: CI caches pnpm; %s, " % T.GIT_USER, r.stdout)
        self.assertIn("ends: date:2030-01-01", r.stdout)

    def test_root_flag_and_finding_the_root_from_a_subfolder(self):
        sub = os.path.join(self.root, "src", "deep")
        os.makedirs(sub)
        r = T.cli(sub, "remember", "--kind", "fact", "--slot", "a.b", "--text", "From below", "--why", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".claude", "nsit", "events.jsonl")))
        other = T.tmp_project()
        try:
            r = T.cli(other, "list", "--root", self.root)
            self.assertIn("From below", r.stdout)
        finally:
            T.remove(other)

    def test_unexpected_failure_is_reported_in_nsit_form(self):
        self.remember()
        events = os.path.join(self.root, ".claude", "nsit", "events.jsonl")
        os.chmod(events, 0)
        try:
            r = T.cli(self.root, "list")
        finally:
            os.chmod(events, 0o644)
        if os.geteuid() == 0:
            self.skipTest("root reads any file")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), "nsit: failed: PermissionError")
        self.assertIn("PermissionError at", T.read(self.root, ".claude/nsit/state/errors.log"))

    def test_secrets_through_every_argument_never_reach_a_file(self):
        fakes = T.fake_secrets()
        with open(os.path.join(self.root, ".env"), "w") as fh:
            fh.write("SHOP_DB=x\n")
        for i, (_name, (secret, _)) in enumerate(fakes.items()):
            T.cli(
                self.root,
                "remember",
                "--kind",
                "fact",
                "--slot",
                "s.n%d" % i,
                "--text",
                "Text %d %s" % (i, secret),
                "--why",
                "because " + secret,
                "--who",
                "Sam " + secret,
                "--via",
                secret,
                "--quote",
                secret,
                "--scope",
                "paths:src/%d/**" % i,
                "--scope",
                "commands:run " + secret,
                "--anchor",
                "src/a.py#" + secret,
                "--location",
                "CLAUDE.md:" + secret,
                "--origin",
                "adopted",
                session="sess-" + secret,
            )
            # a door that is refused must refuse without writing either
            T.cli(
                self.root,
                "remember",
                "--kind",
                "fact",
                "--slot",
                "s.bad%d" % i,
                "--text",
                "x " + secret,
                "--why",
                "y",
                "--ends",
                "merged:" + secret,
            )
        T.cli(
            self.root,
            "remember",
            "--kind",
            "fact",
            "--slot",
            "env.db",
            "--text",
            "use SHOP_DB=hunter2xyz",
            "--why",
            "x",
        )
        T.cli(self.root, "sync")
        needles = {k: v[1] for k, v in fakes.items()}
        needles["env"] = "hunter2xyz"
        self.assertEqual(T.secret_hits(self.root, needles), [])
        self.assertGreaterEqual(len(self.events()), len(fakes))


if __name__ == "__main__":
    unittest.main()
