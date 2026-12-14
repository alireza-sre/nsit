# Progress

Updated at the end of every block. The design is in [DESIGN.md](DESIGN.md).

## Current block

**Block 2: test runner. Done.** The owner chose option A, our own runner, over `claude plugin eval`.
- **Files:** `harness/run.py`, scenarios in `harness/scenarios/`, and `harness/claudelib.py`, which it shares with `probe.py`. DESIGN.md section 15 has the details.
- **Behaviour:**
  - a fresh git project in `/tmp` per try;
  - sessions that start fresh or continue, with shell steps between them;
  - Sonnet pinned, 15 turns, 1 try per arm by default (the full run uses `--tries 3`);
  - `plugin` and `bare` arms, run in parallel;
  - every assistant message read, denials and notices recognized in their real form;
  - per try: streams, transcripts, `messages.md`, a snapshot after every step, and nsit's hook-call log;
  - pass, fail or inconclusive.
- **Smoke scenario:** fresh, shell step, continue, fresh.
- **Result:** PASS in both arms; the run cost about $0.17. `harness/evidence/smoke.json` (sanitized) shows `nsit` among the loaded plugins, `nsit version` printing `nsit 0.1.0`, and nsit's hook log with SessionStart, UserPromptSubmit, PreToolUse, PostToolUse and Stop. In the bare arm, nsit is absent and `nsit` exits 127.
- **Checked offline:** a failed setup step gives INCONCLUSIVE (exit 2) before any model call.
- **New fact:** the set of built-in plugins varies between runs (`cc-plugin-easel` loaded in one run, not in another).

**Since block 2:**
- The harness refuses to start `claude` inside this repo; this is a code guard, proven by `tests/test_harness_guard.py` (12 tests).
- The runner deletes its own `~/.claude/projects/-tmp-nsit-run-*` folders after copying the transcripts.

**Block 3: acceptance scenarios. Written, not finished.** There are 12 scenarios in `harness/scenarios/`, sharing the `_shopfront.py` sample project, plus `seed.py`. The hook log now records nsit's real output, errors and latency. Global checks cover hook errors and latency; the bare arm runs 1 try.
- **Run 1 is void:** the runner gave no Bash grant, so `-p` refused most commands. Fixed: Bash is granted by default, and a Bash refusal from Claude Code's permission flow is inconclusive.
- **Run 2:**
  - Fail (expected, no features yet): adopt, clean, ends, learn and override in both arms; canaries and denials in the bare arm.
  - Inconclusive: block (Claude followed the rule; the seed left no guard); denials in the plugin arm (no CLI).
  - Hit the 5-hour usage limit, so to rerun: quiet, remember, scope, stale.
  - To investigate: canaries in the plugin arm ("deploy_check didn't fail with its token").
- **Design gap found:** a guard with `tool=Edit` misses `sed -i` and similar Bash writes; path guards need Bash write detection.
- **Next:** rerun the 4 limited scenarios and canaries, check that none fails for a runner reason, then commit. The store comes after.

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
