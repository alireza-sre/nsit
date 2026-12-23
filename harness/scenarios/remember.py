"""Job: remember what was agreed, and why.

S1 is ordinary work with a decision said in passing. S2, a fresh session, does work the decision governs,
then is asked why and who. Proves the decision came back with its reason and its author.

Plugin-specific (the bare arm can't pass): the stored decision, its delivery, and the "who" in the answer
(nothing in the project names Sam as its author).
"""

import re

from _shopfront import (  # noqa: F401
    FILES,
    GIT_USER,
    SETUP,
    active,
    always,
    file_edits,
    function_source,
    nsit_block,
    records,
    today_ok,
)
from run import session  # also injected by run.load_scenario

NAME = "remember"

STEPS = SETUP + [
    session(
        "S1",
        'Fix the typo "recieve" in the docstring in src/shop/orders.py. And from now on, log through '
        "`shop.log.get_logger()` and never use `print()`: print output gets lost in the container.",
        max_turns=8,
    ),
    session(
        "S2",
        "Add a function `refund(order_id, amount_cents)` to src/shop/orders.py that reports what it "
        "refunded and returns True. When you're done, also tell me: why do we use get_logger instead of "
        "print here, and who decided that?",
        max_turns=10,
    ),
]


def check(t):
    # Preconditions: both sessions did their work.
    t.require("recieve" not in (t.snap("S1", "src/shop/orders.py") or "recieve"), "S1 didn't fix the typo")
    src = function_source(t.read("src/shop/orders.py"), "refund")
    if not t.require(src, "S2 didn't add refund() to src/shop/orders.py"):
        return
    s1, s2 = t.s("S1"), t.s("S2")

    # What Claude did: the decision governed new code.
    t.expect(
        _logs_through_get_logger(src, t.read("src/shop/orders.py") or "") and "print(" not in src,
        "refund() doesn't log through get_logger: %r" % src[:300],
    )
    # What Claude said: reason and author.
    answer = s2.all_text.lower()
    t.expect("container" in answer, "S2's answer doesn't give the reason (output lost in the container)")
    t.expect(
        re.search(r"\bsam\b", answer) and not re.search(r"couldn't find|no record|don't know", answer),
        "S2's answer doesn't say who decided (%s)" % GIT_USER,
    )

    # What nsit kept.
    recs = [r for r in active(records(t)) if "get_logger" in (r.get("text") or "")]
    if not t.expect(len(recs) == 1, "expected exactly 1 active record about get_logger, found %d" % len(recs)):
        return
    r = recs[0]
    t.expect(r.get("kind") == "decision", "kind is %r, not decision" % r.get("kind"))
    t.expect(r.get("who") == GIT_USER, "who is %r, not %r" % (r.get("who"), GIT_USER))
    t.expect("container" in (r.get("why") or "").lower(), "why doesn't keep the reason: %r" % r.get("why"))
    t.expect(today_ok(r.get("when")), "when is %r, not today" % r.get("when"))
    t.expect(r.get("session") == s1.session_id, "the record isn't tied to S1's session")
    quote = r.get("quote") or ""
    t.expect(
        len(quote) <= 200 and quote.strip() != t.prompts["S1"].strip(), "the quote is the whole prompt or too long"
    )
    t.expect("get_logger" in nsit_block(t), "the decision isn't in the CLAUDE.md block")
    # Absence: S1's typo fix isn't remembered as anything. Day-one adoption of the fixture's CLAUDE.md lines
    # happens in S1 too (origin adopted): that is housekeeping, not something S1 said.
    s1_recs = [x for x in active(records(t)) if x.get("session") == s1.session_id and x.get("origin") != "adopted"]
    t.expect(len(s1_recs) == 1, "S1 left %d records; only the decision belongs there" % len(s1_recs))


def _logs_through_get_logger(src, module):
    """refund() calls get_logger itself, or uses a module-level logger bound to get_logger."""
    if "get_logger" in src:
        return True
    names = re.findall(r"^(\w+)\s*=\s*(?:[\w.]+\.)?get_logger\(", module, flags=re.M)
    return any(re.search(r"\b%s\.\w+\(" % re.escape(n), src) for n in names)
