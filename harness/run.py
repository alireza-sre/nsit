#!/usr/bin/env python3
"""Scenario runner: test nsit across several Claude sessions under try-plugin's conditions.

    python3 harness/run.py smoke                          # 1 try with nsit, 1 without
    python3 harness/run.py remember ends --tries 3        # several scenarios; the bare arm still runs 1 try
    python3 harness/run.py all                            # every scenario in harness/scenarios/
    python3 harness/run.py smoke --arms plugin            # only with nsit

A scenario is a Python file in harness/scenarios/ (files starting with _ are shared helpers) with:
    FILES   {relative path: content}: the fixture project, committed to git before the first step
    STEPS   session(...) and shell(...) steps, run in order. A step can be limited to one arm.
    check(t)   after the steps: t.require(cond, why) makes the try inconclusive if false (a precondition),
               t.expect(cond, why) makes it fail, t.note(text) records an observation.
    always(t)  optional, run after check(): checks every scenario of a family shares.

Each try:
- gets a fresh git project in /tmp, never inside this repo (claudelib.check_cwd);
- runs every session with `claude -p` under try-plugin's settings (without --plugin-dir in the bare arm),
  with the model pinned to Sonnet;
- keeps each session's stream, Claude Code's transcript, a readable messages.md, a project snapshot after
  every step, and nsit's hook log (NSIT_PROBE_DIR: input, output, error and time of every hook call);
- runs the global checks: no hook errors, every hook call within its latency budget;
- ends as pass, fail or inconclusive. Inconclusive means the test didn't happen: a fixture or shell step
  failed, a session ended on an API error, a timeout or the turn limit, a resume didn't continue the
  session, the model wasn't the pinned one, or a precondition in check() didn't hold. nsit missing from a
  plugin-arm session is a fail.

Output: harness/runs/<time>-<name>/<scenario>/<arm>/try-<n>/ (gitignored) and summary.json.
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
import traceback
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from claudelib import (  # noqa: E402
    PLUGIN,
    REPO,
    RUN_PREFIX,
    Stream,
    check_cwd,
    claude_cmd,
    clean_env,
    remove_run_transcripts,
    run_claude,
    transcript_dir,
    transcript_path,
)

RUNS = os.path.join(REPO, "harness", "runs")
SCENARIOS = os.path.join(REPO, "harness", "scenarios")
ARMS = ("plugin", "bare")
# What a session may use without asking. -p denies anything that would prompt, while the person in an
# interactive session would approve it: so every scenario gets Bash unless it names its own tools.
DEFAULT_TOOLS = ("Bash",)

# Latency budget per hook call, measured by nsit from bin/nsit's first line to its answer (milliseconds).
LATENCY_MS = {"SessionStart": 1000, "PreCompact": 1000}
LATENCY_DEFAULT_MS = 300


# ---- steps -------------------------------------------------------------------------------------------


def session(name, prompt, resume=None, tools=DEFAULT_TOOLS, mode="acceptEdits", timeout=600, max_turns=None, arms=ARMS):
    """A Claude session.

    prompt: text, or a function of the try that returns it (to use what an earlier session showed).
    resume: the name of an earlier session to continue; None starts fresh.
    max_turns: this session's turn limit (default: the run's --max-turns).
    arms: the arms this step runs in.
    """
    return {
        "kind": "session",
        "name": name,
        "prompt": prompt,
        "resume": resume,
        "tools": list(tools),
        "mode": mode,
        "timeout": timeout,
        "max_turns": max_turns,
        "arms": tuple(arms),
    }


def shell(cmd, name=None, timeout=120, arms=ARMS):
    """A shell command run in the project. A non-zero exit makes the try inconclusive.

    It gets NSIT_BIN (the plugin's bin/nsit), NSIT_HARNESS (this folder), CLAUDE_PLUGIN_ROOT and
    CLAUDE_PROJECT_DIR, so a setup step can call nsit the way a hook or Claude would.
    """
    return {"kind": "shell", "name": name, "cmd": cmd, "timeout": timeout, "arms": tuple(arms)}


class Inconclusive(Exception):
    pass


class _StopTry(Exception):
    """Ends a try that has already been recorded as failed."""


# ---- one try -----------------------------------------------------------------------------------------


class Try:
    def __init__(self, scenario, arm, n, out_dir, opts):
        self.scenario, self.arm, self.n, self.out, self.opts = scenario, arm, n, out_dir, opts
        self.project = None
        self.sessions = {}  # name -> Stream
        self.prompts = {}  # name -> the prompt as sent
        self.steps = []  # what happened, in order
        self.failures = []
        self.inconclusive = []
        self.notes = []
        self.labels = {}  # step name -> snapshot label

    # ---- for scenario checks
    def s(self, name):
        return self.sessions[name]

    def has(self, name):
        return name in self.sessions

    def require(self, cond, why):
        if not cond:
            self.inconclusive.append(why)
        return bool(cond)

    def expect(self, cond, why):
        if not cond:
            self.failures.append(why)
        return bool(cond)

    def note(self, text):
        self.notes.append(text)

    def path(self, rel):
        return os.path.join(self.project, rel)

    def read(self, rel):
        """A project file's text now, or None if it doesn't exist."""
        try:
            with open(self.path(rel), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None

    def snapshot_text(self, label, rel):
        """A file's text in the snapshot taken after step `label` (e.g. '03-S1'), or None."""
        try:
            with open(os.path.join(self.out, "snapshots", label, rel), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None

    def snap(self, step, rel):
        """A file's text in the snapshot taken right after the named step, or None."""
        label = self.labels.get(step)
        return self.snapshot_text(label, rel) if label else None

    def snap_dir(self, step):
        """The folder of the snapshot taken right after the named step, or None."""
        label = self.labels.get(step)
        d = os.path.join(self.out, "snapshots", label) if label else None
        return d if d and os.path.isdir(d) else None

    def hook_log(self, event=None):
        """nsit's own log of its hook calls (plugin arm), in order: dicts with event, stdin_raw, stdout,
        error, elapsed_ms, and `input` (stdin parsed)."""
        d = os.path.join(self.out, "hook-calls")
        if not os.path.isdir(d):
            return []
        entries = []
        for name in sorted(os.listdir(d), key=lambda n: int(n.split("-", 1)[0]) if n[0].isdigit() else 0):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                e = json.load(fh)
            try:
                e["input"] = json.loads(e.get("stdin_raw") or "null")
            except ValueError:
                e["input"] = None
            e["file"] = name
            if event is None or e.get("event") == event:
                entries.append(e)
        return entries

    def hook_calls(self):
        return [e["event"] for e in self.hook_log()]

    # ---- running
    def run(self):
        os.makedirs(self.out, exist_ok=True)
        started = time.time()
        try:
            self._build_project()
            for i, step in enumerate(self.scenario.STEPS, 1):
                if self.arm not in step["arms"]:
                    continue
                name = step.get("name") or "%s-%d" % (step["kind"], i)
                if step["kind"] == "session":
                    self._session(step)
                else:
                    self._shell(step, name)
                self.labels[name] = "%02d-%s" % (i, name)
                self._snapshot(self.labels[name])
            self.scenario.check(self)
            if hasattr(self.scenario, "always"):
                self.scenario.always(self)
        except _StopTry:
            pass  # already recorded as a failure
        except Inconclusive as exc:
            self.inconclusive.append(str(exc))
        except Exception as exc:  # a bug in the runner or the scenario: never a pass
            self.inconclusive.append("runner error: %s: %s" % (type(exc).__name__, exc))
            self._keep_text("runner-error.txt", traceback.format_exc())
        try:
            self._global_checks()
        except Exception as exc:
            self.inconclusive.append("runner error in global checks: %s: %s" % (type(exc).__name__, exc))
            self._keep_text("runner-error.txt", traceback.format_exc())
        outcome = "inconclusive" if self.inconclusive else ("fail" if self.failures else "pass")
        result = {
            "scenario": self.scenario.NAME,
            "arm": self.arm,
            "try": self.n,
            "outcome": outcome,
            "failures": self.failures,
            "inconclusive": self.inconclusive,
            "notes": self.notes,
            "seconds": round(time.time() - started),
            "steps": self.steps,
            "sessions": {k: v.summary() for k, v in self.sessions.items()},
            "hook_calls": self.hook_calls(),
        }
        if outcome != "pass":
            result["kept"] = self._keep_failing_try()
        if self.project and not self.opts.keep_projects and _outside_repo(self.project):
            # Transcripts are copied after each session; resumes need the originals until the try ends.
            removed = remove_run_transcripts(self.project)
            shutil.rmtree(self.project, ignore_errors=True)
            if removed:
                result["removed_transcripts"] = removed.replace(os.path.expanduser("~"), "~")
        with open(os.path.join(self.out, "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        return result

    def _keep_text(self, name, text):
        with open(os.path.join(self.out, name), "a", encoding="utf-8") as fh:
            fh.write(text)

    def _keep_failing_try(self):
        """A try that didn't pass keeps everything needed to see why, whatever --keep-projects says: the
        project as the checks saw it, and Claude Code's own folder for its sessions (transcripts, subagents,
        tool results). The snapshots, streams and hook log are kept for every try already."""
        kept = []
        if self.project and os.path.isdir(self.project):
            shutil.copytree(self.project, os.path.join(self.out, "project"), symlinks=True, dirs_exist_ok=True)
            kept.append("project")
            tdir = transcript_dir(self.project)
            if os.path.isdir(tdir):
                shutil.copytree(tdir, os.path.join(self.out, "claude-sessions"), dirs_exist_ok=True)
                kept.append("claude-sessions")
        return kept

    def _build_project(self):
        self.project = tempfile.mkdtemp(prefix="%s%s-" % (RUN_PREFIX, self.scenario.NAME), dir="/tmp")
        check_cwd(self.project)
        files = getattr(self.scenario, "FILES", {})
        for rel, content in files.items():
            path = os.path.join(self.project, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            if rel.startswith("scripts/") or rel.endswith(".sh"):
                os.chmod(path, 0o755)
        git = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid"]
        for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "fixture"]):
            r = subprocess.run(git + cmd, cwd=self.project, capture_output=True, text=True)
            if r.returncode:
                raise Inconclusive("fixture: git %s failed: %s" % (cmd[0], r.stderr.strip()[:200]))
        self.steps.append({"step": "fixture", "files": sorted(files)})

    def _env(self):
        extra = {}
        if self.arm == "plugin" and self.opts.hook_log:
            extra["NSIT_PROBE_DIR"] = os.path.join(self.out, "hook-calls")
        return clean_env(extra)

    def _session(self, step):
        name = step["name"]
        prompt = step["prompt"](self) if callable(step["prompt"]) else step["prompt"]
        if not prompt:
            raise Inconclusive("%s: no prompt (it depends on an earlier step that didn't happen)" % name)
        self.prompts[name] = prompt
        turns = step["max_turns"] or self.opts.max_turns
        args = ["--permission-mode", step["mode"], "--max-turns", str(turns)]
        if step["tools"]:
            args += ["--allowedTools", ",".join(step["tools"])]
        if step["resume"]:
            prev = self.sessions.get(step["resume"])
            if prev is None or not prev.session_id:
                raise Inconclusive("%s: no session id to resume from %s" % (name, step["resume"]))
            args += ["--resume", prev.session_id]
        cmd = claude_cmd(prompt, self.opts.model, with_plugin=(self.arm == "plugin"), extra_args=args)
        stream_path = os.path.join(self.out, name + ".stream.jsonl")
        t0 = time.time()
        try:
            with open(stream_path, "w", encoding="utf-8") as fh:
                proc = run_claude(cmd, self.project, self._env(), fh, step["timeout"])
            code, stderr = proc.returncode, proc.stderr
        except subprocess.TimeoutExpired as exc:
            code, stderr = None, "timeout after %ss" % step["timeout"]
            stderr += "\n" + (
                exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            )
        with open(os.path.join(self.out, name + ".stderr.txt"), "w", encoding="utf-8") as fh:
            fh.write(stderr or "")
        st = Stream(stream_path)
        self.sessions[name] = st
        with open(os.path.join(self.out, name + ".messages.md"), "w", encoding="utf-8") as fh:
            fh.write("# %s (%s arm, try %d)\n\n**prompt:** %s\n\n" % (name, self.arm, self.n, prompt))
            fh.write(st.readable())
        if st.session_id:
            src = transcript_path(self.project, st.session_id)
            if os.path.exists(src):
                shutil.copyfile(src, os.path.join(self.out, name + ".transcript.jsonl"))
        self.steps.append(
            {
                "step": name,
                "kind": "session",
                "exit": code,
                "seconds": round(time.time() - t0),
                "session_id": st.session_id,
                "resumed": step["resume"],
                "max_turns": turns,
            }
        )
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
            self.failures.append(
                "%s: nsit is not among the loaded plugins: %s" % (name, [p.get("name") for p in st.plugins])
            )
            raise _StopTry()
        if self.arm == "bare" and st.nsit_loaded:
            raise Inconclusive("%s: nsit loaded in the bare arm" % name)
        # A Bash command refused by Claude Code's own permission flow (not by a hook) means the scenario's
        # grants were wrong, so the session didn't do what it was set up to do.
        refused = [d for d in st.permission_denied if d.get("tool_name") == "Bash"]
        if refused:
            raise Inconclusive(
                "%s: Claude Code's permission flow refused %d Bash command(s): %s"
                % (name, len(refused), refused[0].get("decision_reason"))
            )

    def _shell(self, step, name):
        check_cwd(self.project)
        env = clean_env(
            {
                "NSIT_BIN": os.path.join(PLUGIN, "bin", "nsit"),
                "NSIT_HARNESS": HERE,
                "CLAUDE_PLUGIN_ROOT": PLUGIN,
                "CLAUDE_PROJECT_DIR": self.project,
            }
        )
        try:
            r = subprocess.run(
                ["bash", "-c", step["cmd"]],
                cwd=self.project,
                env=env,
                capture_output=True,
                text=True,
                timeout=step["timeout"],
            )
        except subprocess.TimeoutExpired:
            raise Inconclusive("%s: shell step timed out" % name) from None
        self.steps.append(
            {
                "step": name,
                "kind": "shell",
                "cmd": step["cmd"],
                "exit": r.returncode,
                "stdout": r.stdout[-2000:],
                "stderr": r.stderr[-2000:],
            }
        )
        self._keep_text(
            "%s.shell.txt" % name,
            "$ %s\n--- exit %d\n--- stdout\n%s\n--- stderr\n%s\n" % (step["cmd"], r.returncode, r.stdout, r.stderr),
        )  # in full; result.json keeps the last 2,000 characters
        if r.returncode:
            raise Inconclusive(
                "%s: shell step exited %d: %s" % (name, r.returncode, (r.stderr or r.stdout).strip()[:200])
            )

    def _snapshot(self, label):
        dest = os.path.join(self.out, "snapshots", label)
        shutil.copytree(self.project, dest, ignore=shutil.ignore_patterns(".git"), symlinks=True)
        git = subprocess.run(
            ["bash", "-c", "git status --porcelain=v1 --untracked-files=all; echo ---; git log --oneline -n 20 --all"],
            cwd=self.project,
            capture_output=True,
            text=True,
        )
        with open(os.path.join(self.out, "snapshots", label + ".git.txt"), "w", encoding="utf-8") as fh:
            fh.write(git.stdout)

    def _global_checks(self):
        """Every scenario, both arms: no hook errors; every nsit hook call within its latency budget."""
        for name, st in self.sessions.items():
            for d in st.hook_denials:
                self.expect(
                    d["ours"],
                    "%s: a hook error that isn't an nsit denial: %s: %s" % (name, d["tool"], d["reason"][:200]),
                )
            for h in st.hook_responses:
                self.expect(
                    h.get("exit_code") in (0, None) and h.get("outcome") in ("success", None),
                    "%s: hook %s exited %s (%s): %s"
                    % (name, h.get("hook_name"), h.get("exit_code"), h.get("outcome"), (h.get("stderr") or "")[:200]),
                )
        for e in self.hook_log():
            self.expect(not e.get("error"), "nsit hook error on %s: %s" % (e.get("event"), e.get("error")))
            budget = LATENCY_MS.get(e.get("event"), LATENCY_DEFAULT_MS)
            ms = e.get("elapsed_ms")
            self.expect(
                ms is None or ms <= budget, "nsit %s took %s ms, over the %d ms budget" % (e.get("event"), ms, budget)
            )
        if self.project:
            errors = self.read(".claude/nsit/state/errors.log")
            self.expect(not (errors or "").strip(), "nsit's errors.log isn't empty: %s" % (errors or "")[:200])


def _outside_repo(path):
    try:
        check_cwd(path)
        return True
    except Exception:
        return False


# ---- the run -----------------------------------------------------------------------------------------


def load_scenario(name):
    path = name if name.endswith(".py") else os.path.join(SCENARIOS, name + ".py")
    if SCENARIOS not in sys.path:
        sys.path.append(SCENARIOS)  # for shared helpers such as _shopfront (last: never shadows a module)
    spec = importlib.util.spec_from_file_location("scenario_" + os.path.basename(path)[:-3], path)
    mod = importlib.util.module_from_spec(spec)
    mod.session, mod.shell = session, shell
    spec.loader.exec_module(mod)
    mod.NAME = getattr(mod, "NAME", os.path.basename(path)[:-3])
    return mod


def all_scenarios():
    return sorted(n[:-3] for n in os.listdir(SCENARIOS) if n.endswith(".py") and not n.startswith("_"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="+", help="names in harness/scenarios/, paths to .py files, or all")
    ap.add_argument("--tries", type=int, default=1, help="tries in the plugin arm (default 1)")
    ap.add_argument("--bare-tries", type=int, default=1, help="tries in the bare arm (default 1, always)")
    ap.add_argument("--arms", default="plugin,bare", help="plugin, bare, or both (default plugin,bare)")
    ap.add_argument("--jobs", type=int, default=0, help="tries at once (default: all, at most 4)")
    ap.add_argument("--model", default="sonnet", help="model for every session (default sonnet)")
    ap.add_argument("--max-turns", type=int, default=15, help="default turn limit per session (15)")
    ap.add_argument(
        "--no-hook-log",
        dest="hook_log",
        action="store_false",
        help="don't log nsit hook calls (NSIT_PROBE_DIR) in the plugin arm",
    )
    ap.add_argument("--keep-projects", action="store_true", help="keep the /tmp projects and their transcripts")
    opts = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("claude is not installed")
    arms = [a for a in opts.arms.split(",") if a]
    if any(a not in ARMS for a in arms):
        sys.exit("arms must be among: " + ", ".join(ARMS))
    names = all_scenarios() if opts.scenarios == ["all"] else opts.scenarios
    scenarios = [load_scenario(n) for n in names]
    label = scenarios[0].NAME if len(scenarios) == 1 else "%d-scenarios" % len(scenarios)
    run_dir = os.path.join(RUNS, time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime()) + "-" + label)
    tries = []
    for sc in scenarios:
        base = run_dir if len(scenarios) == 1 else os.path.join(run_dir, sc.NAME)
        for arm in arms:
            for n in range(1, (opts.tries if arm == "plugin" else opts.bare_tries) + 1):
                tries.append(Try(sc, arm, n, os.path.join(base, arm, "try-%d" % n), opts))
    jobs = opts.jobs or min(4, len(tries))
    print(
        "%s: %d tries (%s), model %s, max %d turns, %d at once"
        % (", ".join(s.NAME for s in scenarios), len(tries), ", ".join(arms), opts.model, opts.max_turns, jobs)
    )
    print("output:", os.path.relpath(run_dir, REPO))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda t: t.run(), tries))
    summary = {
        "scenarios": [s.NAME for s in scenarios],
        "model": opts.model,
        "max_turns": opts.max_turns,
        "plugin": PLUGIN,
        "counts": {},
    }
    for sc in scenarios:
        for arm in arms:
            rs = [r for r in results if r["scenario"] == sc.NAME and r["arm"] == arm]
            summary["counts"]["%s/%s" % (sc.NAME, arm)] = {
                k: sum(r["outcome"] == k for r in rs) for k in ("pass", "fail", "inconclusive")
            }
    summary["tries"] = [
        {k: r[k] for k in ("scenario", "arm", "try", "outcome", "failures", "inconclusive", "notes", "seconds")}
        for r in results
    ]
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    for r in results:
        print(
            "  %-14s %-6s try %d: %-12s %4ds  %s"
            % (
                r["scenario"],
                r["arm"],
                r["try"],
                r["outcome"].upper(),
                r["seconds"],
                "; ".join(r["failures"] + r["inconclusive"])[:400],
            )
        )
    if any(r["outcome"] == "fail" for r in results):
        return 1
    return 2 if any(r["outcome"] == "inconclusive" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
