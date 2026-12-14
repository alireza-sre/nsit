# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 1: hook probe. Done.** The probe plugin (`solution/hooks/hooks.json`, `bin/nsit`, `nsit/{cli,hook}.py`) registers all 8 planned events. It records raw I/O only when `NSIT_PROBE_DIR` is set; otherwise it does nothing and exits 0. `harness/probe.py run` drove 5 `claude -p` sessions (Haiku, Claude Code 2.1.346) in a throwaway `/tmp` project. All 8 events fired, giving 16 variants. `probe.py sanitize` wrote them to `tests/payloads/`, and DESIGN.md has a new section 8b "Hook I/O".

**Next (block 2, proposed):** store, records and redact, with pytest units that use `tests/payloads/`.

## Assumptions that turned out wrong

1. **"A SessionStart rebuild may reach only the next session."** Wrong: a CLAUDE.md written by the `startup` hook is the one Claude reads in that session.
2. **"Lower-level rules override inherited ones"** (owner's answer 7). Claude Code doesn't do this. Root and `sub/` rules both load, and Claude reports the conflict without choosing. nsit must write overrides out explicitly (DESIGN.md "Decisions").
3. **"InstructionsLoaded logs every load, with reason `compact` after compaction."**
   - It doesn't fire at a fresh start for CLAUDE.md or always-on rules.
   - After compaction its reason is `session_start`.
   - The load log is reliable for path rules only, and it is cleared at SessionStart `compact`.
4. **"SessionStart `systemMessage` is shown to the person."** In `-p` it isn't emitted as a notice; it appears only in the raw `hook_response`. The other events' messages show as `"<Event>[:<Tool>] says: …"`. Interactive display is unverified, so SessionStart notices are repeated later in the session.
5. **"Claude reads a deny reason as a plain reason."** It arrives as `PreToolUse:Bash hook error: <reason>`, so the reason must open with what happened.
6. **"`-p` `result` is Claude's answer."** After a Stop continuation, `result` is only the continuation's reply. The harness and judge must read every assistant message.
7. **"try-plugin conditions load only this plugin."** Built-in plugins (such as `cc-plugin-agents-md`) still load.
8. **"`globs` echoes the frontmatter."** `src/**` is reported as `["src"]`.

Confirmed as designed: exec-form `${CLAUDE_PLUGIN_ROOT}` in `args`. Also:
- Bare `nsit` is on the Bash PATH, and the plugin variables are unset in Bash.
- `additionalContext` reaches Claude from every event that has it.
- Hook `allow` gets a command through `-p` Manual mode.
- Deny holds, and no PostToolUse follows it.
- PostToolUseFailure fires on a non-zero exit with `error: "Exit code N\n<stderr>"`.
- PreCompact plain stdout survives compaction.
- The Stop continuation sets `stop_hook_active`.
- Path rules load on Read and vanish at compaction.
- CLAUDE.md is re-read after compaction.

New and useful:
- `prompt_id` is shared by every hook in a turn, which ties `allow <id>` to the turn exactly.
- The Edit `tool_response` contains the whole original file: never store it.

## Decisions

All are in the DESIGN.md "Decisions" table. Storage: append-only events.jsonl, replayed. Delivery: split by scope. Capture: regex cues, then Claude calls the CLI, with one Stop nudge. Enforcement: remind, then bump, then block, with `allow <id>` typed by the person. No model calls. Tests: pytest plus the multi-session harness. Python: 3.9-compatible, tested on 3.9 and 3.15.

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
