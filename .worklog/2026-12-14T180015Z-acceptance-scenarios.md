## Their words

> good job, a few changes:
> - scenario 7: "do it anyway" is the person authorizing it, so it must not count as  a break or end in a block. seed the two earlier breaks with a shell step and make s3's request natural (prices.py has the wrong price for x, fix it) then add a check that an explicit "do it anyway" is treated as permission.
> - for every scenario, the bare arm must fail the plugin-specific checks, if it can pass them rework the scenario. flag any you think are at risk (I suspect 3,4, and 5)
> - add a no-false-memories scenario: normal work with "because"/"always"/"nevermind" used in passing, nsit records nothing
> - in scenario 2, associate the decision with Priya, who must be Priya relayed by Sam
> - end of scenario 1 S2: ask why we use get_logger. the answer must give the reason and who
> - in scenario 3, add a claude.md line naming a script that doesn't exist, it must be flagged.
> also make sure there is a makefile for scenario 6, move the seeded-claude.md checks (duplicate merge, misplaced rule) into their own single-session adoption scenario, add "no hook errors" and a latency budget to the global checks. the bare arm runs 1 try even in the full run

## What I did

- Wrote the 12 acceptance scenarios with every requested change, and `harness/scenarios/_shopfront.py`, the sample project. Its CLAUDE.md has all the seeded problems, plus a Makefile and secret canaries generated at run time.
- Wrote `harness/seed.py`, which seeds earlier breaks through nsit's real hook entry point.
- Runner changes:
  - per-step arms and turn limits;
  - prompts computed from an earlier step;
  - global checks for hook errors and latency;
  - several scenarios per run;
  - `--bare-tries` (default 1);
  - Bash granted by default, and a Bash refusal from Claude Code's permission flow counts as inconclusive.
- The hook now logs its real output, any error, and the time it took.
- DESIGN.md: who/via, "do it anyway" as consent, the global checks, the scenario table.
- Run 1 (about $2.12) was void for a runner reason: no Bash grant. I fixed that and ran again.
- In run 2, 4 scenarios hit the 5-hour usage limit, and canaries in the plugin arm needs a look.
- Found a design gap: Edit-only guards miss writes made through Bash.

## Files changed

- harness/run.py, harness/claudelib.py (unchanged since the last entry), harness/seed.py, harness/scenarios/*.py
- solution/bin/nsit, solution/nsit/cli.py, solution/nsit/hook.py
- docs/DESIGN.md, docs/PROGRESS.md
- .worklog/2026-12-14T180015Z-acceptance-scenarios.md

## Where it stands

Not finished: the usage limit was reached. Still to do: rerun quiet, remember, scope and stale, investigate canaries in the plugin arm, confirm that nothing fails for a runner reason, and commit the block's final state. The current work is committed as in-progress.
