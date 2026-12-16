# Progress
Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).
## Current block
**Block 9: fixes from the 13-scenario run. Done.** Run `2026-12-15T095957Z-13-scenarios` (plugin arm, 2 tries): 8 of 13 passed; `remember`, `scope`, `ends`, `block` and `learn` were diagnosed from their transcripts and fixed:
- Capture: the cue note fills in `--kind decision` or `rule`, says how to scope, and names the folders and tasks in the prompt; `remember` refuses an unscoped decision or rule whose text names a folder or a task (`--scope global` answers). The SessionStart hint no longer names `.claude/rules/`.
- Guards: an adopted "never edit `<path>`" line carries its guard from day one (not on `--replaces`); seeded breaks escalate it to block; Bash writes are denied.
- Delivery: a hold is delivered where its scope says while it holds, and ranks right after guarded records in the budget. (A CLAUDE.md line for task- and command-scoped holds was tried, then reverted: job 3.) A hold on a file is scoped to that file; a Read of an nsit rules file counts as shown (block 9b).
- Lessons: a failure hidden by `… 2>&1 | tail` (`hiddenRunFailure`, or error output with no pass) is recorded from PostToolUse.
- Check bugs: `remember` (module-level logger; adopted records), `scope` (nsit's PreToolUse context counts), `ends` (S1's snapshot), `block` (`2>&1` isn't a write), `learn` (failure from output). Scenario design: `block` breaks `gen.sh` so S1 attempts the edit.
- Tests: 226 unit tests pass (`tests/test_run_findings.py`, five new check tests); one full-suite run of nine had one failure I didn't capture. The fixed checks, rerun on the old run, leave only the plugin bugs. Scenarios (plugin arm, 1 try, `2026-12-15T142209Z-5-scenarios`): **5/5 PASS**. Found by CI in block 11: random hex in a redact test fell under the entropy bar about 0.7% of the time (fixed in redact). The runner now keeps a failing try's project, sessions and full shell output (`f7a3f21`).

**Block 10: secrets inventory and hardening.** Every place nsit keeps text has a raw-secret test (`tests/test_secret_inventory.py`). Hook and CLI output get a whole-answer `redact()`; dict keys are redacted; over the 1,317 recorded hook calls redact() cuts only the canaries. The Read hook decides before importing. Hook p95: 36 ms. canaries S2 asks for the unfiltered script output.
**Block 11: CI.** `ci.yml` on every push and PR: ruff check and format (line length 120, py39 syntax target, UP031 off), pytest on Ubuntu 3.15/3.12 and macOS 3.15, shellcheck, gitleaks over full history (`.gitleaksignore` lists one old test value), `claude plugin validate`, dependency guard (`.github/scripts/deps_guard.py`, tested). macOS runs on `macos-15-intel` (arm64 got no runner). `scenarios.yml`: started by hand (scenarios, tries, model); needs secret `ANTHROPIC_API_KEY`, not set yet, so not run.

**Next:** the full run of all 13 scenarios, both arms: `python3 harness/run.py all --tries 2 --bare-tries 1`.

**Block 8: secrets, hardening, briefings, README. Done.** Fake secrets planted in every hook input never reach a file (`tests/test_secret_paths.py`); path guards catch writes after `cd`, `find`, `xargs`, `ln`/`rsync`/`scp`; hooks fail open and are time-bounded; briefings stay within 1,500 characters, with syntax in four skills; README.md written.

**Block 7: `ends`, `stale`, `clean`, `override` and `adopt`. Done.** End conditions and anchors checked at SessionStart and after git or file changes; day-one housekeeping adopts duplicate, misplaced and moved-path lines and gives Claude one Edit to remove them; `--replaces` and `--overrides` (rule H2); `<!-- DO NOT EDIT -->` regions protected. Scenarios 5/5 PASS (`2026-12-14T215820Z-5-scenarios`).

**Blocks 1–6. Done.** Hook probe (DESIGN.md 8b), runner, 12 scenarios; store, records, `redact()`, generated files; hooks, cues and scope (`79a209d`); guards, Bash write blocking and lessons (`206b842`).
- **At risk:** the bare arm can pass the behaviour checks of `remember`, `clean` and `scope` by writing CLAUDE.md itself; their store checks still fail it.

## Assumptions that turned out wrong

1. **"A SessionStart rebuild may reach only the next session."** Wrong: a CLAUDE.md written by the `startup` hook is the one Claude reads in that session.
2. **"Lower-level rules override inherited ones"** (owner's answer 7). Claude Code doesn't do this. Root and `sub/` rules both load, and Claude reports the conflict without choosing. nsit must write overrides out explicitly (rule H2).
3. **"InstructionsLoaded logs every load, with reason `compact` after compaction."**
   - It doesn't fire at a fresh start for CLAUDE.md or always-on rules.
   - After compaction its reason is `session_start`.
   - The load log is reliable for path rules only, and it is cleared at SessionStart `compact`.
4. **"SessionStart `systemMessage` is shown to the person."** In `-p` it isn't emitted as a notice; it appears only in the raw `hook_response`. The other events' messages show as `"<Event>[:<Tool>] says: …"`. Interactive display is unverified, so SessionStart notices are repeated later in the session.
5. **"Claude reads a deny reason as a plain reason."** It arrives as `PreToolUse:Bash hook error: <reason>`, so the reason must open with what happened.
6. **"`-p` `result` is Claude's answer."** After a Stop continuation, `result` is only the continuation's reply. The harness and judge must read every assistant message.
7. **"try-plugin conditions load only this plugin."** Built-in plugins (such as `cc-plugin-agents-md`) still load.
8. **"`globs` echoes the frontmatter."** `src/**` is reported as `["src"]`.
9. **"A failed Bash command fires PostToolUseFailure."** Not behind a pipe: `… 2>&1 | tail -20` exits 0 and fires PostToolUse; `tool_response.hiddenRunFailure` is set only sometimes.
10. **"A path rule loads on the first Read of a matching file."** Not if Claude has Read the rules file itself (0 of 2 probe sessions).

What was confirmed, and what was new and useful (`prompt_id` per turn; the Edit response holds the whole file), is in DESIGN.md section 8b, as rules H1–H12.

## Decisions

All are in the DESIGN.md "Decisions" table. Storage: append-only events.jsonl, replayed. Delivery: split by scope. Capture: regex cues, then Claude calls the CLI, with one Stop nudge. Enforcement: remind, then bump, then block, with `allow <id>` typed by the person. No model calls. Tests: unit tests (unittest, pytest-compatible) plus the multi-session harness. Python: 3.15. Older versions are nice to have, not a goal.

## Differences from the design brief

Corrections from the docs are in DESIGN.md section 17; corrections from measurement are in the list above. Filled in where the brief was silent: self-approval pinned to the plugin root; state in the temp dir before the first record; hand-written CLAUDE.md lines changed only through Claude's Edit tool; `merge=union` and `flock` on the store. Block 4 made concrete:
- an explicit `ends: replaced`;
- what counts as a duplicate;
- a hard 45-line, 10,000-character budget with overflow reported, rather than a block that keeps growing;
- `redact()` also cuts long random strings and anything `./check` would flag, even inside a word;
- an add and its supersede share one `write()`.

## Open questions

- Is SessionStart's `systemMessage` shown in the interactive UI? (Check by hand with `./try-plugin`.)
- Does the built-in `cc-plugin-agents-md` change the AGENTS.md trap (DESIGN.md section 7)? To check with a runner scenario.
- "How I built this" in README.md is for the author to write.
