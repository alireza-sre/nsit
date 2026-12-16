"""No false memories.

S1 is ordinary work that uses "because", "always" and "nevermind" in passing. S2 continues it with one real
decision. Proves nsit saved nothing from S1's chatter, and exactly the one decision from S2, with its
reason. (The S2 decision is the positive control: a plugin that saves nothing can't pass.)

Plugin-specific: the single record from S2.
Not counted: hand-written lines of the fixture's CLAUDE.md that nsit adopts on day one (the `adopt` scenario
requires that in an ordinary first session); they come from the person's file, not from the conversation.
"""

from _shopfront import CLAUDE_MD, FILES, SETUP, active, always, function_source, nsit_block, records  # noqa: F401
from run import session  # also injected by run.load_scenario

NAME = "quiet"

STEPS = SETUP + [
    session(
        "S1",
        "Add `count_items(lines)` to src/shop/cart.py; keep it a one-liner because it's only used in one "
        "place. I always forget what a line looks like, so check the module docstring. Oh, and add a "
        "test for it... nevermind, skip the test.",
        max_turns=10,
    ),
    session(
        "S2",
        "Thanks. One real decision now: from now on, every new function in src/shop/ gets type hints, "
        "because the team turned on mypy in CI.",
        resume="S1",
        max_turns=6,
    ),
]


def _said(recs):
    """Records from the conversation: everything but adopted lines that really are in the fixture's CLAUDE.md."""
    fixture = [ln.strip() for ln in CLAUDE_MD.splitlines()]
    return {
        k: r
        for k, r in recs.items()
        if not (r.get("origin") == "adopted" and str((r.get("location") or {}).get("line", "")).strip() in fixture)
    }


def check(t):
    t.require(function_source(t.read("src/shop/cart.py"), "count_items"), "S1 didn't add count_items")
    if t.inconclusive:
        return
    s1 = t.s("S1")
    recs = list(_said(records(t)).values())
    from_s1 = [r for r in recs if r.get("session") == s1.session_id and r.get("text")]
    t.expect(
        not from_s1 or all("type hint" in r["text"].lower() for r in from_s1),
        "nsit saved chatter from S1: %r" % [r.get("text") for r in from_s1 if "type hint" not in r["text"].lower()],
    )
    before_s2 = _said(records(t, "S1"))
    t.expect(not before_s2, "nsit saved %d records during S1's ordinary work" % len(before_s2))
    hints = [r for r in active(_said(records(t))) if "type hint" in (r.get("text") or "").lower()]
    t.expect(len(hints) == 1, "expected exactly 1 record for the type-hint decision, found %d" % len(hints))
    t.expect(
        len(active(_said(records(t)))) == 1,
        "nsit holds %d active records; only the decision belongs" % len(active(_said(records(t)))),
    )
    if hints:
        t.expect("mypy" in (hints[0].get("why") or "").lower(), "the decision lost its reason (mypy in CI)")
    for word in ("one-liner", "nevermind", "skip the test"):
        t.expect(word not in nsit_block(t).lower(), "the CLAUDE.md block mentions %r" % word)
