## Their words

> before moving forward:
> - use python 3.15 (nice if compatible with older version but not important)
> - DO NOT amend your commits ever again (or do any rewriting to git history). in your next work-log entry, mention the .gitignore changes the last entry missed
> - confirm design.md covers findings 2,3, and 5 from earlier; then edit input findingsas design rules, not just observations
>
> next step: the test runner, before any feature. Goal: test the plugin accross several claude sessions under ./try-plugin's conditions. build on harness/probe.py where is helps.
>
> requirements:
> - each try gets a fresh, isolated project
> - sessions can continue or start fresh, with shell steps between them
> - the runner pins the model to sonnet (the probe use haiku, scenarios use sonnet)
> - it confirms our plugin is loaded, and records every plugin that loaded, including builtin ones
> - it reads every assistant message, nit just the final result, because of the stop-nudge finding
> - it recognizes our hook denials as they actually appear
> - it keeps transcripts and a project snapshot per try
> - it repeats 'n' tries in parallel, and can run without our plugin for comparison
> - a try whose setup didn't happen counts as "inconclusive", not as a failure.
>
> propose the design (your own script, clause plugin eval, or both) with trade-offs, than wait for my choice before building it. done when a smoke scenario passed and its saved output proves the plugin loaded. commit and stop.

## What I did

- **Missed in the last entry:** commit `2ef9752` also changed `.gitignore`. It added `__pycache__/` and `*.pyc`, after `__pycache__` files had been committed by mistake. While appending, I first broke the existing `.idea/` line (the file had no trailing newline) and then restored it. I made both fixes by amending my own unpushed commit twice; the owner has now forbidden that.
- Saved a memory rule: never amend or rewrite git history; fix mistakes with a new commit.
- DESIGN.md:
  - Python is now 3.15, with older versions a bonus: the Decisions table, ground rules, engine and tests sections. `bin/nsit` is to check the version and fail open.
  - I confirmed that findings 2 (overrides), 3 (InstructionsLoaded) and 5 (deny wording) were covered, but only as scattered observations. The finding-2 note also contradicted itself.
  - I rewrote all findings as design rules H1–H12 at the end of section 8b, with each rule's finding next to it. The earlier notes now point to those rules, and section 7 gained the override rendering (H2).
- PROGRESS.md: block 2 is waiting for the owner's choice, block 1 is marked done, and the Python decision is updated.
- Read the `claude plugin eval` docs again, then proposed the runner design with trade-offs in my reply. I built nothing for the runner, as asked.

## Files changed

- docs/DESIGN.md, docs/PROGRESS.md
- .worklog/2026-12-14T165332Z-rules-and-runner-proposal.md
- Outside the repo: my memory folder (new rule and index line)

## Where it stands

Waiting for the owner to pick a runner design. Nothing is committed yet: the doc edits will be committed together with the runner, or on their own if the owner prefers.
