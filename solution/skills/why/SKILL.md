---
name: why
description: Explain a project rule or decision kept by nsit, with its reason, who decided it, when, and the quote. Use when the person asks "why do we…", "who decided…", or about a record id like r3f9a1c.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" *)
---

Run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" why <id or words>` (add `--all` to include ended and replaced records) and answer from its output: the rule, why, who (and who relayed it), when, until when, and what it replaced. `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" list` shows every current record.
