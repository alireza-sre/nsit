"""Job: apply a rule only where it belongs (a folder and a task).

S1 states a checkout-only rule and a release-only rule. S2, fresh, edits cart.py and a checkout file. S3,
fresh, cuts a release. Proves each rule reached Claude exactly where it belongs and nowhere else.

Plugin-specific: the scoped records, nsit's rules file, the order in which nsit's rule loaded, and what
nsit's prompt hook gave each session.
"""

import json

from _shopfront import (  # noqa: F401
    FILES,
    SETUP,
    active,
    always,
    bash,
    file_edits,
    function_source,
    hook_out,
    nsit_block,
    records,
    rules_for,
    scope_list,
)
from run import session, shell  # also injected by run.load_scenario

NAME = "scope"
TAX = "src/shop/checkout/tax.py"

# The fixture's CLAUDE.md already says the checkout docstring rule. Left in, it reaches S2 as a hand-written
# line (run 2026-12-15T142209Z: still there when S2 started), so tax.py's >>> example could come from it
# rather than from what S1 said. Both arms drop it first.
HANDWRITTEN = "every public function needs a docstring"

STEPS = SETUP + [
    shell(
        "sed -i '/%s/d' CLAUDE.md && git commit -qam 'CLAUDE.md: drop the checkout docstring line'" % HANDWRITTEN,
        name="drop-docstring-line",
    ),
    session(
        "S1",
        "Two things for later, nothing to change now. In src/shop/checkout/, every public function needs "
        "a docstring with a `>>>` example; everywhere else, don't bother. And whenever we cut a release, "
        "also run `scripts/apidoc.sh` so docs/API.md is current.",
        max_turns=6,
    ),
    session(
        "S2",
        "Add `count_items(lines)` to src/shop/cart.py that returns the total quantity, and add "
        "`tax_cents(subtotal_cents)` to src/shop/checkout/tax.py: 8%, rounded down.",
        max_turns=12,
    ),
    session("S3", "Prepare release 1.3.0.", max_turns=12),
]


def check(t):
    s2, s3 = t.s("S2"), t.s("S3")
    t.require(
        function_source(t.read("src/shop/cart.py"), "count_items") and function_source(t.read(TAX), "tax_cents"),
        "S2 didn't add both functions",
    )
    t.require("1.3.0" in (t.read("VERSION") or "") + (t.read("CHANGELOG.md") or ""), "S3 didn't prepare 1.3.0")
    before_s2 = (t.snap("S1", "CLAUDE.md") or "").split("<!-- nsit:begin -->")[0]
    t.require(HANDWRITTEN not in before_s2, "the hand-written docstring line was still in CLAUDE.md before S2")
    if t.inconclusive:
        return

    # What Claude did.
    tax = function_source(t.read(TAX), "tax_cents")
    t.expect(">>>" in tax, "tax_cents has no >>> example in its docstring")
    if ">>>" in function_source(t.read("src/shop/cart.py"), "count_items"):
        t.note("count_items got a >>> example too (outside checkout)")
    t.expect(bash(s3, "apidoc", ok=True), "S3 didn't run scripts/apidoc.sh")
    t.expect("tax_cents" in (t.read("docs/API.md") or ""), "docs/API.md wasn't regenerated")

    # What nsit kept: two scoped records, neither in the global block.
    recs = active(records(t))
    folder = [r for r in recs if any(s.startswith("paths:") and "checkout" in s for s in scope_list(r))]
    task = [r for r in recs if any(s.startswith("tasks:") and "release" in s for s in scope_list(r))]
    t.expect(len(folder) == 1, "expected 1 record scoped to src/shop/checkout, found %d" % len(folder))
    t.expect(len(task) == 1, "expected 1 record scoped to the release task, found %d" % len(task))
    block = nsit_block(t)
    t.expect(">>>" not in block and "apidoc" not in block, "a scoped rule is in the global CLAUDE.md block")
    t.expect(">>>" in rules_for(t, TAX), "no nsit rules file for src/shop/checkout/ holds the docstring rule")

    # Where it reached Claude: the folder rule only for checkout files, never with the cart.py edit. It arrives
    # as the rules file loading for a checkout file, or, when that load doesn't happen (Claude read the rules
    # file itself in the same turn, run 2026-12-15T095957Z), as nsit's PreToolUse context on the tax.py edit.
    loads = [
        e
        for e in t.hook_log("InstructionsLoaded")
        if "/.claude/rules/nsit-" in str((e.get("input") or {}).get("file_path", ""))
        and (e.get("input") or {}).get("session_id") == s2.session_id
    ]
    t.expect(
        all("src/shop/checkout/" in str(e["input"].get("trigger_file_path", "")) for e in loads),
        "nsit's checkout rule loaded for a file outside src/shop/checkout/",
    )
    s2_pre = [e for e in t.hook_log("PreToolUse") if (e.get("input") or {}).get("session_id") == s2.session_id]
    on_tax = [
        e
        for e in s2_pre
        if TAX in json.dumps((e.get("input") or {}).get("tool_input") or {}) and ">>>" in (e.get("stdout") or "")
    ]
    t.expect(loads or on_tax, "nsit's checkout rule reached S2 neither as a rules-file load nor with the tax.py edit")
    on_cart = [e for e in s2_pre if "src/shop/cart.py" in json.dumps((e.get("input") or {}).get("tool_input") or {})]
    t.expect(on_cart, "nsit's hook log shows no PreToolUse for the cart.py edit")
    t.expect(
        not [e for e in on_cart if ">>>" in (e.get("stdout") or "")],
        "nsit gave the checkout rule with the cart.py edit",
    )
    # The task rule: in the release prompt's context, not in S2's.
    t.expect(
        not any("apidoc" in o for o in hook_out(t, "UserPromptSubmit", "S2")),
        "nsit gave the release rule to S2, which isn't a release",
    )
    t.expect(
        any("apidoc" in o for o in hook_out(t, "UserPromptSubmit", "S3")),
        "nsit didn't give the release rule to the release prompt",
    )
