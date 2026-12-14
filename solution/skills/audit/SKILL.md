---
name: audit
description: Check nsit's project memory and the hand-written CLAUDE.md for duplicates, contradictions, stale or moved paths, rules in the wrong place, overflow and secrets. Use when the person asks to audit, tidy or clean up the project instructions.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" *)
---

Run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" audit` and go through each finding with the person:

- **duplicates / overlapping records:** merge into one record by saving it in one slot; for a real exception, link it with `--overrides` (rule H2).
- **stale:** update the record (same slot) or `forget` it.
- **misplaced:** save it with `--scope 'paths:<folder>/**'` and `--replaces '<the line>'`, then remove the hand-written line with the Edit tool.
- **over budget:** merge similar records without losing meaning; if that isn't possible, ask the person whether to raise the limit.

Change hand-written lines only with the Edit tool, one exact change at a time, and never inside a `<!-- DO NOT EDIT -->` region. Then run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" sync`.
