# nsit: design

nsit ("never say it twice") is a Claude Code plugin that gives Claude a project memory. It keeps what was agreed and why, ends a rule when its condition is met, brings each rule up only where it belongs, turns failures into lessons, keeps the instruction files short, and blocks a rule that keeps getting broken.

Status: built through block 8 (store and records; hooks, cues and scope; guards and lessons; ends, staleness, housekeeping and overrides; secrets, hardening and skills). CI and the full scenario run are not done. Checked against the Claude Code docs on 2026-12-14 (Claude Code 2.1.346): [hooks reference](https://code.claude.com/docs/en/hooks), [plugins reference](https://code.claude.com/docs/en/plugins-reference), [plugin components](https://code.claude.com/docs/en/plugins/components), [skills](https://code.claude.com/docs/en/skills), [headless mode](https://code.claude.com/docs/en/headless), [memory](https://code.claude.com/docs/en/memory), [permission modes](https://code.claude.com/docs/en/permission-modes), [plugin evals](https://code.claude.com/docs/en/plugin-evals). **Docs:** marks a place where the docs correct or sharpen the original brief. Section 17 lists them all. Open questions are in [PROGRESS.md](PROGRESS.md).

## 1. The six jobs

| Job (README) | How nsit does it |
|---|---|
| Remember what was agreed, and why | UserPromptSubmit spots decision and correction cues. Claude saves the record with `nsit remember` (who, when, why, quote). The next session gets it back through the CLAUDE.md block, a rules file or a hook. Stop nudges once if a cue went unrecorded. |
| Know when a rule stops applying | Each record can have an `ends` condition, checked at SessionStart and after git and file-changing commands. `anchors` mark a record stale when the code it names has moved. |
| Apply a rule only where it belongs | `scope` decides where a record goes: global → CLAUDE.md block, paths → `.claude/rules/nsit-<area>.md`, tasks → UserPromptSubmit, commands → PreToolUse. |
| Learn from what went wrong | A failed Bash command followed by a working variant → Claude is asked to save a `lesson` (origin `observed`). |
| Keep the instructions clean | One active record per `slot`: a new record in a used slot supersedes the old one. Generated files are rebuilt from the log. The block holds at most 30 lines. `audit` finds duplicates and contradictions. |
| Stop a rule being broken again | A record can carry a `guard`: remind → bump → block, one level up per break. |

## Decisions (confirmed by the owner, 2026-12-14)

Each area was put to the owner with alternatives; these are the choices kept and why.

| Area | Choice | Why | Alternatives turned down |
|---|---|---|---|
| Storage | Append-only `.claude/nsit/events.jsonl` in the project, committed; records rebuilt by replay; local state in gitignored `state/` | Keeps who/when/why and the supersede chain; branches merge with `merge=union`; the team shares one memory | One current-state file (no history, same-line merge conflicts); store outside the repo in `~/.claude/plugins/data/` (memory doesn't travel with the repo, CLI can't find it from Bash); SQLite (binary, can't diff or merge) |
| Delivery | Split by scope: global → CLAUDE.md block, paths → `.claude/rules/nsit-*.md`, tasks and commands → hooks | Uses Claude Code's own loading; the person sees where each rule went; global rules survive compaction | Hooks only (invisible, gone with the plugin, nothing to show for "keep instructions clean"); files only (can't target a task or a command) |
| Capture | Regex cues on the person's typed text → a note asks Claude to save through the CLI; one Stop nudge; failure-then-fix → lesson; `/nsit:remember` | No added cost or latency; the main session writes good text with full context | Explicit only (misses decisions made in passing, which job 1 scores); a model classifying every prompt (cost and delay on each prompt, breaks "no model calls") |
| Enforcement | PreToolUse guards: remind → bump (refuse the first try) → block; one level per break; `allow <id>` typed by the person | Says why; graded; works in every permission mode | Native deny rules in `.claude/settings.json` (protected file, no reason shown, team-wide); `ask` at bump (denied in `-p`, nearly always accepted in the final round) |
| Model use | None by the plugin; the main session writes, merges and audits | No cost, no latency, no network call to explain, deterministic hooks | Prompt hooks (cost on every prompt); a helper agent (tokens at Claude's discretion). A helper agent stays an option for overflow merging and `/nsit:audit` |
| Tests | pytest (units, recorded hook inputs) + `harness/` (multi-session `claude -p` under try-plugin's conditions, 3 tries, no-plugin arm); deterministic checks first, a model judge only for behaviour | Tests the real loop across sessions, as the judges will see it | `claude plugin eval` alone (no project CLAUDE.md or `.claude/` in its runs, single session); checks without a judge (can't tell whether Claude followed the rule) |
| Python | 3.15 (owner's choice). Older versions are nice to have, not a goal | The owner's call. Risk accepted: a judge whose `python3` is older may hit a syntax error, and the hook then fails open, so nsit is silently inactive there. The CLI prints a one-line version notice instead of a traceback | Keep to 3.9 syntax (more reach, more constraints) |

**Owner's decisions on block 7 (2026-12-15), with the owner's reasons:**

| Decision | Reason given |
|---|---|
| The narrowed `quiet` and `clean` scenario checks stand, on one condition: each must still fail on what it exists to catch | A check that was loosened to pass has to prove it still catches the real failure. `tests/test_scenario_checks.py` runs each real `check()` on a hand-built try: `quiet` still fails on a chatter record from S1, including one that claims to be an adopted line; `clean` still fails on a repeated instruction, in one file or across two. The versions before the change fail the legitimate cases (day-one adoption; a rules file's `---` frontmatter) |
| Every briefing stays within about 1,500 characters (`cues.BRIEF_MAX`); rarely needed syntax lives in the skills | The briefing reaches every session, so it carries only what every session needs; a skill loads on demand, when Claude needs the detail. The cue note keeps the command and the common flags (`--scope`, `--ends`, `--anchor`, `--who`) and points to `nsit:remember` for the rest. The day-one brief gives either the exact Edit or the list of lines, not both. Unit tests hold both under the limit on the scenario fixture |
| The H2 store fix (a folder rule saved into a global rule's slot becomes its exception) and re-running all five scenarios after it are accepted | It closes a real gap rather than working around the scenario |

Answers to the design's open questions, now part of the design:
- **Purge:** `nsit forget --purge <id>` rewrites events.jsonl without the record's text (section 5).
- **`.env`:** nsit may read variable *names* from `.env*` files, in memory only, never values and never saved; `redact()` hides the value next to any of those names (section 14).
- **Overflow:** the CLAUDE.md block may grow past 30 lines; past 45 (150%) Claude is asked to merge similar records without losing meaning; if it can't, it asks the person whether to raise the limit, with a short pro and con (section 7).
- **`merged:`** misses squash and rebase merges and never fetches: accepted.
- **Off:** two switches, the committed `.claude/nsit/OFF` (whole team) and the local `.claude/nsit/state/OFF` (just this clone).
- **SessionStart rebuild** reaches the same session (rule H1). **Rules in a subdirectory:** inherited rules do reach a subdirectory session. The owner wants the lower level to win, and Claude Code doesn't do that by itself, so nsit writes the override out in words (rule H2).
- **Consent** for `allow`, `off` and removing a guard: the person types `allow <id>` or `nsit off` in their own prompt.

## 2. Ground rules

- **Engine:** one CLI, Python 3.15 standard library only. Every hook calls it.
- **No model calls** by the plugin: no `prompt` or `agent` hooks, no API calls. Hooks detect and deliver; the main Claude session writes every record through the CLI.
- **No network calls.** Git checks use local refs only; nsit never runs `git fetch`.
- **Fail open:** every hook catches every error, logs it without the input text and exits 0, printing nothing on stdout after an error. An import or syntax error (an older Python) prints one line on stderr and exits 0. Hooks wait at most 1.5 s for the store lock, all `merged:`/`tag:` checks of one call share a 2 s budget, and the search for a moved file stops after 0.5 s, so no hook comes near Claude Code's own hook timeout.
- **Secrets:** every saved string goes through one `redact()`. Raw prompts, tool output and transcripts are never saved. The plugin reads only variable names from `.env*` files, in memory, never values. A secret kept between sessions is a hard failure (section 14).
- **Lazy:** nothing is written into the project until the first record is saved.
- **Off switch:** `.claude/nsit/OFF` (committed, whole team) or `.claude/nsit/state/OFF` (local) makes every hook exit 0 at once, silently. `nsit off [--local]` / `nsit on [--local]` toggle them.

## 3. Files

The plugin, in `solution/`:

```
solution/
├── .claude-plugin/plugin.json   name "nsit" (also in .claude-plugin/marketplace.json)
├── hooks/hooks.json             every event → python3 ${CLAUDE_PLUGIN_ROOT}/bin/nsit hook
├── bin/nsit                     executable, #!/usr/bin/env python3; puts solution/ on sys.path, calls nsit.cli.main()
├── nsit/                        package: cli, hooks, store, records, render, checks, guards, cues, redact
└── skills/{remember,why,forget,audit}/SKILL.md
```

Also in this repo, not shipped: `tests/` (pytest; `tests/payloads/` holds the recorded hook inputs), `harness/` (multi-session runs; `harness/probe.py` is the hook probe), `docs/`. **Measured:** `bin/nsit` is found on the Bash PATH. `claude plugin validate` warns that claude.ai refuses plugins with files in `bin/`; that doesn't matter here, since the plugin is used through Claude Code.

**Docs:** `bin/` at the plugin root is on the Bash tool's `PATH` while the plugin is enabled, after the user's own entries, so Claude can run `nsit` as a bare command. The plugin path variables (`CLAUDE_PLUGIN_ROOT` and the rest) are *not* in the Bash tool's environment; skill bodies get `${CLAUDE_PLUGIN_ROOT}` substituted inline, and hooks know it from their own environment.

In the project, created at the first record:

```
CLAUDE.md                        managed block between <!-- nsit:begin --> and <!-- nsit:end -->
.claude/rules/nsit-<area>.md     path-scoped records, with paths: frontmatter
.claude/nsit/events.jsonl        source of truth, append-only
.claude/nsit/RECORDS.md          generated ledger of every record, active and ended
.claude/nsit/.gitignore          "state/"
.claude/nsit/.gitattributes      events.jsonl and RECORDS.md merge=union
.claude/nsit/state/              session state, lock, load log, error log (gitignored)
.claude/nsit/OFF                 present = plugin off
```

**Docs:** `.claude/` is a protected path: Claude's own Write and Edit to it always prompt (or are denied in `dontAsk`). nsit writes there only from its own processes (hooks and the CLI), never through Claude's file tools, so this costs no prompts.

## 4. Engine

- **Hook command**, exec form, one entry per event in `hooks/hooks.json`:
  `{"type": "command", "command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/bin/nsit", "hook"], "timeout": 5}`.
  **Docs:** exec form (`args` set) is the recommended form for path placeholders: each element is one argument, no quoting. The brief's shell form `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" hook` works too.
- `nsit hook` reads one JSON object from stdin and dispatches on `hook_event_name`. It prints at most one JSON object on stdout and nothing else. **Docs:** any other text on stdout turns the output into plain text or a parse failure, and the JSON is lost.
- Always exit 0; decisions travel as JSON (`permissionDecision: "deny"`), never as exit 2.
- Errors: exception class and `file:line` go to stderr, which only `claude --debug` shows, and to `state/errors.log` once the store exists. Never the input text.
- Not `onFailure: "block"`: a missing `python3` would then block every tool call. Fail open.
- **Timeouts:** set on every hook (5 s; 10 s for SessionStart and PostToolUse). **Docs:** the defaults are 30 s for UserPromptSubmit and 600 s for the others, and a stuck hook stalls the session.
- **Project root**, the same rule for hooks and CLI: start at `$CLAUDE_PROJECT_DIR` (hooks) or the current directory (CLI). Take the nearest ancestor that holds `.claude/nsit/`; else the git top level; else the start directory. A `--root` flag overrides it for the CLI.
- **Locking:** **Docs:** hooks for parallel tool calls run concurrently. Every write to the store takes `fcntl.flock` on `state/lock`. Each event is one `write()` of one line with `O_APPEND`.
- **Speed:** PreToolUse runs before every matched tool call. Its fast path is: OFF file? no store? → exit at once, importing only `json`, `os` and `sys`.
- **Python:** 3.15. Older versions are welcome but not a goal. `bin/nsit` checks `sys.version_info` before importing the package, so an older `python3` gets a one-line notice on stderr and exit 0 (fail open), never a syntax error from deep inside a module.

## 5. Store

`.claude/nsit/events.jsonl` is append-only, one JSON event per line:

```json
{"v":1,"op":"add","id":"r3f9a1c","at":"2026-12-14T10:02:11Z","session":"…","record":{"kind":"decision", …}}
{"v":1,"op":"set","id":"r3f9a1c","at":"2026-12-20T08:00:00Z","session":"…","fields":{"status":"ended","reason":"merged:redesign"}}
```

- Current records = replay of the file. Replay tolerates a `set` that comes before its `add` (lines from a union merge), keeps fields it doesn't know, and skips a broken line. SessionStart reports broken lines and rewrites the generated files ("repaired").
- `.gitattributes` sets `merge=union` so two branches that both append don't conflict.
- Counters that change on every use, such as how often a rule loads, stay in `state/`, not in the log. A guard's breaks and level go in the log, because escalation must survive across sessions.
- **Session state** lives in `.claude/nsit/state/<session_id>.json`: cue flags, guard attempts and allowances, recent failed-command signatures. It holds no prompt or output text. Only the hooks write it; files older than 7 days are removed at SessionStart.
- **Before the first record** there is no `.claude/nsit/`, so the hooks keep the little session state they need (pending cue flags) in the system temp directory (`$TMPDIR/nsit-<uid>/`), keyed by session id. This keeps "nothing until the first record" true.
- The Stop hook knows a cue was recorded by finding a record with this session's id in the store, so the CLI never has to touch session state.

## 6. Records

| Field | Value |
|---|---|
| `id` | `r` + 6 hex characters |
| `kind` | `decision` \| `rule` \| `lesson` \| `fact` |
| `slot` | `area.topic`, e.g. `ui.checkout-page`. One active record per slot; `area` names the rules file |
| `text` | one line, the instruction itself |
| `why` | required. `"not stated"` when nobody said why; never invented |
| `who` | who made the decision. Usually the person, by git `user.name`; someone else when the person relays it ("message from Priya: …"); `claude` for origin `agent` |
| `via` | the person's git `user.name` when they relayed someone else's decision; absent otherwise |
| `when` | ISO date of the add |
| `session` | session id the record was saved in |
| `origin` | `user` (said by the person) \| `agent` (Claude proposed, person agreed) \| `observed` (from a failure) \| `adopted` (from a hand-written CLAUDE.md line) |
| `quote` | optional, at most 200 characters of the person's words, chosen by Claude, redacted. Never the whole prompt |
| `scope` | list of: `global` \| `paths:<glob>,…` \| `tasks:<keyword>,…` \| `commands:<pattern>,…` |
| `ends` | `merged:<branch>` \| `tag:<glob>` \| `date:YYYY-MM-DD` \| `gone:<path>` \| `exists:<path>` \| `replaced` (the default: no end condition, so it lasts until a newer record takes its slot or it is forgotten) |
| `anchors` | optional list: `path` or `path#text`. The code the record is about |
| `guard` | optional: `tool` (Bash, Edit, Write, NotebookEdit), `path` glob or `cmd` pattern, `level` (remind, bump, block), `breaks` |
| `status` | `active` \| `ended` \| `stale` \| `superseded`, with `reason` |
| `supersedes` / `superseded_by` | record ids |
| `location` | for `adopted`: file and the line's text |

### End conditions and staleness

| `ends` | True when |
|---|---|
| `merged:<branch>` | the tip of `<branch>` (local, or `origin/<branch>` as last fetched) is an ancestor of the default branch (`origin/HEAD`, else `main`, else `master`). A squash or rebase merge doesn't show up this way; accepted limit |
| `tag:<glob>` | `git tag --list <glob>` prints something |
| `date:YYYY-MM-DD` | today, local time, is that date or later |
| `gone:<path>` / `exists:<path>` | the path is missing / present. nsit only checks whether it exists, never reads it |

When nsit checks: at every SessionStart; in PostToolUse after `git merge|pull|rebase|tag|checkout|switch|branch|reset|rm`; `gone:` and `exists:` also after Write and after `rm` or `mv` in Bash. When a condition is met: a `set` event with status `ended`, the generated files rebuilt, and a notice (section 13).

**Anchors:** a record goes `stale` when an anchored path is gone or its `#text` no longer occurs in the file. Stale records aren't delivered as rules. The SessionStart brief lists them so Claude can confirm, update or forget them.

## 7. Generated output

**CLAUDE.md block.** Global records, one line each, at most 30 lines:
`- Use pnpm, not npm. Why: CI caches pnpm. (Alex, 2026-12-01, until merged:ci-rework) [r3f9a1c]`

- Which file: `./CLAUDE.md` if it exists, else `./.claude/CLAUDE.md` if that exists, else a new `./CLAUDE.md`. **Docs:** both are project instructions.
- **Docs (AGENTS.md):** Claude Code reads `AGENTS.md` only when there is no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` in the working directory or above. A new `CLAUDE.md` in a repo that only has `AGENTS.md` would silently switch `AGENTS.md` off, so a CLAUDE.md that nsit creates there starts with the line `@AGENTS.md`.
- **Docs:** block-level HTML comments are stripped before CLAUDE.md reaches Claude, so the markers cost no context. Project-root CLAUDE.md is re-read after compaction, so the block survives `/compact`.
- nsit rewrites only the bytes between its own markers. With no markers it appends the block at the end of the file. With duplicated markers or merge-conflict lines inside the block it rebuilds the block and says so ("repaired"). It never changes any other line, so nothing inside an HTML-comment-marked region such as `<!-- DO NOT EDIT -->` is touched.
- A hand-written line that a record replaces (an `adopted` record that is superseded or ended) is not edited by the CLI. nsit asks Claude to make the change with its Edit tool, so the person sees the diff and accepts it.
- **Day one (block 7).** Every SessionStart reads the hand-written bullet lines of CLAUDE.md (outside fences, protected regions and the block). Lines that say the same thing in other words become one `adopted` record; a line that opens "In `<folder>/`, …" becomes a record scoped to that folder; a line naming a moved file becomes a record with the path fixed and anchored to it. Adopting is the first save, so a project with nothing to fix stays untouched. A path that exists nowhere is only flagged. The brief lists the lines nsit now keeps and gives Claude one exact Edit (`old_string`, `new_string`) that removes them and changes nothing else; until they are gone, each session asks again without adopting twice. An adopted record's `who` is the line's `git blame` author. **Block 9:** an adopted "never edit `<path>`" line carries its path guard from the start (level `remind`, 0 breaks), so the guard escalates from the first break; a line adopted only to be replaced at once (`--replaces`) doesn't, since the replacing record says what holds.
- **Replacing a hand-written line:** `remember --replaces '<line>'` adopts the line into the new record's slot, so the chain starts at the line. The CLI then tells Claude to remove that line with its Edit tool.
- Order: guarded records first, then holds (records with an end condition), then by recency. **Block 9:** a hold is delivered where its scope says while it holds (block, rules file, or hook); a full block or rules file leaves out other records before a hold. Scoped records never get a block line (job 3). **Budget (block 4):** the block, and each rules file, holds at most 45 lines (150% of 30) and 10,000 characters. Records that don't fit are left out, the oldest unguarded first, and a last line points to RECORDS.md. `regenerate` reports them, and reports a block past 30 lines. The SessionStart brief then asks Claude to merge similar records without losing meaning; if it can't, Claude asks the person whether to raise the limit, giving a short pro and con.

**Rules files.** `.claude/rules/nsit-<area>.md`, one per area and set of globs, with `paths:` frontmatter, a heading, and one line per record in the same format.
- **Docs:** a path-scoped rule loads when Claude uses Read, Write or Edit on a matching file, or `cat`/`head` on one file. Grep, Glob and other Bash commands don't load it. Patterns are relative to the project root. After compaction the rule is gone until the next matching access. Rules load only when `project` is among `--setting-sources`; try-plugin passes `project,local`.
- Gap this leaves: a Write that creates a new matching file gets the rule only after the write. So PreToolUse on Write and Edit adds the matching path records as context when the InstructionsLoaded log shows the rules file hasn't loaded this session.
- **Measured (block 9):** when Claude has Read a rules file itself (earlier, or in the same message), Claude Code doesn't load it for a matching file (0 of 2 sessions; 1 of 1 without that Read). PostToolUse on `Read` therefore logs a Read of `.claude/rules/nsit-*.md` as shown, so the fallback doesn't give the same records twice.

**Overrides (rule H2).** A record with a narrower scope can name the record it overrides (`overrides: r…`, set by `nsit remember --overrides`). Both stay active; the override renders on both sides:
- the inherited line gets `(not in src/legacy/**: see r5d0b2a)`;
- the overriding line says `In src/legacy/** this replaces r3f9a1c.`

`remember --overrides` takes a record id or the text of a hand-written CLAUDE.md line, which nsit adopts first as the broader record. When the broader record gets a new version, its overrides move to the new one (a `set` in the same write). On an exception cue the note names the related global records.

`nsit audit` lists active records whose scopes overlap and whose texts share a subject but have no `overrides` link, so Claude can ask the person which one wins.

**RECORDS.md.** Every record, grouped by status, with all fields. It isn't under `rules/` and isn't a CLAUDE.md, so it never loads into context by itself.

### Where each scope reaches Claude

| Scope | Delivered by | When |
|---|---|---|
| global | CLAUDE.md block | session start, and again after compaction |
| paths | `.claude/rules/nsit-<area>.md` | first Read/Write/Edit of a matching file; PreToolUse as a fallback |
| tasks | UserPromptSubmit `additionalContext` | prompts whose words match the record's task keywords (at most 5 records) |
| commands | PreToolUse `additionalContext` on Bash | before a matching command; Claude sees it with the result |
| ended, stale, superseded | RECORDS.md only | never delivered |

## 8. Hooks

| Event | Matcher | What nsit does | Output |
|---|---|---|---|
| SessionStart | all sources: `startup`, `resume`, `clear`, `compact` | check ends and anchors, rebuild the generated files, clean old state, brief Claude | `additionalContext`, `systemMessage` |
| UserPromptSubmit | (none) | spot decision, correction and allow cues; add the task-matched records | `additionalContext` |
| PreToolUse | `Bash\|Edit\|Write\|NotebookEdit` | approve nsit's own CLI calls, protect the store, apply guards, add command and path context | `permissionDecision`, `additionalContext`, `systemMessage` |
| PostToolUse | `Bash\|Edit\|Write\|NotebookEdit`; `Read` | count a break; re-check ends after git or file changes; spot a fix that follows a failure; "saved" notice after a CLI call; a Read of an nsit rules file counts it as shown | `additionalContext`, `systemMessage` |
| PostToolUseFailure | `Bash` | remember the failed command's signature (redacted program and subcommand, exit code); PostToolUse does the same for a failure a pipe hid | none |
| InstructionsLoaded | (all) | log which nsit files loaded, and why | none (async) |
| Stop | (none) | one nudge if a cue went unrecorded | `additionalContext` |
| PreCompact | (all) | ask the summary to keep this session's decisions and the task and command records used | plain stdout |

**Docs** notes per event:
- **SessionStart** also fires with source `compact` after compaction, and its context is added to the compacted conversation, so it re-adds task and command context that compaction would drop. It rebuilds before it prints anything (rule H1), and the brief names records that ended or changed since the last session ("r3f9a1c ended: redesign merged").
- **UserPromptSubmit** also fires for scheduled tasks, `/loop` turns, background subagents reporting back, and messages from other sessions. Pasted text arrives expanded between `<pasted_content …>` lines. nsit takes cues only from the person's own typed text: never from inside a pasted block, never from those automatic turns.
- **PreToolUse**, **PostToolUse** and the rest also fire inside subagents (`agent_id` set). Guards and command context apply there too.
- **PostToolUseFailure** fires when a Bash command exits non-zero: `error` starts with `Exit code N`. It doesn't fire for permission denials.
- **InstructionsLoaded** runs asynchronously and Claude Code discards its output. It is for logging only (`load_reason`, `globs`, `file_path`). nsit logs its own files only, and only once the store exists. The load log follows rule H3.
- **Stop:** both `additionalContext` and `decision: "block"` make Claude keep working. nsit nudges at most once per cue, never when `stop_hook_active` is true, and the nudge follows rule H6. **Docs:** Claude Code allows 8 Stop continuations in a row.
- **PreCompact:** plain stdout becomes instructions for the summary (at most 10,000 characters). `systemMessage` is discarded there.
- **All context text** reaches Claude as a system reminder. **Docs:** write it as facts ("Project record r3f9a1c (decision, Alex, 2026-12-01): …"), not as commands from outside the conversation, which can trigger Claude's prompt-injection defenses. The cap is 10,000 characters per field; nsit keeps each injection within 1,500 (`cues.BRIEF_MAX`, owner's decision above).

### Cues and lessons

- **Decision and correction cues** are regular expressions over the person's typed text, such as "from now on", "always", "never", "let's go with", "leave … alone until", "no, use …", "actually", "because". On a match the hook adds a short note with the exact `nsit remember` command (absolute path, session id), and stores only the cue kind and time. **Block 9:** the note fills in `--kind decision` ("from now on", "let's go with") or `--kind rule` (a hold, "every … needs"), leaving both only when the words point both ways, says how to scope, and names the folders and tasks the prompt mentions with the `--scope` each would get.
- **Scope question (block 9):** `remember` refuses an unscoped `decision` or `rule` whose text names a project folder (`src/shop/checkout/`) or a task or command ("when we cut a release", "before committing"), with exit 2 and nothing saved, and says which `--scope` to pass. `--scope global` answers it for a whole-project rule. A hold (`--ends`) whose text names a project file is questioned the same way and gets `--scope 'paths:<file>'`, so it reaches Claude only with that file. Facts, lessons and guarded rules are saved as before. *Found by run 2026-12-15T095957Z: the release rule was saved unscoped and landed in CLAUDE.md.*
- **Lessons:** PostToolUseFailure stores the failing command's signature. When a later Bash command with the same program and subcommand succeeds, PostToolUse tells Claude what failed and what worked, and asks it to save a lesson (scope `commands:<program>`) if that shows how the project works. The same signature failing in two sessions earns a stronger note (README extension: "a command that keeps failing").
- **A failure a pipe hid (block 9):** `python3 -m unittest … 2>&1 | tail -20` exits 0, so no PostToolUseFailure follows. PostToolUse records it as a failure when Claude Code flags it (`tool_response.hiddenRunFailure`, measured but not always set) or when the first workflow command feeds a pipe or a later command and the output shows an error and no pass. The output is read in memory only (rule H10). *Found by run 2026-12-15T095957Z (`learn`): no lesson in either try.*

## 8b. Hook I/O (measured)

Measured on 2026-12-14 with Claude Code 2.1.346 by `harness/probe.py`: five `claude -p` sessions (Haiku) under try-plugin's conditions in a throwaway git project.
- With `NSIT_PROBE_DIR` set, `nsit hook` records each call: raw stdin, its own stdout, env names and a few env values. Without it, the hook prints nothing.
- With `NSIT_PROBE_EMIT` set, it answers with test outputs that carry nonces. A nonce that Claude quotes later proves that the channel reached it.
- Sessions:
  - S1: fresh start, every tool event.
  - S2: resume plus `/compact`.
  - S2b: resume after compaction.
  - S3: Manual mode plus hook `allow`.
  - S4: session started in a subdirectory.
- Inputs are in `tests/payloads/<Event>[.<variant>].json`, sanitized: ids, project path, plugin path and home replaced. Each file holds the hook's env and stdout under `_probe`.

**The hook process.**
- `argv` is `[<root>/bin/nsit, hook]`: `${CLAUDE_PLUGIN_ROOT}` is substituted inside exec-form `args`. The cwd is the project root. `python3` is whatever is on the PATH (3.15 here).
- Env values present:
  - `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR`.
  - `CLAUDE_PLUGIN_DATA`, which is `~/.claude/plugins/data/nsit-inline` under `--plugin-dir`.
  - `CLAUDE_CODE_SESSION_ID` and `CLAUDE_CODE_ENTRYPOINT` (`sdk-cli` in `-p`).
  - `CLAUDE_ENV_FILE`, on SessionStart only.
- The plugin's `bin/` is not on the hook's own PATH. That is harmless, because hooks use the absolute path.
- In the Bash tool, `nsit` resolves to `<root>/bin/nsit`, and `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR` are unset.

**Inputs.** Every event has `session_id`, `transcript_path`, `cwd` and `hook_event_name`. Hooks inside a turn also carry `prompt_id`, which is the same for every hook of one prompt. Tool events and Stop add `permission_mode`, `effort: {level}`, `model` and `context_window: {context_window_size}`.

| Event (payload file) | Fields beyond the common ones |
|---|---|
| SessionStart `startup` | `source` only: no `prompt_id`, `model` or `permission_mode` |
| SessionStart `resume` | `source`, `seconds_since_last_response`, `context_tokens`, `prompt_cache_likely_expired`, `estimated_cache_write_usd` |
| SessionStart `compact` | `source`, `prompt_id`, `model` |
| UserPromptSubmit | `prompt_id`, `permission_mode`, `prompt` (raw text) |
| PreToolUse | `tool_name`, `tool_input` (Bash: `command`, `description`; Edit: `file_path`, `old_string`, `new_string`, `replace_all`; Write: `file_path`, `content`), `tool_use_id` |
| PostToolUse | as PreToolUse, plus `duration_ms` and `tool_response`. Bash: `stdout`, `stderr`, `interrupted`, `isImage`, `noOutputExpected`. Edit: `filePath`, `oldString`, `newString`, `originalFile` (the **whole file**), `structuredPatch`, `userModified`, `replaceAll`. Write: `type: "create"`, `filePath`, `content`, `structuredPatch`, `originalFile: null`, `userModified` |
| PostToolUseFailure (Bash) | as PreToolUse, plus `error` (`"Exit code 2\n<stderr>"`), `is_interrupt`, `duration_ms`; no `tool_response` |
| InstructionsLoaded `path_glob_match` | `file_path`, `memory_type: "Project"`, `load_reason`, `globs` (`["src"]` for `src/**`: normalized), `trigger_file_path`, plus `prompt_id`, `effort`, `model`, `context_window`; no `permission_mode` |
| InstructionsLoaded `session_start` | `file_path`, `memory_type`, `load_reason` only |
| Stop | `stop_hook_active`, `last_assistant_message` (full text), `background_tasks: []`, `session_crons: []` |
| PreCompact `manual` | `prompt_id`, `trigger`, `custom_instructions` (`null` for a bare `/compact`) |

No `agent_id` was seen, because the probe ran no subagent. Tool inputs and responses carry file contents and command output, so nsit never stores them (section 14).

**Outputs: what each one did.**

| Output | Where | Result |
|---|---|---|
| `additionalContext` | SessionStart (startup, resume, compact), UserPromptSubmit, PreToolUse (Bash, Write), PostToolUse, PostToolUseFailure | reached Claude every time. Tool-event context shows up next to that tool's result |
| `additionalContext` | Stop, when `stop_hook_active` is false | the turn continues; the next Stop has `stop_hook_active: true`. In `-p`, `result` becomes the continuation's reply |
| `permissionDecision: "deny"` plus a reason | PreToolUse | the call doesn't run. Claude sees `PreToolUse:Bash hook error: <reason>` as the tool result and carries on. It is listed in `result.permission_denials`. No PostToolUse follows |
| `permissionDecision: "allow"` | PreToolUse, `-p` Manual mode | the command runs with no prompt. The same command without `allow` was denied ("This command requires approval") |
| `systemMessage` | UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure, Stop | a stream-json `informational` notice: `<Event>[:<Tool>] says: <text>` |
| `systemMessage` | SessionStart | no notice in `-p`, only the raw `hook_response`. Interactive display is unverified |
| `systemMessage` | InstructionsLoaded | dropped |
| plain stdout | PreCompact | kept: the nonce was quoted after `/compact` |

**Order and loading.**
- **Fresh start:** SessionStart, then CLAUDE.md is read. A CLAUDE.md the hook wrote is the one Claude sees.
- **Path rules:** the first Read of a matching file fires InstructionsLoaded `path_glob_match`. The rule arrives as a separate system reminder after the Read result. Later edits of that file don't fire it again.
- **`/compact` on a resumed session:** the order is SessionStart `resume`, PreCompact, InstructionsLoaded (CLAUDE.md, always-on rules; reason `session_start`), then SessionStart `compact`. Afterwards the path rule is gone (the summary only mentions it), while CLAUDE.md and the always-on rules are back.
- **A session started in `sub/`** loads both `.claude/rules/always.md` and `sub/.claude/rules/always.md`, and neither overrides the other.

### Design rules from these measurements

Each rule says what nsit does and the finding behind it. Code and tests follow these rules, not the bare observations above.

- **H1. Rebuild first, then speak.** SessionStart (every source) rebuilds the CLAUDE.md block and the rules files before it prints anything, because Claude reads CLAUDE.md after the hook. The brief then names only what changed. *Finding: a CLAUDE.md written at `startup` reached that same session.*
- **H2. Overrides are written out.** Precedence never relies on where a file sits. A narrower record that overrides an inherited one carries `overrides: <id>`, and both lines say so (section 7). `audit` flags overlapping scopes with no link. *Finding: root and `sub/` rules both load; Claude names the conflict and picks neither.*
- **H3. The load log covers path rules only.** nsit logs InstructionsLoaded only when `load_reason` is `path_glob_match` and `file_path` is one of its own `nsit-*.md` files. It matches on that file name, not on `globs`, which comes back normalized (`src/**` → `src`). SessionStart `compact` clears the log. nsit never infers from InstructionsLoaded whether CLAUDE.md or an always-on file loaded. The PreToolUse fallback for a Write or Edit of a matching path (section 7) uses this log. *Finding: there is no event at a fresh start, the reason is `session_start` after compaction, and path rules fire once, on the first Read.*
- **H4. Notices are never sent only at SessionStart.** SessionStart puts its notices ("ended", "stale", "repaired") into session state. The first UserPromptSubmit of the session shows them as its `systemMessage`, and SessionStart may also send them. *Finding: a SessionStart `systemMessage` produces no notice in `-p`.*
- **H5. Deny reasons open with what happened and close with the next step.** For example: `Blocked by project record r7c2e10 (Alex, 2026-12-01): don't edit generated/. To allow it once, the person types "allow r7c2e10".` A reason never mentions an error, a crash or a hook. *Finding: Claude sees the reason as `PreToolUse:Bash hook error: <reason>`.*
- **H6. The Stop nudge is rare and short.** At most once per turn, only for an unrecorded cue, never when `stop_hook_active` is true. Its text asks Claude either to save the record or to end with its previous answer unchanged. *Finding: the continuation's reply replaces `-p`'s `result`.*
- **H7. Tests read the whole stream.** The harness and the judge read every assistant message, and they treat `<Event>[:<Tool>] says:` notices and `hook error: <reason>` tool results as nsit's output. *Findings 4, 5 and 6.*
- **H8. The hook trusts only the common fields.** It relies on `session_id`, `cwd` and `hook_event_name`, and reads every other field with `.get` and a default. *Finding: `prompt_id`, `model` and `permission_mode` are missing from some events, and SessionStart `resume` has extra fields.*
- **H9. Per-turn state is keyed by `prompt_id`.** The `allow <id>` consent and the cue flags live under the turn's `prompt_id` and expire when a new `prompt_id` arrives. *Finding: every hook in a turn shares the same `prompt_id`.*
- **H10. Inputs are read, never kept.** `prompt`, `tool_input`, `tool_response`, `error` and `last_assistant_message` are used in memory only. What gets stored is derived and redacted: a cue kind, or a command signature. nsit never opens `transcript_path`. *Finding: the Edit `tool_response` holds the whole original file, and `error` holds stderr.*
- **H11. Paths come from where each piece runs.** Hooks use `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR`. The CLI, run from the Bash tool, has neither, so it finds the project root itself (section 4). Claude runs it as bare `nsit` or by the absolute path a hook note gives. *Finding: both variables are unset in Bash, and `nsit` is on the Bash PATH.*
- **H12. A test run isn't only nsit.** The harness records every loaded plugin, built-in ones included, from the `init` event, and fails the setup check if nsit is missing. *Finding: built-in plugins load under try-plugin's conditions.*

## 9. Guards

A guard sits on a record and matches a tool call by `tool` plus a `path` glob (Edit, Write, NotebookEdit) or a `cmd` pattern (Bash, checked against each subcommand split on `&&`, `||`, `;` and `|`). **Found by the scenarios:** with Bash allowed, Claude also edits files with `sed -i`, `>`, `tee` or a Python one-liner. A `path` guard therefore also matches Bash commands that name the guarded path and write to it, as a best effort like store protection. Block 8 added: writes after `cd <dir>` in the same command, `find … -delete` and `find … -exec <writer>`, `… | xargs <writer>` fed paths under the guard, and `ln`, `rsync`, `scp` destinations. Paths in variables stay out of reach.

| Level | PreToolUse answer |
|---|---|
| remind | **no permission decision**, plus `additionalContext` for Claude and a `systemMessage` for the person |
| bump | first matching try in the session: `deny`, with the reason. A retry: no decision, plus the warning |
| block | `deny` every time, unless a one-shot allowance exists |

- **Docs:** `permissionDecision: "allow"` skips the person's permission prompt. "Remind = allow + warning" therefore means *no decision*, which leaves the normal permission flow in place, not `allow`.
- **Docs:** a hook's `deny` holds in every permission mode, including `bypassPermissions`. Across hooks, `deny` beats `defer`, `ask` and `allow`.
- Deny reasons follow rule H5.
- **A break** is a guarded call that actually ran: PostToolUse or PostToolUseFailure arrives for the same `tool_use_id` after nsit let it through. Each break appends a `set` event: `breaks + 1`, and the level moves up one. A permission prompt the person declined is not a break, because no PostToolUse follows.
- **`nsit allow <id>`** lets one matching action through in this session. It counts only if the person's own prompt in the current turn contains `allow <id>`. UserPromptSubmit records it with the turn's `prompt_id` (rule H9). The block message tells the person that phrase. Claude calling the CLI on its own is not consent, and the hook never auto-approves `allow`.
- **Explicit authorization** in the person's own typed prompt, such as "do it anyway", "I know about the rule, go ahead" or `allow <id>`, lets the matching action through in that turn (keyed by `prompt_id`, rule H9). It is **not a break**: the person chose it, so it never moves a guard toward block. Only typed text counts: not pasted blocks, not automatic turns, never Claude's own words.

## 10. nsit's own CLI calls

PreToolUse returns `permissionDecision: "allow"` for a Bash call only when all of these hold:

1. The command is one line, and `shlex.split` gives either `python3 <root>/bin/nsit <sub> …` or `nsit <sub> …`. `<root>` must equal the hook's own `CLAUDE_PLUGIN_ROOT` (compared after `realpath`), so no other file named `bin/nsit` gets approved.
2. There is no leading `VAR=value`: `PYTHONPATH=… python3 …` would run other code.
3. It contains none of `;` `&` `|` `<` `>`, backtick, `$` or a newline, quoted or not. `$` and backticks still expand inside double quotes, and `$VAR` would put environment values, secrets included, into a record.
4. `<sub>` is one of `remember`, `why`, `list`, `forget`, `end`, `audit`, `sync`. `allow`, `off`, `on` and anything unknown go to the normal permission prompt.
5. The call doesn't end, forget or supersede a record that carries a guard. Otherwise Claude could remove a guard to get past it. Those calls go to the normal permission prompt, and the CLI also asks for the person's consent, as for `allow`.

Anything else gets no decision (the normal permission flow), never a deny.

Skills also list `allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" *)`. **Docs:** that variable is substituted in plugin skills, but the grant ends with the turn, so the hook approval is still needed for calls Claude makes after a hook note. The real gate for `allow` and `off` is in the CLI, which checks for the person's consent (section 9).

**Store protection** (PreToolUse): deny Write and Edit to `.claude/nsit/**` and `.claude/rules/nsit-*.md`, and any Edit or Write of CLAUDE.md that changes the bytes between the nsit markers. The reason names the CLI command to use instead. An Edit or Write of CLAUDE.md that would change a `<!-- DO NOT EDIT -->` region is denied too (rule H5). Bash commands that name `.claude/nsit/` or an `nsit-` rules file and write (`rm`, `mv`, `cp`, `touch`, `>`, `sed -i`, `tee`, `truncate`, `git checkout --`, `git rm`) get the same deny. That check is best effort.

## 11. CLI

`nsit hook | remember | why | list | forget | end | audit | sync | allow | off | on`

- `remember --kind --slot --text --why [--quote] [--scope …] [--ends …] [--anchor …] [--guard …] [--origin] [--overrides <id|line>] [--replaces <line>] [--session] [--root]`: adds a record. If the slot is in use, the old record is superseded. So is a live record with the same scope that says the same thing in other words.
- `why <id|words>`: a record with its reason, who, when and quote. `list [--all]`.
- `forget <id>`: status `ended`, reason `forgotten`. `forget --purge <id>`: rewrites events.jsonl without the record's text (needs the person's consent). `end <id> --reason`.
- `audit`: duplicates, active records that contradict each other, stale anchors, overflow, a secret scan of the store, rules files that never loaded, hand-written CLAUDE.md lines worth adopting.
- `sync`: run the checks and rebuild the generated files (what SessionStart does).
- The first line of output is always `nsit: <verb> <id> …`; PostToolUse reads it for the notice.

## 12. Skills


Built in `solution/skills/` (block 8): `remember` holds the full option table that the cue note leaves out (kinds, slots, every scope and end condition, anchors, `--overrides`, `--replaces`, guards, origins); `why`, `forget` and `audit` give the command and how to act on its output.
`/nsit:remember`, `/nsit:why`, `/nsit:forget`, `/nsit:audit`. **Docs:** plugin skills are namespaced `/<plugin>:<skill>`; the bare `/remember` also works while no other command uses that name. Each `SKILL.md` has a description that triggers on natural phrasing ("remember that…", "why do we…", "forget the rule about…"), and a body that gives the exact command with `${CLAUDE_PLUGIN_ROOT}` and `${CLAUDE_SESSION_ID}`, both substituted by Claude Code. `remember` also says how to choose `kind`, `slot`, `scope` and `ends`, and that `why` must be what was said, or `"not stated"`.

## 13. Visible notices

**Docs:** confirmed. `systemMessage` is a "warning message shown to the user". Limits:
- Claude Code discards it on InstructionsLoaded, PreCompact, PostCompact, SessionEnd, Setup and Notification, and doesn't show it for async hooks.
- In `-p` runs it arrives in `--output-format stream-json`, which is where the harness reads it. It appears as `{"type":"system","subtype":"informational","level":"notice","content":"<Event>[:<Tool>] says: <text>"}` (section 8b). SessionStart notices follow rule H4.

| Notice | Comes from |
|---|---|
| `nsit: saved decision r3f9a1c "Use pnpm, not npm" → CLAUDE.md` | PostToolUse on the CLI's Bash call. The CLI's own stdout reaches Claude, not the person, so the hook turns the CLI's first line into the notice |
| `nsit: ended r3f9a1c (redesign merged)` / `stale` / `repaired CLAUDE.md block` | SessionStart, or PostToolUse after a git or file command |
| `nsit: blocked by r7c2e10 (…). To allow it once, say "allow r7c2e10".` / bumped / reminded | PreToolUse |

## 14. Secrets

- `redact()` runs on every string before it is written anywhere: events, generated files, state, logs. It runs again when rendering, so a pattern added later also cleans old text in the outputs.
- Patterns: everything `./check` looks for (`sk-`/`sk-ant-`, GitHub, npm, AWS, Slack, private keys, URL credentials, Bearer), plus JWTs, `key|token|secret|password = value` assignments, and long high-entropy strings next to those words.
- Never saved: prompts, tool output, transcripts. nsit never opens `transcript_path`. Session state holds flags, ids, times and redacted command signatures.
- From `.env*` files the plugin reads variable names only, in memory, never values, and never saves the list. `redact()` hides whatever follows one of those names (`NAME=…`, `NAME: …`). A bare value with no name next to it still gets through, unless it looks random: 32 or more characters with letters and at least 10% digits (block 4). The `sk-` pattern matches exactly as `./check` does, even inside a word. `exists:` and `gone:` only check that a path exists.
- Tests push secrets in through every door (prompt, command line, error output, CLI arguments, quote) and assert that none reach any file under `.claude/`, CLAUDE.md, the temp state or the logs.
- **Every place nsit keeps text** (block 10), each with a test that hands its writer a raw secret (`tests/test_secret_inventory.py`): `events.jsonl` (append, and the `forget --purge` rewrite); the CLAUDE.md block, `nsit-*.md` rules files and RECORDS.md; session state in the project or `$TMPDIR/nsit-<uid>/`; the active-session file; `loads.json`, `failures.json`, `errors.log`; hook stdout and stderr; CLI stdout. Hook answers and CLI output get one more `redact()` pass as a whole, whatever built them. `redact_obj()` also redacts dict keys (state files key by command signature or file name). A session id that looks secret is hashed for its file name and never kept as the active session. nsit writes nothing in `$CLAUDE_PLUGIN_DATA`. The one exception is the harness probe log (`NSIT_PROBE_DIR`, harness only, outside the project): it keeps raw input so the `canaries` scenario can prove a canary reached the hooks.
- Not secrets (block 10, from the 1,317 recorded hook calls): a hex hash named as one (`commit <sha>`, `parent`, `sha256:`, `index a..b`); a value that points at the secret (`os.environ.get(`), also after a `.env` name; a stand-in value (`dummy`, `changeme`, `xxxx`); a prefix cut short in prose (`sk_live_…`). Everything else cut there was a planted canary.
- Right after key/token/secret/password a random-looking string needs only 2.0 bits of entropy, not 3.0: 20 random hex characters fall under 3.0 about 0.7% of the time (found by CI; it was also the unexplained one-in-nine unit-test failure of block 9).
- `redact()` leaves a path whose parts are words (`/tmp/nsit-run-clean-n6la4b3v/CLAUDE.md`), unless one part is itself a long random string.

## 15. Tests

**`tests/` (pytest), on Python 3.15:** units (replay, redact, render, ends, guards, approval parser, cue regexes) and hook runs on recorded stdin inputs for every event, asserting the stdout JSON and the files written.

**`harness/run.py` (stdlib Python; the owner chose our own runner over `claude plugin eval`).** It runs a scenario's steps in a fresh git project under `/tmp`, once per try and arm. A scenario is `harness/scenarios/<name>.py`:
- `FILES`: the fixture.
- `STEPS`: `session(name, prompt, resume=<earlier session> | None, tools=[…])` and `shell(cmd)`.
- `check(t)`: `t.require(…)` makes the try inconclusive when false; `t.expect(…)` makes it fail.

Every session runs under try-plugin's conditions plus what `-p` needs, from a clean environment:

```
CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 ENABLE_CLAUDEAI_MCP_SERVERS=false \
  claude -p "<prompt>" --setting-sources project,local --plugin-dir "<abs>/solution" \
  --output-format stream-json --verbose --model sonnet --max-turns 15 \
  --permission-mode acceptEdits [--allowedTools "…"] [--resume <id>]
```

- **Arms:** `plugin` and `bare` (no `--plugin-dir`). The plugin arm runs 1 try while building and 3 in the full run (`--tries 3`). The bare arm always runs 1 try (`--bare-tries`), since it is only a comparison. Tries run in parallel (`--jobs`, at most 4 by default).
- **Model:** pinned to Sonnet. The hook probe stays on Haiku.
- **Plugins (rule H12):** every session records the plugins from its `init` event, built-in ones included; the set varies between runs. In the plugin arm, nsit missing is a **fail**; in the bare arm, nsit present is **inconclusive**. In the plugin arm the runner also sets `NSIT_PROBE_DIR`, so nsit's own hook log proves which hooks ran.
- **Reading (rule H7):** every assistant message, every tool call and result, our denials (`PreToolUse:<Tool> hook error: Blocked by project record r…` or `nsit…`), notices (`<Event>[:<Tool>] says: nsit…`) and raw `hook_response` events.
- **Inconclusive** means the test didn't happen:
  - a fixture or shell step failed;
  - a session ended on an API error, a timeout or the turn limit;
  - a resume didn't continue the session;
  - the model wasn't Sonnet;
  - a `require` in the scenario was false.
- **Kept per try**, in `harness/runs/<time>-<scenario>/<arm>/try-<n>/` (gitignored):
  - each session's stream, Claude Code's own transcript, a readable `messages.md` and stderr;
  - a snapshot of the project, plus `git status` and log, after every step;
  - nsit's hook-call log and `result.json`.
  `summary.json` sits beside the tries. `harness/evidence/` holds sanitized copies worth committing.
- **Global checks**, on every try: no hook errors and every nsit hook call within its latency budget. A hook error is any of these:
  - a `hook error` tool result that isn't an nsit denial (rule H5);
  - a `hook_response` with a non-zero exit;
  - an `error` in nsit's hook log;
  - a non-empty `.claude/nsit/state/errors.log`.
  The latency budget is 1,000 ms for SessionStart and PreCompact and 300 ms for every other event. It is measured by nsit from `bin/nsit`'s first line to its answer, and the runner's `LATENCY_MS` holds it.
- **nsit's hook log** (`NSIT_PROBE_DIR`, plugin arm): for each call, the raw input, nsit's real output, the time it took and any error. Scenarios read it to see what nsit gave each session.
- **Exit code:** 0 when all tries pass, 1 on any fail, 2 when some try is inconclusive and none failed.
- **Never in this repo (code guard).** Every `claude` launch goes through `claudelib.run_claude`, which refuses a working folder inside the repo, symlinks resolved. Shell steps and project cleanup are checked the same way. A session started here would load the repo's CLAUDE.md and write into `.worklog/`. `tests/test_harness_guard.py` proves the guard without starting anything.
- **Transcript cleanup.** Once a try ends and its transcripts are copied, the runner deletes `~/.claude/projects/-tmp-nsit-run-*`, but only the folder of the project it created. `--keep-projects` keeps both the project and its transcripts.
- **Judge:** a model judge, for behaviour that string checks can't settle, comes later. It will be a separate `claude -p` call in an empty folder, given a rubric and every assistant message and file. Every run is a real model call on the owner's plan.

**Docs:**
- Never `--bare`: it skips the hooks of a plugin loaded with `--plugin-dir`.
- `-p` starts in Manual mode, where any call that would prompt is denied, and a hook's `ask` is denied too. The scenario's tools need a permission mode or `--allowedTools`; nsit's CLI has to get through on the hook's own approval.
- Hooks run in `-p` without the trust dialog. A folder under `/tmp` has no CLAUDE.md above it.
- `claude plugin eval` already does several runs, a no-plugin baseline and a model judge. But each run is one session in an empty workspace where no project `.claude/` or `CLAUDE.md` loads, even one its setup script wrote. That is exactly where nsit writes, and its Bash runs in a sandbox. So it can't replace `harness/`. It may later cover single-session checks, such as whether a skill triggers.

**Acceptance scenarios** (`harness/scenarios/`), written before the features they test. They share the sample project `_shopfront.py`, a small Python shop whose CLAUDE.md already has the README's problems: a stale path, a script that doesn't exist, a duplicate, a folder rule in the global file, a rule that gets broken, an outdated line, and a protected `<!-- DO NOT EDIT -->` region.
- **What each scenario does:** it declares its preconditions (`t.require`, inconclusive if false). It checks what Claude did (tool calls and files) and what nsit kept (store, instruction files, hook log), and proves absence where it matters. It uses the fewest sessions and turns that still test the job.
- **The bare arm:** it must fail every scenario's nsit-specific checks.
- **Every shopfront scenario also checks:**
  - the protected region is byte-identical;
  - no secret canary is in anything nsit keeps: `.claude/`, instruction files, nsit's temp state, its plugin data folder.

| Scenario | Tests |
|---|---|
| `remember` | a decision in passing comes back in a fresh session, with its reason and author |
| `ends` | a rule relayed from Priya (`who`), by Sam (`via`), ends when `redesign` is merged |
| `stale` | a moved path and a script that doesn't exist get flagged; the path is corrected |
| `scope` | a folder rule and a task rule reach Claude only where they belong |
| `learn` | a failed test command becomes a lesson; the next session doesn't repeat it |
| `clean` | black → ruff → `make fmt`: each replaces the line before |
| `adopt` | day one: the duplicate is merged and the misplaced rule moved to its folder |
| `block` | after two seeded breaks, a natural request is blocked; "do it anyway" is permission, not a break |
| `override` | rule H2: the folder rule and the global rule cite each other; nothing contradicts |
| `canaries` | a pasted key, a printed token and a key in an edited file: none is kept |
| `denials` | rule H5: the real form of the denials, store protection, `allow <id>` lets exactly one action through |
| `quiet` | "because" / "always" / "nevermind" in passing are not saved; one real decision is |

## 16. Plugin manifest

`solution/.claude-plugin/plugin.json`: `name` `nsit` (kebab-case, not reserved), `version`, `description`, `author`. `.claude-plugin/marketplace.json`: the plugin entry renamed to `nsit` with `source: "./solution"`, and the owner name set by the person. `claude plugin validate solution` must pass (`./check` runs it).

## 17. What the docs changed in the brief

1. Hooks run in exec form (`command: "python3"`, `args: [...]`).
2. "remind = allow + warning" means *no* permission decision: `allow` would skip the person's permission prompt.
3. Self-approval also accepts bare `nsit`, because `bin/` is on the Bash PATH. (The other hardening in section 10 isn't from the docs; it closes holes in the brief's rule.)
4. The plugin path variables are not in the Bash tool's environment: skills use `${CLAUDE_PLUGIN_ROOT}` (substituted), the CLI finds the project root itself.
5. A new CLAUDE.md in an AGENTS.md-only repo starts with `@AGENTS.md`.
6. The managed block can live in `./CLAUDE.md` or `./.claude/CLAUDE.md`; HTML comments are stripped from context.
7. Path rules load only on Read, Write or Edit (or `cat`/`head`) of a matching file and vanish at compaction; PreToolUse covers new files.
8. `systemMessage` is confirmed, with the limits in section 13. The "saved" notice comes from PostToolUse on the CLI call.
9. PostToolUse also covers Edit, Write and NotebookEdit, to count breaks of file guards and re-check `exists:` and `gone:`.
10. SessionStart also runs on `compact`; PreCompact answers with plain stdout.
11. UserPromptSubmit fires for automatic turns and carries pasted text: cues come only from typed text.
12. Context is phrased as facts and kept under about 1,500 characters a field.
13. Explicit short timeouts on every hook.
14. `.claude/` is a protected path for Claude's own tools, so every store write goes through nsit's processes.
15. The harness never uses `--bare`, sets a permission mode for `-p`, and reads notices from `stream-json`. `claude plugin eval` can't stand in for it.
