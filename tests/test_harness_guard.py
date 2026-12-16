"""The harness never starts a claude session inside this repo, and cleans up only its own transcripts.

Run: python3 -m unittest tests/test_harness_guard.py   (pytest collects it too)
No model is called: every test either refuses before launching or replaces subprocess.run.
"""

import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

HARNESS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "harness")
sys.path.insert(0, HARNESS)

import claudelib  # noqa: E402
import run  # noqa: E402

REPO = claudelib.REPO


def _no_launch(*args, **kwargs):
    raise AssertionError("a process was started: %r" % (args[0] if args else kwargs.get("args"),))


class RepoCwdGuard(unittest.TestCase):
    def test_refuses_repo_and_every_folder_inside(self):
        for cwd in (
            REPO,
            os.path.join(REPO, "harness"),
            os.path.join(REPO, "solution", "nsit"),
            os.path.join(REPO, ".worklog"),
            REPO + os.sep,
        ):
            with self.subTest(cwd=cwd), self.assertRaises(claudelib.RepoCwdRefused):
                claudelib.check_cwd(cwd)

    def test_refuses_a_symlink_into_the_repo(self):
        tmp = tempfile.mkdtemp(dir="/tmp")
        try:
            link = os.path.join(tmp, "looks-like-tmp")
            os.symlink(REPO, link)
            with self.assertRaises(claudelib.RepoCwdRefused):
                claudelib.check_cwd(link)
        finally:
            shutil.rmtree(tmp)

    def test_refuses_no_cwd_when_the_current_folder_is_in_the_repo(self):
        old = os.getcwd()
        os.chdir(os.path.join(REPO, "harness"))
        try:
            with self.assertRaises(claudelib.RepoCwdRefused):
                claudelib.check_cwd(None)
        finally:
            os.chdir(old)

    def test_allows_a_folder_in_tmp(self):
        tmp = tempfile.mkdtemp(dir="/tmp")
        try:
            self.assertEqual(claudelib.check_cwd(tmp), os.path.realpath(tmp))
        finally:
            shutil.rmtree(tmp)

    def test_a_sibling_with_the_repo_name_as_prefix_is_not_inside(self):
        tmp = tempfile.mkdtemp(dir="/tmp")
        try:
            with mock.patch.object(claudelib, "REPO", os.path.join(tmp, "nsit")):
                os.makedirs(os.path.join(tmp, "nsit-other"))
                claudelib.check_cwd(os.path.join(tmp, "nsit-other"))
        finally:
            shutil.rmtree(tmp)

    def test_run_claude_refuses_before_starting_anything(self):
        with mock.patch.object(claudelib.subprocess, "run", side_effect=_no_launch):
            with self.assertRaises(claudelib.RepoCwdRefused):
                claudelib.run_claude(["claude", "-p", "hi"], REPO, {}, None, 5)
            with self.assertRaises(claudelib.RepoCwdRefused):
                claudelib.run_claude(["claude", "-p", "hi"], os.path.join(REPO, "docs"), {}, None, 5)


class RunnerRefuses(unittest.TestCase):
    def _try(self, project, keep_projects=True):
        scenario = types.SimpleNamespace(NAME="guard", STEPS=[], FILES={}, check=lambda t: None)
        opts = types.SimpleNamespace(model="sonnet", max_turns=1, hook_log=False, keep_projects=keep_projects)
        out = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, out)
        t = run.Try(scenario, "plugin", 1, out, opts)
        t.project = project
        return t

    def test_session_step_in_repo_is_refused_without_launching(self):
        t = self._try(REPO)
        with (
            mock.patch.object(claudelib.subprocess, "run", side_effect=_no_launch),
            mock.patch.object(run.subprocess, "run", side_effect=_no_launch),
        ):
            with self.assertRaises(claudelib.RepoCwdRefused):
                t._session(run.session("S1", "say hi"))

    def test_shell_step_in_repo_is_refused_without_launching(self):
        t = self._try(os.path.join(REPO, "harness"))
        with mock.patch.object(run.subprocess, "run", side_effect=_no_launch):
            with self.assertRaises(claudelib.RepoCwdRefused):
                t._shell(run.shell("claude -p hi"), "shell-1")

    def test_a_whole_try_in_the_repo_ends_inconclusive_and_launches_nothing(self):
        t = self._try(None, keep_projects=False)  # cleanup on: it must still leave the repo alone
        t.scenario.STEPS = [run.session("S1", "say hi")]
        with (
            mock.patch.object(run.tempfile, "mkdtemp", return_value=REPO),
            mock.patch.object(run.shutil, "rmtree", side_effect=_no_launch),
            mock.patch.object(claudelib.subprocess, "run", side_effect=_no_launch),
            mock.patch.object(run.subprocess, "run", side_effect=_no_launch),
        ):
            result = t.run()
        self.assertEqual(result["outcome"], "inconclusive")
        self.assertIn("inside the nsit repo", " ".join(result["inconclusive"]))
        self.assertTrue(os.path.isdir(os.path.join(REPO, "harness")), "the repo must be left alone")


