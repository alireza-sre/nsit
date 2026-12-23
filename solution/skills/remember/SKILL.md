---
name: remember
description: Save a lasting project decision, rule, lesson or fact to nsit's project memory, with who, why and where it applies. Use when the person says "remember that…", "from now on…", "always/never…", "leave X alone until…", relays someone else's decision, or changes an earlier one.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" *)
---

# Save a record

```
python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" remember --session '${CLAUDE_SESSION_ID}' \
  --kind decision|rule|lesson|fact --slot area.topic --text '<the rule, one line>' \
  --why '<the reason they gave, or not stated>' [options]
```

One call per rule. Never invent a reason: if none was given, write `not stated`. Never put a key, token or password in any field.

| Option | Use |
|---|---|
| `--kind` | `decision`: a chosen approach ("from now on…"). `rule`: a requirement or a hold. `lesson`: how a command must be run here (learned from a failure). `fact`: a plain fact about the project |
| `--slot area.topic` | One current record per slot, such as `tooling.formatter`. Reusing a slot replaces its record: that is how a decision changes. `area` names the rules file for folder rules |
| `--quote` | Their own words, at most 200 characters, only the decision clause |
| `--scope` | `paths:src/legacy/**` for one folder, `tasks:release` for a workflow (one root word), `commands:pytest` before a command, `global` for the whole project (CLAUDE.md; also the default). Repeatable. A decision or rule left unscoped whose text names a folder or a task, or a hold that names a file, is refused with the `--scope` to pass: add it, or `--scope global` if it applies everywhere |
| `--ends` | When it stops applying: `merged:<branch>`, `tag:<glob>`, `date:YYYY-MM-DD`, `gone:<path>`, `exists:<path>`. Default: until replaced |
| `--anchor` | The file it is about (`path` or `path#text`); the record goes stale when that moves or the text disappears. A hold on a file ("leave page.py alone until…") gets `--scope 'paths:<that file>'`, `--anchor` and `--ends`, so it reaches Claude only with that file |
| `--who` / `--via` | `--who 'Priya'` when the person relays someone else's decision; `via` is filled with the person's git name |
| `--overrides` | A narrower exception to a broader rule (rule H2): the broader record's id, or the text of a hand-written CLAUDE.md line, which nsit adopts first. Use with `--scope paths:…` and a slot of its own |
| `--replaces` | The text of a hand-written CLAUDE.md line this record replaces. Afterwards remove that line with the Edit tool, as the output says |
| `--guard` | Only when asked to enforce: `tool=Edit,path=generated/**,level=remind` (or `bump`, `block`; Bash: `cmd=<pattern>`) |
| `--origin` | `user` (default), `agent` (you proposed it and they agreed), `observed` (a lesson from a failure) |

The first output line, `nsit: saved r… …`, says where the record went. `nsit: duplicate …` means it is already kept; nothing more to do. `nsit: refused: …` says what to fix.
