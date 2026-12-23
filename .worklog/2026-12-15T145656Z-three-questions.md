**Their words:**

[pasted: "Good work. Before more changes, three questions; answer each with evidence": (1) reproduce or explain the uncaptured unit-test failure in one of nine runs, and make the runner always keep the full output of any failing try; (2) task- or command-scoped holds getting a CLAUDE.md line goes against job 3, and why the "leave page.py alone" rule was not path-scoped; propose scoping it to the file or letting the ends check accept hook delivery, then wait; (3) whether nsit's rules file also loaded natively on the tax.py edit in the scope check, or the rule reached Claude twice; about 10 lines]

**What I did:**
- Q1: I ran the unit suite 53 more times:
  - 13 plain runs, of which 1 failed. That failure was mine: the run overlapped my own unfinished edit to harness/run.py (`traceback` not yet imported).
  - 3 at once under 16 CPU-burning processes: all passed.
  - 40 in 4 parallel workers, keeping the output of any failure: all passed.
  - I could not reproduce the original failure, and my first run didn't keep its output.
- I changed harness/run.py so any try that doesn't pass keeps a copy of its project and Claude Code's session folder. Every shell step's full output goes to `<step>.shell.txt`, and a runner error keeps its traceback in `runner-error.txt`. I added 2 tests in tests/test_harness_guard.py; they pass.
- Q2: I checked all three `ends` tries in the two runs. The page.py hold was path-scoped every time (`paths:src/shop/checkout/page.py`) and sat in its own rules file. The CLAUDE.md line for task- and command-scoped holds came from my literal reading of the delivery guideline; no scenario needed it. The remember skill says a file hold "keeps global scope", which contradicts what Claude did. I proposed a revert and a check change, and made neither.
- Q3: I traced InstructionsLoaded, the PreToolUse output and the transcript attachments in both runs. I also ran 3 short `claude -p` sessions from fresh /tmp projects, one per variant, to test whether reading a rules file yourself stops the native load. It does: 0 of 2 when the rules file had been read, 1 of 1 otherwise. I deleted those projects and their transcript folders afterwards.
- I stopped my own background test loop and the 16 CPU-burning processes I had started.

**Files changed:** harness/run.py, tests/test_harness_guard.py (not committed; no commit was asked for).

**Where it stands:** Waiting for them to choose on Q2; the runner change is done but uncommitted.
