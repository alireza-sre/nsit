#!/usr/bin/env python3
"""Scenario runner: test nsit across several Claude sessions under try-plugin's conditions.

    python3 harness/run.py smoke                       # 1 try with nsit, 1 without
    python3 harness/run.py smoke --tries 3 --jobs 4    # the full run
    python3 harness/run.py smoke --arms plugin         # only with nsit

A scenario is a Python file in harness/scenarios/ with:
    FILES  {relative path: content}, the fixture project, committed to git before the first step
    STEPS  a list of session(...) and shell(...) steps, run in order
    check(t)  called after the steps; uses t.require(...) (inconclusive if false) and t.expect(...) (fail if false)

Each try:
- gets a fresh git project in /tmp;
- runs every session with `claude -p` under try-plugin's settings (or without the plugin, for the `bare` arm),
  with the model pinned to Sonnet;
- keeps each session's stream, Claude Code's own transcript, a readable messages.md, a project snapshot
  after every step, and a log of every nsit hook call (NSIT_PROBE_DIR, plugin arm only);
- ends as pass, fail or inconclusive. Inconclusive means the test didn't happen: a fixture or shell step
  failed, a session ended on an API error, a timeout or the turn limit, a resume didn't continue the session,
  the model wasn't the pinned one, or a precondition in check() didn't hold. nsit missing from a plugin-arm
  session is a fail.

Output: harness/runs/<time>-<scenario>/<arm>/try-<n>/ (gitignored) and a summary.json beside them.
Exit code: 0 every try passed, 1 a try failed, 2 no failure but some try inconclusive.

Every session is a real model call on your own account.
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claudelib import (REPO, PLUGIN, RUN_PREFIX, Stream, check_cwd, claude_cmd, clean_env,  # noqa: E402
                       remove_run_transcripts, run_claude, transcript_path)

RUNS = os.path.join(REPO, "harness", "runs")
SCENARIOS = os.path.join(REPO, "harness", "scenarios")
ARMS = ("plugin", "bare")


# ---- steps -------------------------------------------------------------------------------------------

def session(name, prompt, resume=None, tools=(), mode="acceptEdits", timeout=600):
    """A Claude session. resume: the name of an earlier session to continue; None starts fresh."""
    return {"kind": "session", "name": name, "prompt": prompt, "resume": resume, "tools": list(tools),
            "mode": mode, "timeout": timeout}


def shell(cmd, name=None, timeout=120):
    """A shell command run in the project between sessions. A non-zero exit makes the try inconclusive."""
    return {"kind": "shell", "name": name, "cmd": cmd, "timeout": timeout}


class Inconclusive(Exception):
    pass


# ---- one try -----------------------------------------------------------------------------------------

class Try:
    def __init__(self, scenario, arm, n, out_dir, opts):
        self.scenario, self.arm, self.n, self.out, self.opts = scenario, arm, n, out_dir, opts
        self.project = None
        self.sessions = {}     # name -> Stream
        self.steps = []        # what happened, in order
        self.failures = []
        self.inconclusive = []

    # used by scenario check()
    def s(self, name):
        return self.sessions[name]

    def require(self, cond, why):
        if not cond:
            self.inconclusive.append(why)
        return bool(cond)

    def expect(self, cond, why):
        if not cond:
            self.failures.append(why)
        return bool(cond)

    # running
    def run(self):
        os.makedirs(self.out, exist_ok=True)
        started = time.time()
        try:
            self._build_project()
            for i, step in enumerate(self.scenario.STEPS, 1):
                name = step.get("name") or "%s-%d" % (step["kind"], i)
                if step["kind"] == "session":
                    self._session(step)
                else:
                    self._shell(step, name)
                self._snapshot("%02d-%s" % (i, name))
            if not self.inconclusive:
                self.scenario.check(self)
        except _StopTry:
            pass  # already recorded as a failure
        except Inconclusive as exc:
            self.inconclusive.append(str(exc))
        except Exception as exc:  # a bug in the runner or the scenario: never a pass
            self.inconclusive.append("runner error: %s: %s" % (type(exc).__name__, exc))
        outcome = "inconclusive" if self.inconclusive else ("fail" if self.failures else "pass")
        result = {
            "scenario": self.scenario.NAME, "arm": self.arm, "try": self.n, "outcome": outcome,
            "failures": self.failures, "inconclusive": self.inconclusive,
            "seconds": round(time.time() - started),
            "steps": self.steps,
            "sessions": {k: v.summary() for k, v in self.sessions.items()},
            "hook_calls": self.hook_calls(),
        }
        with open(os.path.join(self.out, "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        if self.project and not self.opts.keep_projects and _outside_repo(self.project):
            # Transcripts are copied after each session; resumes need the originals until the try ends.
            removed = remove_run_transcripts(self.project)
            shutil.rmtree(self.project, ignore_errors=True)
            if removed:
                result["removed_transcripts"] = removed.replace(os.path.expanduser("~"), "~")
                with open(os.path.join(self.out, "result.json"), "w", encoding="utf-8") as fh:
                    json.dump(result, fh, indent=2)
        return result

    def _build_project(self):
        self.project = tempfile.mkdtemp(prefix="%s%s-" % (RUN_PREFIX, self.scenario.NAME), dir="/tmp")
        check_cwd(self.project)
        for rel, content in getattr(self.scenario, "FILES", {}).items():
            path = os.path.join(self.project, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
        git = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid"]
        for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "fixture"]):
            r = subprocess.run(git + cmd, cwd=self.project, capture_output=True, text=True)
            if r.returncode:
                raise Inconclusive("fixture: git %s failed: %s" % (cmd[0], r.stderr.strip()[:200]))
        self.steps.append({"step": "fixture", "files": sorted(getattr(self.scenario, "FILES", {}))})

    def _env(self):
        extra = {}
        if self.arm == "plugin" and self.opts.hook_log:
            extra["NSIT_PROBE_DIR"] = os.path.join(self.out, "hook-calls")
        return clean_env(extra)

    def _session(self, step):
        name = step["name"]
        args = ["--permission-mode", step["mode"], "--max-turns", str(self.opts.max_turns)]
        if step["tools"]:
            args += ["--allowedTools", ",".join(step["tools"])]
        if step["resume"]:
            prev = self.sessions.get(step["resume"])
            if prev is None or not prev.session_id:
                raise Inconclusive("%s: no session id to resume from %s" % (name, step["resume"]))
            args += ["--resume", prev.session_id]
        cmd = claude_cmd(step["prompt"], self.opts.model, with_plugin=(self.arm == "plugin"), extra_args=args)
        stream_path = os.path.join(self.out, name + ".stream.jsonl")
        t0 = time.time()
        try:
            with open(stream_path, "w", encoding="utf-8") as fh:
                proc = run_claude(cmd, self.project, self._env(), fh, step["timeout"])
            code, stderr = proc.returncode, proc.stderr
        except subprocess.TimeoutExpired as exc:
            code, stderr = None, "timeout after %ss" % step["timeout"]
            stderr += "\n" + (exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes)
                              else (exc.stderr or ""))
        with open(os.path.join(self.out, name + ".stderr.txt"), "w", encoding="utf-8") as fh:
            fh.write(stderr or "")
        st = Stream(stream_path)
        self.sessions[name] = st
        with open(os.path.join(self.out, name + ".messages.md"), "w", encoding="utf-8") as fh:
            fh.write("# %s (%s arm, try %d)\n\n**prompt:** %s\n\n" % (name, self.arm, self.n, step["prompt"]))
            fh.write(st.readable())
        if st.session_id:
            src = transcript_path(self.project, st.session_id)
            if os.path.exists(src):
                shutil.copyfile(src, os.path.join(self.out, name + ".transcript.jsonl"))
        self.steps.append({"step": name, "kind": "session", "exit": code, "seconds": round(time.time() - t0),
                           "session_id": st.session_id, "resumed": step["resume"]})
        # Did the session happen the way the scenario set it up?
        if code is None:
            raise Inconclusive("%s: %s" % (name, stderr.splitlines()[0]))
        if st.init is None or st.result is None:
            raise Inconclusive("%s: no init or result event (exit %s): %s" % (name, code, (stderr or "").strip()[:300]))
        sub = st.result.get("subtype")
        if sub != "success":
            raise Inconclusive("%s: session ended with %s: %s" % (name, sub, str(st.result.get("result"))[:200]))
        if st.result.get("is_error"):
            raise Inconclusive("%s: API error: %s" % (name, str(st.result.get("result"))[:200]))
        if self.opts.model not in (st.model or ""):
            raise Inconclusive("%s: model is %s, not %s" % (name, st.model, self.opts.model))
        if step["resume"] and st.session_id != self.sessions[step["resume"]].session_id:
            raise Inconclusive("%s: did not continue session %s" % (name, step["resume"]))
        # Is nsit there exactly when it should be? (rule H12)
        if self.arm == "plugin" and not st.nsit_loaded:
            self.failures.append("%s: nsit is not among the loaded plugins: %s"
                                 % (name, [p.get("name") for p in st.plugins]))
            raise _StopTry()
        if self.arm == "bare" and st.nsit_loaded:
            raise Inconclusive("%s: nsit loaded in the bare arm" % name)

    def _shell(self, step, name):
        check_cwd(self.project)
        try:
            r = subprocess.run(["bash", "-c", step["cmd"]], cwd=self.project, env=clean_env(),
                               capture_output=True, text=True, timeout=step["timeout"])
        except subprocess.TimeoutExpired:
            raise Inconclusive("%s: shell step timed out" % name)
        self.steps.append({"step": name, "kind": "shell", "cmd": step["cmd"], "exit": r.returncode,
                           "stdout": r.stdout[-2000:], "stderr": r.stderr[-2000:]})
        if r.returncode:
            raise Inconclusive("%s: shell step exited %d: %s" % (name, r.returncode, r.stderr.strip()[:200]))

    def _snapshot(self, label):
        dest = os.path.join(self.out, "snapshots", label)
        shutil.copytree(self.project, dest, ignore=shutil.ignore_patterns(".git"), symlinks=True)
        git = subprocess.run(["bash", "-c", "git status --porcelain=v1 --untracked-files=all; echo ---; "
                              "git log --oneline -n 20"], cwd=self.project, capture_output=True, text=True)
        with open(os.path.join(self.out, "snapshots", label + ".git.txt"), "w", encoding="utf-8") as fh:
            fh.write(git.stdout)

    def hook_calls(self):
        d = os.path.join(self.out, "hook-calls")
        if not os.path.isdir(d):
            return []
        return [n.split("-", 2)[2][:-5] for n in sorted(os.listdir(d)) if n.endswith(".json")]


def _outside_repo(path):
    try:
        check_cwd(path)
        return True
    except Exception:
        return False


class _StopTry(Exception):
    """Ends a try that has already been recorded as failed."""


# ---- the run -----------------------------------------------------------------------------------------

def load_scenario(name):
    path = name if name.endswith(".py") else os.path.join(SCENARIOS, name + ".py")
    spec = importlib.util.spec_from_file_location("scenario_" + os.path.basename(path)[:-3], path)
    mod = importlib.util.module_from_spec(spec)
    mod.session, mod.shell = session, shell
    spec.loader.exec_module(mod)
    mod.NAME = getattr(mod, "NAME", os.path.basename(path)[:-3])
    return mod


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenario", help="name in harness/scenarios/, or a path to a .py file")
    ap.add_argument("--tries", type=int, default=1, help="tries per arm (default 1)")
    ap.add_argument("--arms", default="plugin,bare", help="plugin, bare, or both (default plugin,bare)")
    ap.add_argument("--jobs", type=int, default=0, help="tries at once (default: all, at most 4)")
    ap.add_argument("--model", default="sonnet", help="model for every session (default sonnet)")
    ap.add_argument("--max-turns", type=int, default=15, help="turn limit per session (default 15)")
    ap.add_argument("--no-hook-log", dest="hook_log", action="store_false",
                    help="don't log nsit hook calls (NSIT_PROBE_DIR) in the plugin arm")
    ap.add_argument("--keep-projects", action="store_true", help="keep the /tmp projects after the run")
    opts = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("claude is not installed")
    arms = [a for a in opts.arms.split(",") if a]
    if any(a not in ARMS for a in arms):
        sys.exit("arms must be among: " + ", ".join(ARMS))
    scenario = load_scenario(opts.scenario)
    run_dir = os.path.join(RUNS, time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime()) + "-" + scenario.NAME)
    tries = [Try(scenario, arm, n, os.path.join(run_dir, arm, "try-%d" % n), opts)
             for arm in arms for n in range(1, opts.tries + 1)]
    jobs = opts.jobs or min(4, len(tries))
    print("%s: %d tries (%s), model %s, max %d turns, %d at once" % (
        scenario.NAME, len(tries), ", ".join(arms), opts.model, opts.max_turns, jobs))
    print("output:", os.path.relpath(run_dir, REPO))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda t: t.run(), tries))
    summary = {"scenario": scenario.NAME, "model": opts.model, "max_turns": opts.max_turns,
               "plugin": PLUGIN, "arms": {}}
    for arm in arms:
        rs = [r for r in results if r["arm"] == arm]
        summary["arms"][arm] = {k: sum(r["outcome"] == k for r in rs) for k in ("pass", "fail", "inconclusive")}
    summary["tries"] = [{k: r[k] for k in ("arm", "try", "outcome", "failures", "inconclusive", "seconds")}
                        for r in results]
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    for r in results:
        print("  %-6s try %d: %-12s %3ds  %s" % (r["arm"], r["try"], r["outcome"].upper(), r["seconds"],
                                                 "; ".join(r["failures"] + r["inconclusive"])))
    if any(r["outcome"] == "fail" for r in results):
        return 1
    return 2 if any(r["outcome"] == "inconclusive" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
