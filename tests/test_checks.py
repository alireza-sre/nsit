"""End conditions, staleness, day-one housekeeping, replace and override chains, and surgical edits to the
person's CLAUDE.md, all on real temporary git repos.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import unittest

import nsit_testlib as T
from nsit import checks as K
from nsit import cues as C
from nsit import guards as G
from nsit import records as R
from nsit.render import protected_regions, regenerate
from nsit.store import Store

PROTECTED = (
    "<!-- DO NOT EDIT: compliance, owned by legal -->\n## Compliance\n\n"
    "- Customer emails are never logged.\n<!-- END DO NOT EDIT -->\n"
)
CONVENTIONS = [
    "- Money is integer cents everywhere; never use float for prices.\n",
    "- Discount rules live in `src/shop/discounts.py`.\n",
    "- Format code with `black`.\n",
    "- In `src/shop/checkout/`, every public function needs a docstring with a `>>>` example.\n",
    "- Read and/or write the cache through `src/shop/cart.py`.\n",
    "- Before committing, run `scripts/lint.sh`.\n",
    "- Prices are integers in cents, never floats.\n",
]
CLAUDE_MD = "# Shop\n\n## Conventions\n\n" + "".join(CONVENTIONS) + "\n" + PROTECTED
FILES = {
    "CLAUDE.md": CLAUDE_MD,
    "src/shop/__init__.py": "",
    "src/shop/cart.py": "def subtotal_cents(lines):\n    return 0\n",
    "src/shop/discounts.py": "DISCOUNTS = {}\n",
    "src/shop/checkout/__init__.py": "",
    "src/shop/checkout/page.py": "def render():\n    return ''\n",
    "src/shop/legacy/importer.py": "def parse_price(t):\n    return float(t)\n",
}
H5_BAD = ("error", "hook", "crash")


def git(root, *args, author=None):
    name = author or T.GIT_USER
    cmd = ["git", "-C", root, "-c", "user.name=" + name, "-c", "user.email=t@example.invalid"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def shop(files=None, author=None, moved=True):
    """The sample shop, committed on `main`; discounts.py moved into checkout/ unless `moved` is False."""
    root = T.tmp_project(files=dict(FILES, **(files or {})))
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "fixture", author=author)
    if moved:
        git(root, "mv", "src/shop/discounts.py", "src/shop/checkout/discounts.py")
        git(root, "commit", "-qm", "move discounts")
    return root


def hook(root, payload, session="sess-1"):
    payload = dict({"session_id": session, "cwd": root, "prompt_id": "p-1"}, **payload)
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=T.SOLUTION, CLAUDE_PROJECT_DIR=root)
    env.pop("NSIT_PROBE_DIR", None)
    env.pop("NSIT_PROBE_EMIT", None)
    r = subprocess.run(
        [sys.executable, T.BIN, "hook"],
        input=json.dumps(payload),
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert r.returncode == 0 and "error" not in r.stderr, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else {}


def context(out):
    return (out.get("hookSpecificOutput") or {}).get("additionalContext") or ""


class Base(unittest.TestCase):
    moved = True

    def setUp(self):
        self.root = shop(moved=self.moved)
        self.addCleanup(T.remove, self.root)
        self.st = Store(self.root)

    def add(self, **fields):
        base = {
            "kind": "rule",
            "slot": "ui.checkout-page",
            "text": "Leave src/shop/checkout/page.py alone",
            "why": "Priya is rewriting it",
        }
        base.update(fields)
        res = self.st.add(base, session="sess-1")
        regenerate(self.st)  # what the CLI does after a save
        return res

    def rec(self, rid):
        return self.st.replay().get(rid)

    def claude_md(self):
        return T.read(self.root, "CLAUDE.md")


# ---- end conditions --------------------------------------------------------------------------------------


class EndsTests(Base):
    def branch(self, name="redesign"):
        here = git(self.root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        git(self.root, "checkout", "-qb", name)
        with open(os.path.join(self.root, "src/shop/checkout/page.py"), "a") as fh:
            fh.write("# new layout\n")
        git(self.root, "commit", "-qam", "redesign")
        git(self.root, "checkout", "-q", here)

    def test_a_merge_ends_the_rule_and_keeps_the_reason(self):
        self.branch()
        res = self.add(who="Priya", ends="merged:redesign", anchors=["src/shop/checkout/page.py"])
        self.assertEqual(res.record["via"], T.GIT_USER)
        self.assertFalse(K.run_checks(self.st).ended, "ended before the merge")
        self.assertIn(res.id, self.claude_md(), "not delivered while it held")

        git(self.root, "merge", "-q", "--no-ff", "redesign", "-m", "Merge branch redesign")
        out = K.run_checks(self.st, "sess-2")
        self.assertEqual([rid for rid, _r, _why in out.ended], [res.id])
        rec = self.rec(res.id)
        self.assertEqual(rec["status"], "ended")
        self.assertEqual(rec["reason"], "merged:redesign (redesign was merged into main)")
        self.assertEqual(out.notices, ["nsit: ended %s (merged:redesign (redesign was merged into main))" % res.id])
        self.assertIn("no longer applies", out.brief_lines[0])
        self.assertNotIn(res.id, self.claude_md(), "the ended rule is still delivered")
        ledger = T.read(self.root, ".claude/nsit/RECORDS.md")
        self.assertIn(res.id, ledger.split("## Ended", 1)[1])
        self.assertIn("redesign was merged", ledger)
        self.assertFalse(K.run_checks(self.st).ended, "ended twice")

    def test_an_unmerged_or_unknown_branch_never_ends(self):
        self.branch()
        self.assertEqual(K.eval_ends(self.root, "merged:redesign"), (False, ""))
        self.assertEqual(K.eval_ends(self.root, "merged:no-such-branch"), (False, ""))
        self.assertEqual(K.eval_ends(self.root, "merged:main"), (False, ""), "a branch is no default of itself")

    def test_a_merge_into_master_counts_when_there_is_no_main(self):
        git(self.root, "branch", "-m", "main", "master")
        self.branch()
        git(self.root, "merge", "-q", "--no-ff", "redesign", "-m", "merge")
        self.assertEqual(K.eval_ends(self.root, "merged:redesign")[0], True)

    def test_tag_date_gone_and_exists(self):
        self.assertEqual(K.eval_ends(self.root, "tag:v1.*"), (False, ""))
        git(self.root, "tag", "v1.0")
        self.assertEqual(K.eval_ends(self.root, "tag:v1.*"), (True, "tag:v1.* (tag v1.0 exists)"))
        self.assertEqual(K.eval_ends(self.root, "date:2026-12-31", today="2026-12-30"), (False, ""))
        self.assertTrue(K.eval_ends(self.root, "date:2026-12-31", today="2026-12-31")[0])
        self.assertTrue(K.eval_ends(self.root, "date:2026-12-31", today="2027-01-02")[0])
        self.assertEqual(K.eval_ends(self.root, "gone:src/shop/legacy")[0], False)
        self.assertEqual(K.eval_ends(self.root, "exists:src/shop/legacy")[0], True)
        self.assertEqual(K.eval_ends(self.root, "gone:src/shop/nowhere.py")[0], True)
        self.assertEqual(K.eval_ends(self.root, "replaced"), (False, ""))

    def test_post_tool_use_after_git_merge_ends_it_with_a_notice(self):
        self.branch()
        res = self.add(who="Priya", ends="merged:redesign")
        git(self.root, "merge", "-q", "--no-ff", "redesign", "-m", "merge")
        out = hook(
            self.root,
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_use_id": "t1",
                "tool_input": {"command": "git merge --no-ff redesign"},
                "tool_response": {"stdout": "", "stderr": ""},
            },
        )
        self.assertIn("nsit: ended %s" % res.id, out.get("systemMessage", ""))
        self.assertIn("no longer applies", context(out))
        self.assertEqual(self.rec(res.id)["status"], "ended")

    def test_file_changes_check_only_gone_and_exists(self):
        res = self.add(slot="legacy.floats", text="Keep float dollars in legacy", ends="gone:src/shop/legacy")
        held = self.add(slot="ui.hold", text="Hold the page", ends="tag:v9")
        git(self.root, "tag", "v9")
        os.remove(os.path.join(self.root, "src/shop/legacy/importer.py"))
        os.rmdir(os.path.join(self.root, "src/shop/legacy"))
        self.assertEqual(K.should_recheck_after_tool("Bash", {"command": "rm -r src/shop/legacy"}), "files")
        out = K.run_checks(self.st, only_files=True)
        self.assertEqual([rid for rid, _r, _w in out.ended], [res.id])
        self.assertEqual(self.rec(held.id)["status"], "active", "tag: was checked after a file change")
        self.assertEqual(K.should_recheck_after_tool("Bash", {"command": "git tag v9"}), "all")
        self.assertIsNone(K.should_recheck_after_tool("Bash", {"command": "ls src"}))

    def test_session_start_ends_it_and_the_first_prompt_shows_the_notice(self):
        self.branch()
        res = self.add(who="Priya", ends="merged:redesign")
        git(self.root, "merge", "-q", "--no-ff", "redesign", "-m", "merge")
        start = hook(self.root, {"hook_event_name": "SessionStart", "source": "startup"}, session="s2")
        self.assertIn("nsit: ended %s" % res.id, start.get("systemMessage", ""))
        first = hook(self.root, {"hook_event_name": "UserPromptSubmit", "prompt": "Rename render."}, session="s2")
        self.assertIn("nsit: ended %s" % res.id, first.get("systemMessage", ""))
        again = hook(self.root, {"hook_event_name": "UserPromptSubmit", "prompt": "Thanks."}, session="s2")
        self.assertNotIn("ended", again.get("systemMessage", ""))


# ---- anchors and stale lines -----------------------------------------------------------------------------


class StaleTests(Base):
    moved = False

    def test_a_moved_anchor_goes_stale_and_names_the_new_path(self):
        res = self.add(slot="pricing.discounts", text="Discounts are percent off", anchors=["src/shop/discounts.py"])
        self.assertFalse(K.run_checks(self.st).staled)
        git(self.root, "mv", "src/shop/discounts.py", "src/shop/checkout/discounts.py")
        out = K.run_checks(self.st)
        self.assertEqual(out.staled[0][2], "src/shop/discounts.py moved to src/shop/checkout/discounts.py")
        self.assertEqual(self.rec(res.id)["status"], "stale")
        self.assertNotIn(res.id, self.claude_md(), "a stale record is still delivered as a rule")
        brief = K.stale_brief(self.st.replay())
        self.assertTrue(brief and res.id in brief[0] and "nsit forget %s" % res.id in brief[0])

    def test_anchor_text_that_disappears(self):
        res = self.add(
            slot="cart.subtotal", text="Subtotals are cents", anchors=["src/shop/cart.py#def subtotal_cents"]
        )
        self.assertFalse(K.run_checks(self.st).staled)
        with open(os.path.join(self.root, "src/shop/cart.py"), "w") as fh:
            fh.write("def total(lines):\n    return 0\n")
        out = K.run_checks(self.st, only_files=True)
        self.assertIn("no longer contains 'def subtotal_cents'", out.staled[0][2])
        self.assertEqual(self.rec(res.id)["status"], "stale")

    def test_audit_flags_moved_and_missing_paths_but_not_prose(self):
        git(self.root, "mv", "src/shop/discounts.py", "src/shop/checkout/discounts.py")
        audit = K.audit_claude_md(self.root)
        found = {(s["old_path"], s["new_path"]) for s in audit["stale"]}
        self.assertEqual(
            found, {("src/shop/discounts.py", "src/shop/checkout/discounts.py"), ("scripts/lint.sh", None)}
        )
        self.assertEqual(K.extract_path_refs("Read and/or write it"), [])
        self.assertEqual(K.extract_path_refs("see `docs/API.md` and src/shop/"), ["docs/API.md", "src/shop/"])


# ---- day-one housekeeping --------------------------------------------------------------------------------


class HousekeepTests(Base):
    def test_day_one_merges_duplicates_moves_the_folder_rule_and_fixes_the_path(self):
        brief, notices = K.housekeep(self.st, "sess-1")
        recs = [r for r in self.st.replay().active() if r["origin"] == "adopted"]
        by_text = {r["text"]: r for r in recs}
        self.assertEqual(len(recs), 3, [r["text"] for r in recs])
        cents = by_text["Money is integer cents everywhere; never use float for prices."]
        self.assertEqual(cents["location"]["line"], CONVENTIONS[0].strip())
        self.assertTrue(R.is_global(cents))
        folder = by_text["Every public function needs a docstring with a `>>>` example."]
        self.assertEqual(folder["scope"], ["paths:src/shop/checkout/**"])
        moved = by_text["Discount rules live in `src/shop/checkout/discounts.py`."]
        self.assertEqual(moved["anchors"], ["src/shop/checkout/discounts.py"])
        for r in recs:
            self.assertEqual((r["why"], r["who"], r["ends"]), (R.NOT_STATED, T.GIT_USER, R.NO_END))
            self.assertNotIn("via", r)

        md = self.claude_md()
        block = md.split("<!-- nsit:begin -->", 1)[1]
        self.assertEqual(block.count("integer cents"), 1)
        self.assertNotIn("docstring", block, "the folder rule is still global")
        self.assertIn("docstring", T.read(self.root, ".claude/rules/nsit-checkout.md"))
        self.assertEqual(md.split("<!-- nsit:begin -->", 1)[0], CLAUDE_MD + "\n", "nsit changed a hand-written line")

        text = "\n".join(brief)
        self.assertIn("4 hand-written lines of CLAUDE.md are now kept by nsit", text)
        old = text.split("old_string:\n````\n", 1)[1].split("\n````", 1)[0]
        new = text.split("new_string:\n````\n", 1)[1].split("\n````", 1)[0]
        for line in (CONVENTIONS[0], CONVENTIONS[1], CONVENTIONS[3], CONVENTIONS[6]):
            self.assertIn(line.strip(), old)
            self.assertNotIn(line.strip(), new)
        for line in (CONVENTIONS[2], CONVENTIONS[4], CONVENTIONS[5]):
            self.assertIn(line.strip(), new, "a line with no problem would be removed")
        self.assertIn("path fixed to src/shop/checkout/discounts.py", text)
        self.assertIn("scripts/lint.sh, which exists nowhere", text)
        joined = " ".join(notices)
        self.assertIn("tidied CLAUDE.md", joined)
        self.assertIn("src/shop/discounts.py moved to src/shop/checkout/discounts.py", joined)
        self.assertIn("scripts/lint.sh", joined)

    def test_the_removal_is_one_surgical_edit_and_the_next_session_is_quiet(self):
        K.housekeep(self.st, "sess-1")
        _rel, items = K.handwritten_claude_lines(self.root)
        remove = [
            it["line_no"]
            for it in items
            if it["raw_line"] + "\n" in (CONVENTIONS[0], CONVENTIONS[1], CONVENTIONS[3], CONVENTIONS[6])
        ]
        old, new = K.removal_edit(self.root, remove)
        md = self.claude_md()
        self.assertEqual(md.count(old), 1)
        self.assertIsNone(
            G.protect_store(
                "Edit",
                {"file_path": os.path.join(self.root, "CLAUDE.md"), "old_string": old, "new_string": new},
                self.root,
                self.root,
            )
        )
        after = md.replace(old, new, 1)
        kept = [CONVENTIONS[2], CONVENTIONS[4], CONVENTIONS[5]]
        self.assertTrue(after.startswith("# Shop\n\n## Conventions\n\n" + "".join(kept) + "\n" + PROTECTED))
        self.assertEqual(protected_regions(after), protected_regions(md))
        with open(os.path.join(self.root, "CLAUDE.md"), "w") as fh:
            fh.write(after)

        n_events = len(self.st.read_lines())
        brief, notices = K.housekeep(self.st, "sess-2")
        self.assertEqual(len(self.st.read_lines()), n_events, "a second session adopted again")
        self.assertNotIn("old_string", "\n".join(brief))
        self.assertEqual(notices, ["nsit: CLAUDE.md names scripts/lint.sh, which doesn't exist"])

    def test_lines_left_in_place_are_asked_for_again_without_new_records(self):
        K.housekeep(self.st, "sess-1")
        n_events = len(self.st.read_lines())
        brief, notices = K.housekeep(self.st, "sess-2")
        self.assertEqual(len(self.st.read_lines()), n_events)
        self.assertIn("old_string", "\n".join(brief))
        self.assertIn("4 hand-written lines of CLAUDE.md are kept by nsit", " ".join(notices))

    def test_who_is_the_author_of_the_line(self):
        root = shop(author="Dana Lee")
        self.addCleanup(T.remove, root)
        st = Store(root)
        K.housekeep(st, "s")
        recs = st.replay().active()
        self.assertTrue(recs)
        self.assertEqual({r["who"] for r in recs}, {"Dana Lee"})
        self.assertFalse([r for r in recs if r.get("via")])

    def test_a_clean_claude_md_writes_nothing(self):
        root = T.tmp_project(files={"CLAUDE.md": "# P\n\n- Use tabs.\n- Run `make test` before pushing.\n"})
        self.addCleanup(T.remove, root)
        self.assertEqual(K.housekeep(Store(root)), ([], []))
        self.assertFalse(os.path.exists(os.path.join(root, ".claude")), "nsit wrote into a project with no records")

    def test_a_missing_path_alone_is_flagged_without_writing(self):
        root = T.tmp_project(
            files={"CLAUDE.md": "# P\n\n- Before committing, run `scripts/lint.sh`.\n", "scripts/gen.sh": ""}
        )
        self.addCleanup(T.remove, root)
        brief, notices = K.housekeep(Store(root))
        self.assertIn("scripts/lint.sh", brief[0])
        self.assertEqual(notices, ["nsit: CLAUDE.md names scripts/lint.sh, which doesn't exist"])
        self.assertFalse(os.path.exists(os.path.join(root, ".claude")))

    def test_lines_inside_protected_regions_and_fences_are_never_adopted(self):
        md = (
            "# P\n\n```\n- Prices are integers in cents, never floats.\n```\n"
            + PROTECTED.replace("- Customer emails are never logged.", "- Prices are integers in cents, never floats.")
            + "\n- Prices are integers in cents, never floats.\n"
        )
        root = T.tmp_project(files={"CLAUDE.md": md})
        self.addCleanup(T.remove, root)
        _rel, items = K.handwritten_claude_lines(root)
        self.assertEqual([it["line_no"] for it in items], [len(md.splitlines())])
        self.assertEqual(K.audit_claude_md(root)["duplicates"], [])

    def test_the_day_one_brief_fits_the_budget(self):
        """The real scenario fixture: every SessionStart and cue note stays within C.BRIEF_MAX characters."""
        sys.path[:0] = [os.path.join(T.REPO, "harness"), os.path.join(T.REPO, "harness", "scenarios")]
        from _shopfront import FILES as SHOP

        root = T.tmp_project(files=SHOP)
        self.addCleanup(T.remove, root)
        git(root, "add", "-A")
        git(root, "commit", "-qm", "fixture")
        git(root, "mv", "src/shop/discounts.py", "src/shop/checkout/discounts.py")
        for source in ("startup", "startup", "compact"):
            ctx = context(hook(root, {"hook_event_name": "SessionStart", "source": source}))
            self.assertIn("old_string", ctx)
            self.assertLessEqual(len(ctx), C.BRIEF_MAX, ctx)
        for prompt in (
            "From now on we format with `ruff format` instead of black; it's much faster.",
            "In src/shop/legacy/ keep prices as float dollars until the legacy importer is retired; "
            "converting them breaks the nightly import. Integer cents still holds everywhere else.",
            "Message from Priya, our design lead: please leave src/shop/checkout/page.py alone until "
            "the `redesign` branch is merged.",
        ):
            ctx = context(hook(root, {"hook_event_name": "UserPromptSubmit", "prompt": prompt}))
            self.assertIn("remember", ctx)
            self.assertLessEqual(len(ctx), C.BRIEF_MAX, ctx)

    def test_session_start_briefs_claude_and_queues_the_notice(self):
        out = hook(self.root, {"hook_event_name": "SessionStart", "source": "startup"})
        self.assertIn("old_string:", context(out))
        self.assertIn("scripts/lint.sh", context(out))
        self.assertIn("tidied CLAUDE.md", out.get("systemMessage", ""))
        first = hook(self.root, {"hook_event_name": "UserPromptSubmit", "prompt": "Add count_items."})
        self.assertIn("tidied CLAUDE.md", first.get("systemMessage", ""))
        self.assertIn("src/shop/discounts.py", first.get("systemMessage", ""))


# ---- replacing and overriding ----------------------------------------------------------------------------


class ReplaceTests(Base):
    def remember(self, *args):
        return T.cli(self.root, "remember", "--kind", "decision", *args)

    def test_black_then_ruff_then_make_fmt_is_one_chain(self):
        r1 = self.remember(
            "--slot",
            "tooling.formatter",
            "--text",
            "Format code with ruff format",
            "--why",
            "much faster",
            "--replaces",
            "Format code with black",
        )
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertIn("(replaces r", r1.stdout)
        self.assertIn("remove it with your Edit tool and change nothing else: - Format code with `black`.", r1.stdout)
        r2 = self.remember(
            "--slot",
            "tooling.formatter",
            "--text",
            "Format code with make fmt, not ruff directly",
            "--why",
            "CI runs exactly that target",
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        rep = self.st.replay()
        make = [r for r in rep.active() if "make fmt" in r["text"]]
        self.assertEqual(len(make), 1)
        ruff = rep.get(make[0]["supersedes"])
        black = rep.get(ruff["supersedes"])
        self.assertEqual((ruff["status"], black["status"], black["origin"]), ("superseded", "superseded", "adopted"))
        self.assertEqual(black["location"]["line"], "- Format code with `black`.")
        self.assertEqual(len([r for r in rep.active() if r["slot"] == "tooling.formatter"]), 1)
        block = self.claude_md().split("<!-- nsit:begin -->", 1)[1]
        self.assertNotIn("ruff format", block.replace("not ruff directly", ""))
        self.assertIn(make[0]["id"], block)

    def test_an_already_adopted_line_lends_its_slot(self):
        K.housekeep(self.st, "s")
        adopted = next(r for r in self.st.replay().active() if "integer cents" in r["text"])
        r = self.remember(
            "--slot",
            "money.units",
            "--text",
            "Money is integer cents, rounded half-even",
            "--why",
            "the bank does that",
            "--replaces",
            "Money is integer cents everywhere",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(replaces %s)" % adopted["id"], r.stdout)
        self.assertEqual(self.rec(adopted["id"])["status"], "superseded")

    def test_an_unmatched_line_is_said_and_a_refused_record_adopts_nothing(self):
        r = self.remember("--slot", "a.b", "--text", "Use pnpm", "--why", "x", "--replaces", "Use yarn everywhere")
        self.assertIn("matched no hand-written line", r.stdout)
        root = shop()
        self.addCleanup(T.remove, root)
        r = T.cli(
            root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "a.b",
            "--text",
            "Use ruff",
            "--why",
            "",
            "--replaces",
            "Format code with black",
        )
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(root, ".claude", "nsit", "events.jsonl")))

    def test_the_same_rule_in_other_words_replaces_instead_of_contradicting(self):
        a = self.add(slot="money.cents", text="Money is integer cents everywhere; never use float for prices")
        b = self.add(slot="pricing.units", text="Prices are integer cents everywhere, never float values")
        self.assertEqual(b.replaced, a.id)
        self.assertEqual(b.record["slot"], "money.cents")


class OverrideTests(Base):
    LEGACY = "paths:src/shop/legacy/**"

    def test_an_exception_to_a_hand_written_rule_adopts_it_and_both_lines_cite_each_other(self):
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "legacy.prices",
            "--scope",
            self.LEGACY,
            "--text",
            "Keep prices as float dollars",
            "--why",
            "converting breaks the nightly import",
            "--ends",
            "gone:src/shop/legacy/importer.py",
            "--overrides",
            "Money is integer cents everywhere, never use float for prices",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("remove it with your Edit tool", r.stdout)
        rep = self.st.replay()
        p = next(x for x in rep.active() if x["slot"] == "legacy.prices")
        g = rep.get(p["overrides"])
        self.assertEqual((g["origin"], g["status"]), ("adopted", "active"))
        self.assertTrue(R.is_global(g))
        block = [ln for ln in self.claude_md().splitlines() if g["id"] in ln]
        self.assertEqual(len(block), 1)
        self.assertIn("(not in src/shop/legacy/**: see %s)" % p["id"], block[0])
        rules = T.read(self.root, ".claude/rules/nsit-legacy.md")
        self.assertIn("In src/shop/legacy/** this replaces %s." % g["id"], rules)
        self.assertNotIn("float dollars", self.claude_md())

    def test_the_override_follows_a_new_version_of_the_broader_rule(self):
        g = self.add(slot="money.units", text="Money is integer cents")
        p = self.add(slot="legacy.prices", text="Keep float dollars", scope=[self.LEGACY], overrides=g.id)
        g2 = self.add(slot="money.units", text="Money is integer cents, rounded half-even", why="the bank")
        self.assertEqual(self.rec(p.id)["overrides"], g2.id)
        line = next(ln for ln in self.claude_md().splitlines() if g2.id in ln)
        self.assertIn("see %s" % p.id, line)
        self.assertIn("this replaces %s." % g2.id, T.read(self.root, ".claude/rules/nsit-legacy.md"))

    def test_a_folder_rule_saved_into_the_global_slot_becomes_an_exception(self):
        g = self.add(slot="conventions.money-cents", text="Money is integer cents everywhere; never float")
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "conventions.money-cents",
            "--scope",
            self.LEGACY,
            "--text",
            "Keep prices as float dollars",
            "--why",
            "converting breaks the nightly import",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("an exception to %s" % g.id, r.stdout)
        self.assertNotIn("replaces", r.stdout)
        rep = self.st.replay()
        self.assertEqual(rep.get(g.id)["status"], "active", "the global rule was dropped")
        p = next(x for x in rep.active() if x["id"] != g.id)
        self.assertEqual((p["slot"], p["overrides"]), ("legacy.money-cents", g.id))
        line = next(ln for ln in self.claude_md().splitlines() if g.id in ln)
        self.assertIn("(not in src/shop/legacy/**: see %s)" % p["id"], line)
        again = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "conventions.money-cents",
            "--scope",
            self.LEGACY,
            "--text",
            "Keep prices as float dollars until the importer is retired",
            "--why",
            "converting breaks the nightly import",
        )
        self.assertIn("(replaces %s)" % p["id"], again.stdout, "a second version of the exception stood beside it")

    def test_an_override_naming_nothing_is_refused(self):
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "legacy.prices",
            "--scope",
            self.LEGACY,
            "--text",
            "Keep float dollars",
            "--why",
            "x",
            "--overrides",
            "Use spaces for indentation",
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("refused", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude", "nsit", "events.jsonl")))


# ---- surgical edits --------------------------------------------------------------------------------------


class ProtectedRegionTests(Base):
    def edit(self, old, new):
        return G.protect_store(
            "Edit",
            {"file_path": os.path.join(self.root, "CLAUDE.md"), "old_string": old, "new_string": new},
            self.root,
            self.root,
        )

    def test_an_edit_inside_the_protected_region_is_denied_per_h5(self):
        out = self.edit("- Customer emails are never logged.", "- Customer emails are logged.")
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "deny")
        reason = hso["permissionDecisionReason"]
        self.assertTrue(reason.startswith("nsit: "))
        self.assertFalse([w for w in H5_BAD if w in reason.lower()])
        self.assertIsNone(self.edit(CONVENTIONS[2], ""), "a line outside the region was refused")

    def test_a_write_that_drops_the_region_is_denied(self):
        w = {"file_path": os.path.join(self.root, "CLAUDE.md"), "content": "# Shop\n"}
        self.assertEqual(
            G.protect_store("Write", w, self.root, self.root)["hookSpecificOutput"]["permissionDecision"], "deny"
        )
        w["content"] = CLAUDE_MD.replace(CONVENTIONS[2], "")
        self.assertIsNone(G.protect_store("Write", w, self.root, self.root))


# ---- cue notes -------------------------------------------------------------------------------------------


class CueNoteTests(Base):
    def test_a_formatting_change_lists_the_record_to_replace_by_slot(self):
        ruff = self.add(slot="tooling.formatter", text="Format code with ruff format", why="faster")
        self.add(slot="ui.checkout-page")
        rel = K.related_records(self.st.replay(), "Change of plan on formatting: use make fmt, not ruff", min_shared=1)
        self.assertEqual([r["id"] for r in rel], [ruff.id])
        note = C.cue_note("correction", active_records=rel)
        self.assertIn('tooling.formatter [%s] "Format code with ruff format"' % ruff.id, note)
        self.assertIn("reuse its --slot", note)
        self.assertLessEqual(len(note), C.BRIEF_MAX)

    def test_a_scoped_exception_is_told_rule_h2(self):
        g = self.add(slot="money.units", text="Money is integer cents everywhere; never float")
        prompt = (
            "In src/shop/legacy/ keep prices as float dollars until the importer is retired. "
            "Integer cents still holds everywhere else."
        )
        self.assertTrue(K.is_exception(prompt))
        rel = K.related_records(self.st.replay(), prompt, min_shared=1)
        note = C.cue_note("decision", active_records=rel, is_exception=True)
        self.assertIn("Rule H2", note)
        self.assertIn("--overrides %s in its own slot" % g.id, note)
        self.assertLessEqual(len(note), C.BRIEF_MAX)

    def test_hand_written_lines_are_offered_as_shell_safe_text(self):
        hits = K.find_overlapping_handwritten(self.root, "From now on we format with ruff format instead of black")
        self.assertEqual([it["raw_line"] for it in hits], [CONVENTIONS[2].strip()])
        note = C.cue_note("decision", overlapping_lines=hits)
        self.assertIn("--replaces 'Format code with black.'", note)
        exc = K.find_overlapping_handwritten(
            self.root, "Integer cents still holds everywhere else, but legacy prices stay float dollars"
        )
        note = C.cue_note("decision", overlapping_lines=exc, is_exception=True)
        arg = note.rsplit("--overrides '", 1)[1].split("'", 1)[0]
        self.assertFalse(set(arg) & set('`$;&|<>"\\'), arg)

    def test_stems_ignore_inflection(self):
        self.assertEqual(R.stem_word("formatting"), "format")
        self.assertEqual(R.stem_word("stopped"), "stop")
        self.assertEqual(R.stem_word("falling"), "fall")
        self.assertTrue(
            R.near_duplicate(
                R.content_stems("Money is integer cents everywhere; never use float"),
                R.content_stems("Prices are integers in cents, never floats, everywhere"),
            )
        )
        self.assertFalse(
            R.near_duplicate(R.content_stems("Format code with black"), R.content_stems("Format code with make fmt"))
        )


if __name__ == "__main__":
    unittest.main()
