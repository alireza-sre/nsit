**Their words:**

first, plugin should be renamed to nsit. for python, use 3.15; I have updated references in docs/* accordingly. answers to open questions is provided in docs/progress.md; before we start building I want to own each decision. for each major change (storage location and fmt, how instructions reach the model, capture mechanisms, enforcements, model use, test approach). list the choices, 1-2 real alternatives, and explain trade-offs, then stop and let me confirm or propose changes.

**What I did:**

- I renamed the plugin from `never-say-it-twice` to `nsit` in solution/.claude-plugin/plugin.json and .claude-plugin/marketplace.json, and ran `claude plugin validate` on both: passed, with a warning that the README has no install line yet.
- I read their answers in docs/PROGRESS.md and their Python 3.15 edits in docs/DESIGN.md.
- In my reply I laid out, for each of the six areas, the current choice, one or two alternatives and the trade-offs. I also flagged two concerns without changing anything: Python 3.15 may not be on the judges' machines, and one DESIGN.md line now says the macOS tools ship 3.15.
- I updated the "Current block" part of docs/PROGRESS.md. No code written.

**Files changed:**

- solution/.claude-plugin/plugin.json
- .claude-plugin/marketplace.json
- docs/PROGRESS.md
- .worklog/2026-12-14T160520Z-rename-and-decision-options.md (this entry)

**Where it stands:** waiting for them to confirm or change each of the six decisions (and the Python version) before block 1.
