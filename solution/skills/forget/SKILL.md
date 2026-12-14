---
name: forget
description: Stop applying a project record kept by nsit, or end it with a reason. Use when the person says "forget the rule about…", "that no longer applies", or "drop r3f9a1c".
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" *)
---

Find the id with `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" why <words>`. Then:

- `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" forget <id>`: ends it, with the reason `forgotten`.
- `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" end <id> --reason '<what happened>'`: ends it with a reason.
- `forget --purge <id>` also removes its text from the history. It needs the person to type `allow <id>` themselves, as does ending a record with a guard. Never type that for them.

To change a rule rather than drop it, save the new version in the same slot with the nsit:remember skill.
