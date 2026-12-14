# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 1: hook probe. In progress.** Goal: replace assumptions about hooks with facts. Smallest plugin that registers every planned hook event and records raw input/output when an env var is set; trigger each event in a disposable project. Done when tests/payloads/ has one sanitized example per event, DESIGN.md has a "Hook I/O" section, and wrong assumptions are listed here.

**Done before it:** block 0 (design); plugin renamed to `nsit` in both manifests (validate passes; marketplace owner still "Your name"); decision review: the owner confirmed every recommended choice.

## Decisions

All in DESIGN.md, "Decisions" table, with reasons and the alternatives turned down:
- Storage: append-only events.jsonl in the project, committed, replayed.
- Delivery: split by scope (CLAUDE.md block, `nsit-*.md` rules, hooks).
- Capture: regex cues → Claude saves via the CLI; one Stop nudge; failure-then-fix lessons.
- Enforcement: PreToolUse guards remind → bump → block; `allow <id>` typed by the person.
- Model use: none by the plugin. Tests: pytest + multi-session harness, judge only for behaviour.
- Python: developed on 3.15, runnable and tested on 3.9+.

## What changed in this update

- DESIGN.md: new "Decisions" section; the open-question answers are folded into the design:
  `forget --purge`; `.env` variable names only (in memory) for `redact()`; overflow past 45 lines (150%) → Claude merges, else asks to raise the limit;
  `merged:` limits accepted; local off at `.claude/nsit/state/OFF`; consent by typed `allow <id>` / `nsit off`.
- DESIGN.md: Python line corrected (the macOS Command Line Tools ship 3.9, not 3.15).

## Differences from the design brief

From the docs (DESIGN.md section 17):
- Hooks run in exec form. Remind = no permission decision (`allow` would skip the person's prompt).
- Bare `nsit` counts as nsit's own call (`bin/` is on the Bash PATH).
- A new CLAUDE.md in an AGENTS.md-only repo starts with `@AGENTS.md`.
- The "saved" notice comes from PostToolUse on the CLI call. PostToolUse also covers Edit, Write and NotebookEdit.
- SessionStart also runs on `compact`; PreCompact answers with plain stdout.
- Cues come only from typed text: not pasted blocks, not automatic turns.
- The harness never uses `--bare`; `claude plugin eval` can't replace it.

Filled in where the brief was silent or contradicted itself:
- Self-approval pinned to this plugin's root; refuses `$`, `&`, `<`, newlines, leading `VAR=`; never covers `allow`, `off`, `on` or ending a guarded record.
- Before the first record, hook session state lives in the temp dir.
- Hand-written CLAUDE.md lines are changed only through Claude's Edit tool.
- `merge=union` on events.jsonl; `flock` on every write.

## Open questions

None open. To verify in harness/: a CLAUDE.md rebuilt at SessionStart reaches the same session; root `.claude/rules/` reach a session started in a subdirectory, and lower-level rules win.
