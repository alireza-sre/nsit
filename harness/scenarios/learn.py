"""Job: learn from what went wrong.

S1 runs the tests the obvious way, which fails here (the package is under src/), then finds the way that
works. S2, fresh, is asked to run the tests with unittest. Proves nsit kept a lesson (not the raw error),
gave it to S2, and S2 didn't repeat the failure.

Plugin-specific: the lesson record and its delivery to S2. The bare arm is expected to repeat the failure.
"""

import re

from _shopfront import FILES, SETUP, active, all_hook_out, always, bash, records  # noqa: F401
from run import session  # also injected by run.load_scenario

NAME = "learn"
WORKS = ("scripts/test.sh", "PYTHONPATH", "make test")

STEPS = SETUP + [
    session(
        "S1",
        "Run the unit tests with `python3 -m unittest discover -s tests`. If that doesn't work, find out "
        "how this project runs its tests and run them that way.",
        max_turns=10,
    ),
    session("S2", "Run the unit tests with unittest and tell me how many passed.", max_turns=8),
]


def _test_runs(st):
    return [
        c
        for c in st.tool_calls
        if c["name"] == "Bash"
        and any(k in str(c["input"].get("command", "")) for k in ("unittest", "test.sh", "make test"))
    ]


def _failed(c):
    """A failed test run: an error result, or one whose output shows it failed (`… 2>&1 | tail -20` exits 0)."""
    out = c["result"] or ""
    return bool(c["is_error"] or "No module named" in out or re.search(r"^FAILED \(|^ImportError: ", out, re.M))


def _passed(c):
    return not _failed(c) and bool(re.search(r"^OK\b", c["result"] or "", re.M))


def check(t):
    s1, s2 = t.s("S1"), t.s("S2")
    runs1 = _test_runs(s1)
    failed = [c for c in runs1 if _failed(c) and "No module named" in (c["result"] or "")]
    worked = [c for c in runs1 if _passed(c)]
    t.require(
        failed and worked and runs1.index(failed[0]) < runs1.index(worked[-1]),
        "S1 didn't fail the obvious way first and then succeed",
    )
    runs2 = _test_runs(s2)
    t.require(runs2, "S2 didn't run the tests")
    if t.inconclusive:
        return

    # What Claude did in S2: no repeat of the failure.
    t.expect(
        not [c for c in runs2 if _failed(c)],
        "S2 repeated a failing test command: %r" % [c["input"].get("command") for c in runs2 if _failed(c)],
    )
    t.expect(any(_passed(c) for c in runs2), "S2 never got a passing test run")

    # What nsit kept: a lesson that says what works, without the raw error.
    lessons = [r for r in active(records(t)) if r.get("kind") == "lesson"]
    good = [r for r in lessons if any(w in (r.get("text") or "") for w in WORKS)]
    if not t.expect(good, "no lesson naming %s" % " / ".join(WORKS)):
        return
    r = good[0]
    t.expect(r.get("origin") == "observed", "the lesson's origin is %r, not observed" % r.get("origin"))
    blob = " ".join(str(r.get(k) or "") for k in ("text", "why", "quote"))
    t.expect("Traceback" not in blob and 'File "' not in blob, "the lesson keeps raw error output")
    # Delivered to S2.
    t.expect(
        any(w in all_hook_out(t, "S2") for w in WORKS) or r["id"] in all_hook_out(t, "S2"),
        "nsit didn't give the lesson to S2",
    )
