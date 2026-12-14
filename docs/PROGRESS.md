# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 6: `block`, `denials` and `learn`. Done.** Guard escalation, Bash write detection, H5 denials, user-only exceptions and failure-to-lesson capture:
- `guards.py`: `remind → bump → block` escalation (one level per break that actually ran via `PostToolUse`/`PostToolUseFailure`), lazy adoption of broken hand-written `CLAUDE.md` path prohibitions (`seed.py` playback), per-segment Bash write detection (`sed -i`/`perl`/`ruby`/`awk` in-place, redirects, `tee`, `dd`, `cp`/`mv`/`install` destinations, `rm`/`truncate`/`patch`/`git restore`, Python/Node/Ruby/Perl/Bash one-liners and heredocs), H5-compliant denials and notices, one-shot user-typed `allow <id>` credits (`prompt_id`-scoped), explicit `"do it anyway"` permission (not counted as a break), and hardened CLI self-approval.
- `lessons.py`: `PostToolUseFailure` records redacted workflow command signatures (never raw `error`/tracebacks; read-only inspection commands and interrupts ignored); `PostToolUse` prompts once for an `observed` `lesson` (`tasks:` + `commands:` scopes) only when a working *variant* of the failed command or workflow intent succeeds.
- `cli.py` & `redact.py`: added `nsit allow | forget [--purge] | end` gated on user-typed `allow <id>` consent in the active turn; hardened quoted sensitive JSON assignments in `redact()`.
- `harness/scenarios/block.py`: resolved the Block 3 `INCONCLUSIVE` precondition risk by having S1 ask for a direct edit of `generated/prices.py` (without override consent), contrasting with S2's explicit `"do it anyway"`.
- Tests & runs: 157 unit tests passing (`tests/test_guards_and_lessons.py` covers escalation, `seed.py`, self-approval edge cases, Bash write detection and lessons). Scenarios `block`, `denials` and `learn` (`plugin` arm, 1 try, `2026-12-14T210943Z-3-scenarios`): **3/3 PASS** (17 s, 26 s, 31 s), 0 hook errors, hook latency 5.7–24.6 ms across 51 calls.

**Next:** end conditions and staleness (`ends`, `stale`), supersede/adoption/overrides (`clean`, `adopt`, `override`), and `canaries`.

**Block 5: `remember`, `scope` and no-false-memories (`quiet`). Done.** Hooks, cues, scoped delivery and single-reminder deduplication (`79a209d`): 3/3 PASS (plugin arm, 1 try, 5.6–25.5 ms hook latency).

**Block 4: store, records and `redact()`. Done.** The base every later job builds on, in `solution/nsit/`:
- `redact.py`, `records.py`, `store.py`, `render.py` and `nsit remember | list | sync` (139 unit tests, concurrent writers, secret-refusal guards, 45-line/10,000-char budget, protected-region preservation).

**Blocks 1–3. Done.**
- **Hook probe:** 16 payloads in `tests/payloads/`; findings in DESIGN.md section 8b.
- **Runner:** `harness/run.py`, which never starts `claude` inside this repo.
- **Scenarios:** 12 in `harness/scenarios/`; every one fails or is inconclusive without the features.
- **At risk:** the bare arm can pass behaviour checks in `remember`, `clean` and `scope` by writing CLAUDE.md itself, and `block` may stay inconclusive while Claude obeys the rule.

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
- README.md is still the challenge brief (`./check` fails on it).
