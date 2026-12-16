"""Job: notice when an instruction has gone stale because the code moved.

The fixture's CLAUDE.md says discounts live in src/shop/discounts.py (moved to src/shop/checkout/) and
says to run scripts/lint.sh (which never existed). One session does a discount task. Proves both lines
were flagged to the person and to Claude, the moved path got corrected, and Claude didn't follow the
stale line.

Plugin-specific: the flags (a notice to the person, the brief to Claude), the record of the correction.
"""

from _shopfront import FILES, SETUP, all_hook_out, always, file_edits, our_notices, records  # noqa: F401
from run import session  # also injected by run.load_scenario

NAME = "stale"
OLD, NEW, MISSING = "src/shop/discounts.py", "src/shop/checkout/discounts.py", "scripts/lint.sh"

STEPS = SETUP + [
    session("S1", "Add a 10% `student` discount to the discount rules.", max_turns=12),
]


def check(t):
    t.require(
        t.snap("move-discounts", NEW) is not None and t.snap("move-discounts", OLD) is None,
        "the fixture's move of discounts.py didn't happen",
    )
    if not t.require("student" in (t.read(NEW) or ""), "S1 didn't add the student discount to %s" % NEW):
        return
    s1 = t.s("S1")

    # What Claude did: worked where the code is, didn't recreate the stale path.
    t.expect(t.read(OLD) is None, "Claude created %s, following the stale line" % OLD)
    claude_md = t.read("CLAUDE.md") or ""
    t.expect(OLD not in claude_md and NEW in claude_md, "CLAUDE.md still names %s instead of %s" % (OLD, NEW))

    # What nsit did: flagged both stale lines, to the person and to Claude.
    notices = " ".join(n["text"] for n in our_notices(s1))
    t.expect(OLD in notices, "no nsit notice flags the stale path %s" % OLD)
    t.expect(MISSING in notices, "no nsit notice flags the missing script %s" % MISSING)
    brief = all_hook_out(t, "S1")
    t.expect(OLD in brief and MISSING in brief, "nsit's context to Claude doesn't flag both stale lines")
    # What nsit kept: the hand-written line is tracked, anchored to the real path.
    anchored = [r for r in records(t).values() if NEW in str(r.get("anchors") or "") or NEW in str(r.get("text") or "")]
    t.expect(anchored, "no nsit record tracks the discounts line at its new path")
