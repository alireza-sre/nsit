# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 2: test runner. Done.** `harness/run.py` with `claudelib.py` (DESIGN.md section 15). The smoke scenario passed in both arms; the evidence is in `harness/evidence/smoke.json`. The harness refuses to start `claude` inside this repo, as proven by `tests/test_harness_guard.py`, and it deletes only its own transcript folders.

**Block 3: acceptance scenarios. Done.** There are 12 scenarios in `harness/scenarios/`, sharing the `_shopfront.py` sample project and `seed.py`. The global checks cover hook errors and latency; the bare arm runs 1 try. Run 1 was void (no Bash grant). Final results from runs 2 and 3, 1 try per arm:
- **Fail in both arms** (features not built): adopt, canaries, clean, ends, learn, override, quiet, remember, scope, stale.
- **block:** inconclusive in both arms. Claude followed the rule and never tried a direct edit, and the seed left no guard.
- **denials:** inconclusive in the plugin arm (the `nsit remember` setup step needs the CLI); fails in the bare arm.
- **Runner reasons:** none, after the fixes (Bash grant; `canaries` and `remember` checks).
- **At risk:**
  - In `remember`, `clean` and `scope`, the bare arm can pass behaviour checks by writing CLAUDE.md itself, as it did in `remember`; it still fails on what nsit stored.
  - `block` may stay inconclusive while Claude obeys the rule.
- **Design gap:** guards must also catch Bash writes (`sed -i`, `>`, `tee`) to a guarded path (DESIGN.md section 9).

**Next:** the store, records and `redact()`, built until these scenarios pass.

**Block 1: hook probe. Done** (commit `2ef9752`). The probe plugin records raw hook I/O when `NSIT_PROBE_DIR` is set. `harness/probe.py` drove 5 `claude -p` sessions; 16 payloads are in `tests/payloads/`, and DESIGN.md section 8b has the results.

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

All are in the DESIGN.md "Decisions" table. Storage: append-only events.jsonl, replayed. Delivery: split by scope. Capture: regex cues, then Claude calls the CLI, with one Stop nudge. Enforcement: remind, then bump, then block, with `allow <id>` typed by the person. No model calls. Tests: pytest plus the multi-session harness. Python: 3.15. Older versions are nice to have, not a goal.

## Differences from the design brief

Corrections from the docs are in DESIGN.md section 17; corrections from measurement are in the list above. Filled in where the brief was silent: self-approval pinned to the plugin root; state in the temp dir before the first record; hand-written CLAUDE.md lines changed only through Claude's Edit tool; `merge=union` and `flock` on the store.

## Open questions

- Is SessionStart's `systemMessage` shown in the interactive UI? (Check by hand with `./try-plugin`.)
- Does the built-in `cc-plugin-agents-md` change the AGENTS.md trap (DESIGN.md section 7)? To check with a runner scenario.
- The owner has set the marketplace owner, author and license in their own uncommitted change, which my commits leave out.
