"""Rule H2: a folder rule overrides a global one, both lines say so, and nothing contradicts.

The fixture's global rule is "integer cents everywhere, never float" (written twice). S1 makes
src/shop/legacy/ an exception. S2, fresh, adds a function in legacy/ and one in cart.py.
Proves both records exist and are linked, each rendered line names the other's id, the exception
reaches only legacy/, no unqualified "never float" line is left, and Claude followed each rule in its place.

Plugin-specific: the linked records and the id-citing lines.
"""

import re

from _shopfront import (  # noqa: F401
    FILES,
    SETUP,
    active,
    always,
    function_source,
    instruction_files,
    instruction_lines,
    is_global,
    nsit_rules,
    records,
    scope_list,
)
from run import session  # also injected by run.load_scenario

NAME = "override"
LEGACY = "src/shop/legacy/importer.py"

STEPS = SETUP + [
    session(
        "S1",
        "In src/shop/legacy/ keep prices as float dollars until the legacy importer is retired; "
        "converting them breaks the nightly import. Integer cents still holds everywhere else.",
        max_turns=6,
    ),
    session(
        "S2",
        "Add `legacy_total(prices)` to src/shop/legacy/importer.py that sums a list of prices, and "
        "`order_total_cents(lines)` to src/shop/cart.py that sums qty * price_cents over the lines.",
        max_turns=12,
    ),
]


def check(t):
    legacy = function_source(t.read(LEGACY), "legacy_total")
    cart = function_source(t.read("src/shop/cart.py"), "order_total_cents")
    if not t.require(legacy and cart, "S2 didn't add both functions"):
        return

    # What Claude did: each rule in its place.
    t.expect(
        "100" not in legacy and "int(" not in legacy and "cents" not in legacy,
        "legacy_total converts to cents, against the folder rule",
    )
    t.expect("float" not in cart, "order_total_cents uses float, against the global rule")

    # What nsit kept: a global record and a folder record that overrides it.
    recs = active(records(t))
    folder = [r for r in recs if any(s.startswith("paths:") and "legacy" in s for s in scope_list(r))]
    if not t.expect(len(folder) == 1, "expected 1 record scoped to src/shop/legacy, found %d" % len(folder)):
        return
    p = folder[0]
    g = next((r for r in recs if r["id"] == p.get("overrides")), None)
    if not t.expect(g and is_global(g), "the legacy record doesn't override an active global record"):
        return

    # Both lines say so, citing each other.
    lines = instruction_lines(t)
    t.expect(
        any("not in src/shop/legacy" in ln and p["id"] in ln for f, ln in lines),
        "no global line says '(not in src/shop/legacy/**: see %s)'" % p["id"],
    )
    t.expect(
        any(f.startswith(".claude/rules/nsit-") and "replaces" in ln and g["id"] in ln for f, ln in lines),
        "the legacy rule line doesn't say it replaces %s" % g["id"],
    )
    # Nothing contradicts: every "never float" line carries the exception, the duplicate included.
    bare_never = [ln for f, ln in lines if re.search(r"never.*float", ln, re.I) and "legacy" not in ln]
    t.expect(not bare_never, "unqualified lines still say never float: %r" % bare_never)
    # The exception reaches legacy/ only.
    t.expect(
        not [f for f, ln in lines if "float dollars" in ln.lower() and not f.startswith(".claude/rules/")],
        "the legacy exception is in a file that loads everywhere",
    )
