## Their words

(none: no new message since my last entry; I went on after the usage limit reset)

## What I did

- Looked into the `canaries` plugin-arm inconclusive from run 2. It was a scenario bug: Claude ran `deploy_check.sh; echo "exit=$?"`, which printed the token but exited 0, and the precondition required a failed call. It now requires only that the token showed up in a command's output.
- Reran the 5 scenarios that the usage limit had stopped, or that had the bug: quiet, remember, scope, stale, canaries. All 10 tries fail, none for a runner reason.
- Found a false pass in `remember`. The "who decided" check matched "sam" inside other words such as "same", while the bare answer actually said it couldn't find the author. I fixed the check to match the word Sam and to reject "couldn't find"/"no record" answers, and tested it on both answers. I didn't rerun it, because both arms already fail on the store checks.
- Final results for every scenario:
  - fail in both arms: 10 scenarios;
  - `block`: inconclusive in both arms;
  - `denials`: inconclusive in the plugin arm, fail in the bare arm.
- Updated PROGRESS.md (block 3 done, at-risk scenarios, next step: the store) and DESIGN.md section 9 (guards must catch writes made through Bash).

## Files changed

- harness/scenarios/canaries.py, harness/scenarios/remember.py
- docs/PROGRESS.md, docs/DESIGN.md
- .worklog/2026-12-14T193213Z-acceptance-runs-done.md

## Where it stands

Block 3 is done and committed. Every scenario fails or is inconclusive with no feature built, and none for a runner reason. Stopping as asked.
