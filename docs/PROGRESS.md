# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 0: design. Done.** Read README, try-plugin, check and CLAUDE.md. Checked the brief against the Claude Code docs (v2.1.346). Wrote DESIGN.md and this file. No code yet; the manifests are not renamed yet.

**Next, block 1: skeleton.** Rename to `nsit` in both manifests; `hooks/hooks.json`; `bin/nsit` and the package; store, replay, `redact()`; `nsit remember` and `list`; pytest on Python 3.15; `./check` passes.

## Decisions

- Name `nsit`; skills are `/nsit:remember`, `/nsit:why`, `/nsit:forget`, `/nsit:audit`.
- One stdlib Python 3.15 CLI; every hook runs `nsit hook`, which fails open and exits 0.
- `.claude/nsit/events.jsonl` (append-only `add`/`set`, replayed) is the source of truth. The CLAUDE.md block, `nsit-<area>.md` rules and RECORDS.md are generated from it.
- No model calls and no network calls by the plugin; the main Claude session writes the records.
- Guards go remind → bump → block, one level per break; `nsit allow <id>` needs the person's consent.
- Tests: pytest, plus harness/ running `claude -p` under try-plugin's conditions, 3 tries, a no-plugin arm and a model judge.

## Differences from the design brief

From the docs (DESIGN.md section 17):
- Hooks run in exec form. Remind = no permission decision (`allow` would skip the person's prompt).
- Bare `nsit` counts as nsit's own call (`bin/` is on the Bash PATH).
- A new CLAUDE.md in an AGENTS.md-only repo starts with `@AGENTS.md`.
- The "saved" notice comes from PostToolUse on the CLI call. PostToolUse also covers Edit, Write and NotebookEdit.
- SessionStart also runs on `compact`; PreCompact answers with plain stdout.
- Cues come only from typed text: not pasted blocks, not automatic turns.
- The harness never uses `--bare`; `claude plugin eval` can't replace it (no project CLAUDE.md in its runs).

Filled in where the brief was silent or contradicted itself:
- Self-approval is pinned to this plugin's root. It also refuses `$`, `&`, `<`, newlines and leading `VAR=`, and never covers `allow`, `off`, `on`, or ending a guarded record.
- Before the first record, hook session state lives in the temp dir (keeps "nothing until the first record" true).
- Hand-written CLAUDE.md lines are changed only through Claude's Edit tool, so the person sees the diff.
- `merge=union` on events.jsonl; `flock` on every write.

## Open questions

1. `forget` vs append-only: the forgotten text, or a secret that slipped past `redact()`, stays in events.jsonl. Add `nsit forget --purge`, which rewrites the log without it?
2. `.env` values: `redact()` can't catch a value that matches no pattern (e.g. `DB_PASSWORD=hunter2`). Read `.env*` in memory only, never saved, to build a denylist? This breaks "never read .env*".
3. More than 30 global records: where does the overflow go?
4. `merged:<branch>` misses squash and rebase merges and never fetches. Accept that limit, or also treat "branch deleted after it was seen" as merged?
5. `.claude/nsit/OFF` is committed, so it turns nsit off for the whole team. Want a local off too?
6. Does a CLAUDE.md rebuilt at SessionStart reach the same session? Test this in harness/.
7. When Claude starts in a subdirectory, do `.claude/rules/` files at the repo root load? Test this in harness/.
8. Consent for `allow`, `off` and removing a guard: the person types `allow <id>` (or `nsit off`) in their own prompt. OK?
