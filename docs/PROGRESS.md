# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 4: store, records and `redact()`. Done.** The base every later job builds on, in `solution/nsit/`:
- `redact.py`: one `redact()` for every string nsit keeps. It covers `./check`'s patterns (matched exactly), plus Stripe, Google, GitLab, JWT, `password=`-style assignments, random strings near key/token/secret/password, any long random string, and values after `.env*` names (read in memory, never kept). It is idempotent.
- `records.py`: checks every field. Every record has why, who, when, scope and ends (`replaced` when there's no end condition). Replay survives union merges: a set before its add, broken lines, two current records in one slot.
- `store.py`: `events.jsonl`, created lazily, with `flock` on `state/lock`. A new record in a used slot replaces the old one, and the add and the supersede go out in one `write()`. Duplicates are refused (the same instruction in the slot, or the same text in another slot). Replacing a guarded record needs consent. A line that still looks secret isn't written.
- `render.py`: the CLAUDE.md block, `.claude/rules/nsit-<area>.md` and RECORDS.md.
  - Only the bytes between the markers change. Markers in code or in a closed `DO NOT EDIT` region are ignored. Duplicated, orphaned and conflicted blocks are repaired.
  - Each file holds at most 45 lines and 10,000 characters. Overflow is left out with a note, and reported.
  - Regenerating twice writes nothing.
- CLI: `nsit remember | list | sync`.
- Tests: 139 unit tests, all passing (`python3 -m unittest discover -s tests`; pytest isn't installed here). They include 8 processes and 6 threads writing at once, a test that fails with locking switched off, and secrets pushed through every CLI argument. No scenario was run.

**Next:** the hooks: SessionStart rebuild and brief, cues, ends and anchors, guards. Then the scenarios.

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
