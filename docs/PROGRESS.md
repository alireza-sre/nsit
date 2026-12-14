# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 8: secrets, hardening, briefings, README. Done, except CI and the scenario runs (skipped by the owner's call).**
- Secrets: `tests/test_secret_paths.py` plants fake secrets in every hook input (whole-file Edit/Write inputs and responses, Bash commands and output, failures, prompts, adopted CLAUDE.md lines) and scans the project, temp state and plugin data. All paths were already clean.
- Hardening: path guards also catch writes after `cd`, `find -delete`/`-exec`, `xargs`, `ln`/`rsync`/`scp`. Hooks wait at most 1.5 s for the lock, and git checks and the file walk are time-bounded. An import error fails open. Projects where nothing happened stay untouched (`tests/test_hardening.py`).
- Owner's decisions recorded in DESIGN.md. `tests/test_scenario_checks.py` shows `quiet` and `clean` still fail on real chatter and real duplicates. Briefings stay within 1,500 characters (`cues.BRIEF_MAX`), and the syntax moved into four skills.
- README.md replaces the brief; `./check` has no FAIL. 211 unit tests pass.

**Next:** CI (GitHub Actions); run `canaries` and `quiet`; then the full run: `python3 harness/run.py all --tries 2 --bare-tries 1`.

**Block 7: `ends`, `stale`, `clean`, `override` and `adopt`. Done.** End conditions, staleness, day-one housekeeping and rule H2:
- `checks.py`: `ends` (merged/tag/date/gone/exists, local refs only) and anchors checked at every SessionStart and after git or file-changing tools; an ended record keeps its reason and leaves the generated files. Day one: duplicates merged into one `adopted` record, a folder rule moved to its rules file, a moved path fixed and anchored, a missing path flagged; Claude gets one exact Edit to remove the old lines (`who` from `git blame`).
- `remember --replaces '<line>'` starts the supersede chain at a hand-written line; `--overrides` takes an id or a line. A folder rule saved into a global rule's slot becomes its H2 exception; overrides follow a new version of the broader rule; the same rule in other words replaces instead of contradicting.
- PreToolUse denies a CLAUDE.md edit that would change a `<!-- DO NOT EDIT -->` region. `nsit audit` and `sync` run the checks.
- Scenario checks narrowed: `quiet` no longer counts adopted fixture lines (it contradicted `adopt`); `clean` no longer counts frontmatter `---` as a repeated line.
- Tests & runs: 189 unit tests passing (`tests/test_checks.py`, real git repos). Scenarios (plugin arm, 1 try, `2026-12-14T215820Z-5-scenarios`): **5/5 PASS**, 0 hook errors, 81 calls, 6–41 ms. The first run had `override` inconclusive (S1 turn limit after Claude saved the exception into the global slot); fixed in the store, then all five re-run.

**Next:** `canaries`, then a full 3-try run of all 12 scenarios, both arms.

**Block 6: `block`, `denials` and `learn`. Done.** Guard escalation, Bash write detection, H5 denials, `allow <id>`, lessons (`206b842`): 3/3 PASS.

**Block 5: `remember`, `scope` and no-false-memories (`quiet`). Done.** Hooks, cues, scoped delivery and single-reminder deduplication (`79a209d`): 3/3 PASS (plugin arm, 1 try, 5.6–25.5 ms hook latency).

**Blocks 1–4. Done.** Hook probe (16 payloads, DESIGN.md 8b); runner `harness/run.py` (never starts `claude` in this repo); 12 scenarios in `harness/scenarios/`; store, records, `redact()` and generated files (45-line/10,000-char budget).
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
