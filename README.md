# nsit: never say it twice

A Claude Code plugin that gives Claude a project memory. You say a decision once ("from now on we format with `make fmt`, because CI runs exactly that") and nsit keeps it, with why, who, when, where it applies and when it ends. It brings the decision back in later sessions, only where it belongs, and keeps the project's instruction files short and current.

It is plain Python 3.15 with no dependencies. The plugin makes no model calls and no network calls. Every hook fails open: if anything goes wrong, Claude carries on as if nsit weren't there.

## What it does, job by job

| Job | What nsit does |
|---|---|
| **Remember what was agreed, and why** | When your prompt holds a decision ("from now on…", "always…", "leave X alone until…", "change of plan…"), nsit tells Claude how to save it, and Claude saves it with `nsit remember`: the rule, your reason (or "not stated", never invented), who decided it (also when you relay someone else's decision: who = Priya, via = you), the date and a short quote. If a decision was missed, Claude gets one reminder at the end of the turn. Ordinary chatter ("because it's simple", "nevermind") is not saved. |
| **Know when a rule stops applying** | A record can end when a branch is merged, a tag exists, a date is reached, or a file is gone or appears. nsit checks at every session start and after git and file-changing commands. When the condition is met, the record is ended with its reason kept, it disappears from the instruction files, and you see `nsit: ended r… (redesign was merged into main)`. A record can also be anchored to a file: if the file moves or the anchored text disappears, the record is marked stale and Claude is asked to update or drop it. |
| **Apply a rule only where it belongs** | Project-wide rules go into a block in `CLAUDE.md`. Folder rules go into `.claude/rules/nsit-<area>.md`, which Claude Code loads only when Claude works on a file there. Workflow rules ("when we cut a release…") are added to the prompt that mentions the workflow, and command rules before the matching command runs. Each reminder is given once per session. |
| **Learn from what went wrong** | When a command fails and a different way of running it then works, Claude is asked to save a lesson (for example, "run tests with `scripts/test.sh`; the package is under `src/`"). Only the command's shape is stored, never its output. |
| **Keep the instructions clean** | One current record per topic: a new decision replaces the old one, and the chain of replacements is kept. The same rule in other words replaces instead of standing beside it. On day one nsit reads your hand-written `CLAUDE.md`: duplicates become one record, a folder rule in the global file moves to its folder, a line naming a moved file is fixed, and a path that exists nowhere is flagged to you. Claude then removes the old lines with one exact Edit that you see as a diff. A `<!-- DO NOT EDIT -->` region is never touched, and an edit that would change it is refused. A folder exception to a global rule (rule H2) is written on both sides: the global line says `(not in src/legacy/**: see r…)`, and the folder line says `In src/legacy/** this replaces r….` The `CLAUDE.md` block and each rules file hold at most 45 lines. |
| **Stop a rule being broken again** | A record can carry a guard on a path or a command. Each time the rule is broken it escalates: remind, then refuse the first try, then block. A block covers Bash writes too (`sed -i`, redirects, `tee`, `cp`/`mv`, one-liners, `find -exec`, `cd dir && …`). Only you can let one action through, by typing `allow r…` in your own prompt. "Do it anyway" in your prompt counts as permission, not as a break. |

## Install

Python 3.15 must be on the `PATH` as `python3`. With an older Python, nsit prints one line and stays inactive.

From inside Claude Code:

```
/plugin marketplace add alireza-sre/nsit
/plugin install nsit@nsit
```

Or load it straight from a clone: `claude --plugin-dir /full/path/to/nsit/solution`. To try it in another project the way a new user would get it, with your own setup left out, run `./try-plugin ~/some-project`.

Nothing is written into a project until the first record is saved. A project whose `CLAUDE.md` has nothing to tidy stays untouched until then.

## Commands

Claude runs these through Bash, and nsit's own hook approves them, so you don't get a permission prompt. You can run them too: the command is `python3 <plugin>/solution/bin/nsit …`, or just `nsit …` where it is on the `PATH`.

| Command | What it does |
|---|---|
| `nsit remember --kind --slot --text --why […]` | Save a record. Options: `--scope paths:<glob>` / `tasks:<word>` / `commands:<cmd>`, `--ends merged:<branch>` / `tag:<glob>` / `date:YYYY-MM-DD` / `gone:<path>` / `exists:<path>`, `--anchor <path[#text]>`, `--who`, `--quote`, `--guard`, `--overrides <id or line>`, `--replaces <line>`. A record in a slot that is already used replaces the old one. A decision or rule whose text names a folder or a task is refused until it gets a `--scope` (`--scope global` for the whole project). |
| `nsit why <id or words> [--all]` | A record with its reason, author, date, quote and history. |
| `nsit list [--all]` | Current records (`--all`: ended and replaced ones too). |
| `nsit forget <id>` / `nsit end <id> --reason …` | End a record. `forget --purge <id>` also removes its text from the history. That, and ending a guarded record, needs you to type `allow <id>` in your prompt. |
| `nsit allow <id>` | Let one guarded action through. It counts only if you typed `allow <id>` yourself. |
| `nsit audit` | Duplicates, overlapping records with no override link, stale anchors, moved or missing paths in `CLAUDE.md`, rules in the wrong place, overflow, rules files that never loaded, and a secret scan of the store. |
| `nsit sync` | Check end conditions and anchors, then rebuild the generated files from the log. |
| `nsit version` | The version. |

Skills, loaded when Claude needs them: `/nsit:remember` (every option, with examples), `/nsit:why`, `/nsit:forget`, `/nsit:audit`.

## What it writes, and where

In the project, only after the first record:

| Path | What | Commit it? |
|---|---|---|
| `.claude/nsit/events.jsonl` | The log: one JSON line per change (`add`, `set`). Records are rebuilt from it. Append-only, merged with `merge=union` | yes |
| `.claude/nsit/RECORDS.md` | Every record with all its fields, grouped by status. Never loaded into Claude's context | yes |
| `.claude/nsit/.gitignore`, `.gitattributes` | `state/` ignored; `merge=union` for the log and RECORDS.md | yes |
| `.claude/nsit/state/` | Local only (gitignored): the lock, per-session state (what was reminded, the current turn's cues and `allow`s), `loads.json` (which rules files loaded), `failures.json` (redacted command shapes), `errors.log` (exception class and line, never input text). Session files older than 7 days are removed | no |
| `CLAUDE.md` | Only the lines between `<!-- nsit:begin -->` and `<!-- nsit:end -->`. If there is no `CLAUDE.md`, nsit creates one, starting with `@AGENTS.md` when the project has an `AGENTS.md`. nsit never edits your own lines: Claude does that with its Edit tool, so you see the diff | yes |
| `.claude/rules/nsit-<area>.md` | Folder rules, with `paths:` frontmatter. Removed when they hold nothing | yes |

Outside the project: before the first record, per-session state lives in `$TMPDIR/nsit-<uid>/` (mode 700, files 600), and moves into `.claude/nsit/state/` once the store exists.

## Network calls

None. nsit makes no model calls and no network calls. The only programs it starts are local `git` commands, each with a 3-second timeout: `config user.name`, `rev-parse`, `symbolic-ref`, `merge-base --is-ancestor`, `tag --list` and `blame`. nsit never runs `git fetch`, so `merged:` sees the branches as last fetched.

## Secrets

- Everything nsit keeps goes through one `redact()`. It catches API keys and tokens (Anthropic, OpenAI, GitHub, npm, AWS, Slack, Stripe, Google, GitLab), JWTs, private keys, credentials in URLs, `Bearer` and `Basic` headers, `password=` / `token:` / `--token` style values, the values next to any variable name found in `.env*` files, and long random strings. Anything that still looks secret after redaction is not written at all.
- Raw prompts, tool output, file contents and transcripts are never stored. An Edit's input and response carry whole files; nsit reads them in memory and keeps only derived, redacted facts.
- From `.env*` files nsit reads only the variable names, in memory, never their values.
- The unit tests plant fake secrets in every input a hook receives, then scan everything nsit keeps (`tests/test_secret_paths.py`). The `canaries` scenario does the same in a real Claude session.

## Turning it off, and removing it

- **Off for the whole team:** create `.claude/nsit/OFF` and commit it. **Off for just this clone:** create `.claude/nsit/state/OFF`. Every hook then exits at once and does nothing. Delete the file to turn nsit back on. (`nsit off` / `nsit on` commands are designed but not built yet.)
- **Remove it:** `/plugin uninstall nsit`, then delete `.claude/nsit/` and `.claude/rules/nsit-*.md`, and the block between `<!-- nsit:begin -->` and `<!-- nsit:end -->` in `CLAUDE.md`. Optionally delete `$TMPDIR/nsit-<uid>/`. Nothing else is left behind.

## Running the tests

```
python3 -m unittest discover -s tests       # unit tests (pytest-compatible), about 20 s, no model calls
claude plugin validate solution             # the plugin manifest, hooks and skills
./check                                     # what the hand-in checks: plugin, README, work log, secrets
```

The scenarios run real multi-session Claude Code sessions (Sonnet) in fresh projects under `/tmp`, never inside this repo. Each run is billed as real model usage:

```
python3 harness/run.py --help
python3 harness/run.py ends stale --arms plugin --tries 1    # some scenarios, with the plugin only
python3 harness/run.py all --tries 3                         # everything; the bare arm runs 1 try for comparison
```

CI (`.github/workflows/ci.yml`) runs on every push and pull request: `ruff check` and `ruff format --check`, pytest on Ubuntu (Python 3.15 and 3.12) and macOS (3.15), shellcheck, a gitleaks scan of the full history, `claude plugin validate`, and a dependency guard (`.github/scripts/deps_guard.py`: the plugin stays standard-library only, the dev tools stay pytest and ruff, `uv.lock` matches). The scenarios have their own workflow, `scenarios.yml`, started by hand with the scenarios, tries and model as inputs. It needs the repository secret `ANTHROPIC_API_KEY`, and it keeps each run as an artifact.

Results go to `harness/runs/` (gitignored). The design is in [docs/DESIGN.md](docs/DESIGN.md) and the state of the work in [docs/PROGRESS.md](docs/PROGRESS.md).

## How I built this

First, I used Claude chat to provide the full project description, ask it to lay an implementation plan, alternatives/trade-offs for each component.  
After a few back and forth and changes to initial plan, I asked it to give me a set of prompts to feed to my coding agents.  
Instead of relaying the prompts directly, I wrote my own according to them.  

A design doc, and a progress doc as a reference, and after each prompt for implementing a part of plugin, I ensured it runs tests.  
The codes are written by Claude code (opus, effort xhigh/high) and Antigravity (Gemini 4 Carbon, opus). 
