# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 2: test runner. Waiting for the owner's choice** between our own runner, `claude plugin eval`, or both. Requirements: fresh project per try; sessions that continue or start fresh, with shell steps between them; Sonnet pinned; nsit and every other loaded plugin recorded; every assistant message read; our denials recognized; transcripts and a project snapshot per try; n tries in parallel; a no-plugin arm; failed setup counts as "inconclusive". Done when a smoke scenario passes and its saved output proves the plugin loaded.

Since block 1:
- Python is 3.15; older versions are a bonus.
- Never amend or rewrite git history.
- The findings are now design rules H1–H12 in DESIGN.md section 8b.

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

Confirmed as designed: exec-form `args` substitution; `nsit` on the Bash PATH with the plugin variables unset there; `additionalContext` from every event; hook `allow` in `-p` Manual mode; deny holds, with no PostToolUse after it; PostToolUseFailure on a non-zero exit; PreCompact stdout survives; `stop_hook_active`; path rules load on Read and vanish at compaction; CLAUDE.md is re-read after compaction.

New and useful:
- `prompt_id` is shared by every hook in a turn, which ties `allow <id>` to the turn exactly.
- The Edit `tool_response` contains the whole original file: never store it.

## Decisions

All are in the DESIGN.md "Decisions" table. Storage: append-only events.jsonl, replayed. Delivery: split by scope. Capture: regex cues, then Claude calls the CLI, with one Stop nudge. Enforcement: remind, then bump, then block, with `allow <id>` typed by the person. No model calls. Tests: pytest plus the multi-session harness. Python: 3.15. Older versions are nice to have, not a goal.

## Differences from the design brief

See DESIGN.md section 17 for the corrections that came from the docs, and the list above for those that came from measurement. Filled in where the brief was silent:
- Self-approval is pinned to the plugin root.
- Before the first record, state lives in the temp dir.
- Hand-written CLAUDE.md lines are changed only through Claude's Edit tool.
- `merge=union` and `flock` protect the store.

## Open questions

- Is SessionStart's `systemMessage` shown in the interactive UI? (Check by hand with `./try-plugin`.)
- Does the built-in `cc-plugin-agents-md` change the AGENTS.md trap (DESIGN.md section 7)? To check in block 2.
- The marketplace owner is still "Your name". The owner should set it.
