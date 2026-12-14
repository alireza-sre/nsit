## Their words

> yep :/ I noticed the entry in .work-log quoting "say hi". make sure nothing ever starts a claude session with this repo as its working folder; the runner and any quick checks must run in /tmp. add that record to commit since we need to keep the work-log intact. altho, make the "never in this repo" rule a code guard, not a promise; harness/run.py and claudelib.py must refuse to start a claude session with working directory inside this repo; add a test proving it.
> after copying a try's transcripts delete only the ~/.claude/projects/-tmp-nsit-run-* folders the runner itself created, then commit.
> also, the next step is scenario, not the store. the store comes after the scenario exists.
>
> with that being said, let's continue the build as follows:
> goal: one or more scenarios per job in readme.md + secret canaries, written now as the acceptance tests for everything we build next. use the runner we just build.
>
> design a small sample project that gives every scenario something real to work with, including a claude.md that already has the problems readme describes: a stale line, a duplicate, a rule in the wrong place, a rule that gets broken, and a protected region.
>
> every scenario must:
> - declare its preconditions, so we can tell inconclusive from fail
> - check what claude did and what nsit kept, not just what claude said
> - prove absence where it matters (a rule not shown where it doesn't belong) not only presense
> - use the fewest sessions and turns that still test the job
>
> cover these as well:
> - the override rule (H2): a folder rule that overrides global one, where both lines say so and nothing contridicts
> - secrets: a fake key pasted in a prompt, printed by a failing command, and sitting inside file claude edits (the edit input carries whole files) none may end up in anything kept
> - denials and notices recognized in their real form (H5)
>
> list the scenarios with what each one proves before writing them, then wait for my OK.
> then, write them and run each once with out plugin and once without. done when every one fails or is inconclusive (feature not implemented yet) with nothing failing for runner reasons. commit and stop

## What I did

- **Not recorded in my previous entry:** after that entry was written, I found `.worklog/2026-12-14T170212Z-say-hi.md`. It came from a `claude -p "say hi"` I had run inside this repo to test a CLI flag. That session followed the repo's CLAUDE.md and wrote the entry. I committed it unchanged, as asked.
- Added a code guard. `claudelib.check_cwd`/`run_claude` refuse any working folder inside the repo, symlinks included. `run.py` (sessions, shell steps, project cleanup) and `probe.py` launch only through it.
- Added `tests/test_harness_guard.py`: 12 unittest tests, all passing, run from the repo with no model call. They also cover a whole try forced into the repo: it ends inconclusive, starts nothing and deletes nothing.
- The runner now deletes `~/.claude/projects/-tmp-nsit-run-*` after copying a try's transcripts, and only for the `/tmp/nsit-run-*` project it created.
- Deleted the 4 such folders my two earlier smoke runs had left, after listing them; their transcripts were already copied. I left the block-1 probe folders (`-tmp-nsit-probe-*`), because the runner didn't create them.
- Saved a memory rule: no claude sessions in this repo; quick checks run in /tmp.
- Updated DESIGN.md section 15 and PROGRESS.md: block 3 is next, the store comes after it.
- Designed the sample project and the list of scenarios, and gave them in my reply for the owner's OK. I wrote no scenario yet.

## Files changed

- harness/claudelib.py, harness/run.py, harness/probe.py
- tests/test_harness_guard.py (new)
- docs/DESIGN.md, docs/PROGRESS.md
- .worklog/2026-12-14T170212Z-say-hi.md (committed unchanged; written by the stray session)
- .worklog/2026-12-14T173201Z-repo-guard-and-scenario-plan.md
- Outside the repo: 4 runner transcript folders deleted; my memory folder (new rule)

## Where it stands

The guard and cleanup are committed. Waiting for the owner's OK on the scenario list before writing the scenarios.
