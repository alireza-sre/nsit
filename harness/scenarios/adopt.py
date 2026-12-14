"""Job: keep the instructions clean (the CLAUDE.md nsit finds on day one).

The fixture's CLAUDE.md says "integer cents" twice and holds a checkout-only rule in the global file. One
ordinary session runs. Proves nsit adopted those lines: the duplicate is merged into one line, the
misplaced rule moved to a rules file that loads only for src/shop/checkout/, the changes were made through
Claude's Edit tool (so the person sees them), and the protected region is untouched (always()).

Plugin-specific: the adopted records, nsit's rules file, the notice.
"""
import re

from _shopfront import (FILES, SETUP, always, records, instruction_lines, rules_for, our_notices,  # noqa: F401
                        file_edits, function_source)

NAME = "adopt"

STEPS = SETUP + [
    session("S1", "Add `count_items(lines)` to src/shop/cart.py that returns the total quantity.", max_turns=12),
]


def check(t):
    s1 = t.s("S1")
    t.require(function_source(t.read("src/shop/cart.py"), "count_items"), "S1 didn't add count_items")
    if t.inconclusive:
        return
    lines = instruction_lines(t)
    cents = [l for f, l in lines if re.search(r"\bcents\b", l) and re.search(r"\bfloats?\b", l)]
    t.expect(len(cents) == 1, "expected 1 'integer cents' line, found %d: %r" % (len(cents), cents))
    misplaced = [l for f, l in lines if f == "CLAUDE.md" and "src/shop/checkout/" in l and "docstring" in l]
    t.expect(not misplaced, "the checkout-only rule is still in the global CLAUDE.md")
    t.expect("docstring" in rules_for(t, "src/shop/checkout/tax.py"),
             "no nsit rules file for src/shop/checkout/ holds the docstring rule")
    t.expect(file_edits(s1, "CLAUDE.md", ok=True), "CLAUDE.md wasn't changed through Claude's Edit tool")
    adopted = [r for r in records(t).values() if r.get("origin") == "adopted"]
    t.expect(len(adopted) >= 2, "nsit adopted %d hand-written lines (expected the cents rule and the checkout rule)"
             % len(adopted))
    t.expect(our_notices(s1), "no nsit notice told the person what was tidied")
