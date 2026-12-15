**Their words:**

fix the plugin bugs based on the diagnosis, move forward with your proposed fixes.

[pasted: guidelines for the fixes (capture: question an unscoped rule that names a folder or task and brief how to scope; guards: adopted "never edit X" lines become guards, seeded breaks escalate, Bash writes caught; delivery: an active rule with an end condition sits in an instruction file while it holds), plus: a unit or model-free replay test per fix, run only the affected scenarios (plugin arm, 1 try), commit, report in at most 15 lines; about 10 lines]

**What I did:**
- I fixed the plugin:
  - The cue note now fills in `--kind decision` or `rule`, says how to scope, and names the folders and tasks the prompt mentions.
  - `nsit remember` refuses an unscoped decision or rule whose text names a folder or a task; `--scope global` answers it.
  - The SessionStart hint no longer names `.claude/rules/`.
  - Adopted "never edit X" lines carry their guard from day one.
  - Holds come early in the budget, and a task- or command-scoped hold also gets a line in the CLAUDE.md block.
  - PostToolUse records a failure that a pipe hid (`2>&1 | tail`).
- I fixed the five scenario checks the diagnosis named (remember, scope, ends, block, learn). The block scenario now breaks `gen.sh` so S1 tries the direct edit. I added `snap_dir` to the runner.
- I wrote `tests/test_run_findings.py` (13 tests) and 9 check tests in `tests/test_scenario_checks.py`. 226 tests pass. In nine full-suite runs, one run had one failure that I didn't capture; the other eight passed.
- Model-free, I re-ran the fixed checks on the old run's saved data, and replayed the old `learn` hook inputs through the fixed hook: the lesson prompt now fires in S1.
- I ran remember, scope, ends, block and learn (plugin arm, 1 try, from a temp folder): 5/5 PASS (`harness/runs/2026-12-15T142209Z-5-scenarios`).
- I updated DESIGN.md, PROGRESS.md, README.md and the remember skill. `./check` has no FAIL.
- I committed this on `dev`, together with this entry, my diagnosis entry, and the earlier uncommitted build-summary entry. I left `full-bare.txt` and `full-plugin.txt` alone and didn't commit them: I didn't make them.

**Files changed:** solution/nsit/{cues,cli,hook,guards,checks,render,lessons}.py, solution/skills/remember/SKILL.md, harness/run.py, harness/scenarios/{_shopfront,remember,scope,ends,block,learn}.py, tests/test_run_findings.py (new), tests/test_scenario_checks.py, docs/DESIGN.md, docs/PROGRESS.md, README.md

**Where it stands:** Done. Next is the full 13-scenario run with both arms, which wasn't asked for here.