class TranscriptCleanup(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, self.home)
        patcher = mock.patch.dict(os.environ, {"HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _project(self, prefix):
        p = tempfile.mkdtemp(prefix=prefix, dir="/tmp")
        self.addCleanup(shutil.rmtree, p, True)
        d = claudelib.transcript_dir(p)
        os.makedirs(d)
        open(os.path.join(d, "s.jsonl"), "w").close()
        return p, d

    def test_removes_the_runners_own_transcript_folder(self):
        p, d = self._project(claudelib.RUN_PREFIX + "guard-")
        # /tmp resolves to /private/tmp on macOS, and Claude Code names the folder after the resolved path.
        tmp_slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath("/tmp"))
        self.assertTrue(os.path.basename(d).startswith(tmp_slug + "-nsit-run-"), d)
        self.assertEqual(claudelib.remove_run_transcripts(p), d)
        self.assertFalse(os.path.exists(d))

    def test_leaves_other_projects_alone(self):
        p, d = self._project("nsit-probe-")
        self.assertIsNone(claudelib.remove_run_transcripts(p))
        self.assertTrue(os.path.isdir(d))

    def test_leaves_the_repos_transcripts_alone(self):
        d = claudelib.transcript_dir(REPO)
        os.makedirs(d)
        self.assertIsNone(claudelib.remove_run_transcripts(REPO))
        self.assertTrue(os.path.isdir(d))


class FailingTryKeepsEverything(unittest.TestCase):
    """A try that doesn't pass keeps its project and Claude Code's session folder, and every shell step's full
    output; a passing try is cleaned up as before. No model call: the scenario has only a shell step."""

    setUp = TranscriptCleanup.setUp

    def _try(self, passes):
        out = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, out, True)
        check = (lambda t: None) if passes else (lambda t: t.expect(False, "boom"))
        mod = types.SimpleNamespace(
            NAME="keep", check=check, STEPS=[run.shell("seq 1 5000; echo oops >&2", name="long")]
        )
        t = run.Try(mod, "plugin", 1, out, opts=types.SimpleNamespace(keep_projects=False))
        t._global_checks = lambda: None
        real_build = t._build_project

        def build():  # a session folder, as Claude Code would have left one
            real_build()
            d = claudelib.transcript_dir(t.project)
            os.makedirs(d)
            with open(os.path.join(d, "s.jsonl"), "w") as fh:
                fh.write("{}\n")

        t._build_project = build
        return t.run(), out, t.project

    def test_a_failing_try_keeps_project_sessions_and_full_shell_output(self):
        res, out, project = self._try(passes=False)
        self.assertEqual((res["outcome"], res["kept"]), ("fail", ["project", "claude-sessions"]))
        self.assertTrue(os.path.isfile(os.path.join(out, "claude-sessions", "s.jsonl")))
        self.assertTrue(os.path.isdir(os.path.join(out, "project")))
        shell = open(os.path.join(out, "long.shell.txt")).read()
        self.assertIn("\n1\n2\n", shell)
        self.assertIn("5000", shell)
        self.assertIn("oops", shell)
        self.assertFalse(os.path.exists(project), "the /tmp project is still cleaned up")

    def test_a_passing_try_keeps_no_copy(self):
        res, out, _project = self._try(passes=True)
        self.assertNotIn("kept", res)
        self.assertFalse(os.path.exists(os.path.join(out, "project")))
        self.assertFalse(os.path.exists(os.path.join(out, "claude-sessions")))


if __name__ == "__main__":
    unittest.main()
