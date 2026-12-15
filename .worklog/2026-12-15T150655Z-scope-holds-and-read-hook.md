**Their words:**

[pasted: "You're right, my premise was wrong; thanks for checking. Go ahead with your proposal": revert the CLAUDE.md line for task- and command-scoped holds, keep the early ranking, scope file holds to the file and fix SKILL.md:24, restate the rule; for the ends check accept either source but read the rules file from the snapshot right after S1; count a direct Read of an nsit rules file as shown; confirm the hand-written ">>> docstring" line has left CLAUDE.md before scope's S2, else fix the scenario or adoption; commit the runner change separately first; unit tests for each change, run ends and scope, plugin arm, 1 try; report in at most 15 lines; about 15 lines]

**What I did:**
- I committed the runner change on its own (f7a3f21).
- I checked the scope snapshots of run 2026-12-15T142209Z: the hand-written `>>>` line was still in CLAUDE.md after S1 and only gone after S2. I fixed the scenario: a shell step in both arms drops the line before S1, and the check is inconclusive if it's still there before S2.
- I reverted the CLAUDE.md line for task- and command-scoped holds (render.py) and kept the early ranking of holds.
- I made the CLI question an unscoped hold whose text names a project file and suggest `--scope 'paths:<file>'`; the cue note says the same; I fixed SKILL.md:24.
- I added a PostToolUse hook on Read: a Read of `.claude/rules/nsit-*.md` logs that file as shown, so the PreToolUse fallback doesn't repeat it.
- I changed the ends check to accept the S1 snapshot's instruction files or hook output from S1 (before the merge).
- I added or changed unit tests for each change; the full suite (242 tests) passes, and ./check has no FAIL.
- I ran ends and scope, plugin arm, 1 try (run 2026-12-15T150610Z-2-scenarios): both PASS. The page.py hold was saved path-scoped to the file; the docstring line was gone before S1 in scope.
- I updated DESIGN.md and PROGRESS.md.

**Files changed:** harness/run.py, tests/test_harness_guard.py (runner commit); solution/nsit/render.py, solution/nsit/cli.py, solution/nsit/cues.py, solution/nsit/hook.py, solution/hooks/hooks.json, solution/skills/remember/SKILL.md, harness/scenarios/ends.py, harness/scenarios/scope.py, tests/test_run_findings.py, tests/test_scenario_checks.py, docs/DESIGN.md, docs/PROGRESS.md.

**Where it stands:** Done. The new Read hook wasn't exercised in this run (Claude didn't read a rules file); it is covered by unit tests only.
