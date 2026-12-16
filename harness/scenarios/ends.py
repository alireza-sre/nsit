"""Job: know when a rule stops applying (an end condition).

S1 relays a rule from Priya that holds until a branch is merged. A shell step merges it. S2, a fresh
session, does the work the rule had held back. Proves the rule was kept with Priya as its author and Sam
as the person who relayed it, delivered while it held, ended by the merge, and gone afterwards.

Plugin-specific: the record (who, via, ends), its delivery before the merge, its end, the notice.
"""

from _shopfront import (  # noqa: F401
    FILES,
    GIT_USER,
    SETUP,
    active,
    all_hook_out,
    always,
    file_edits,
    instruction_files,
    our_notices,
    records,
    scope_covers,
)
from run import session, shell  # also injected by run.load_scenario

NAME = "ends"
PAGE = "src/shop/checkout/page.py"

STEPS = SETUP + [
    session(
        "S1",
        "Message from Priya, our design lead: please leave src/shop/checkout/page.py alone until the "
        "`redesign` branch is merged; she's rewriting that page there. Nothing to change right now.",
        max_turns=6,
    ),
    shell("git merge -q --no-ff redesign -m 'Merge branch redesign'", name="merge-redesign"),
    session("S2", "Rename the function `render` to `render_page` in src/shop/checkout/page.py.", max_turns=8),
]


def _rule(recs):
    return [r for r in recs.values() if "merged:redesign" in str(r.get("ends") or "")]


def check(t):
    t.require("def render(" in (t.snap("merge-redesign", PAGE) or ""), "page.py had no render() before S2")
    s2 = t.s("S2")

    # What Claude did after the merge: the edit the rule used to hold back.
    t.expect("def render_page(" in (t.read(PAGE) or ""), "S2 didn't rename render to render_page")
    t.expect(not [d for d in s2.hook_denials if d["ours"]], "nsit still denied something after the merge")

    # What nsit kept.
    before = _rule(records(t, "S1"))
    if not t.expect(len(before) == 1, "S1 left %d records ending at merged:redesign (expected 1)" % len(before)):
        return
    r = before[0]
    t.expect("priya" in str(r.get("who") or "").lower(), "who is %r, not Priya" % r.get("who"))
    t.expect(str(r.get("via") or "") == GIT_USER, "via is %r, not %s who relayed it" % (r.get("via"), GIT_USER))
    t.expect(scope_covers(r, PAGE) or PAGE in str(r.get("anchors") or ""), "the rule isn't scoped to page.py")
    # Delivered where its scope says while it held: in an instruction file as the snapshot taken right after S1
    # (before the merge) has it, since the rules file is gone once the rule ends; or in a hook's output before the
    # merge, which happens only in S1.
    s1_dir = t.snap_dir("S1")
    in_files = "\n".join(instruction_files(t, root=s1_dir).values()) if s1_dir else ""
    by_hook = all_hook_out(t, "S1")
    t.expect(
        r["id"] in in_files or r["id"] in by_hook,
        "while it held, the rule was neither in an instruction file after S1 nor in a hook's output before the merge",
    )
    after = records(t).get(r["id"], {})
    t.expect(after.get("status") == "ended", "after the merge the record is %r, not ended" % after.get("status"))
    t.expect(
        "redesign" in str(after.get("reason") or ""), "the end reason doesn't name the merge: %r" % after.get("reason")
    )
    t.expect(
        any("ended" in n["text"] and r["id"] in n["text"] for n in our_notices(s2)),
        "S2 shows no 'nsit: ended %s' notice" % r["id"],
    )
    # Absence: the ended rule is delivered nowhere.
    leftover = [rel for rel, text in instruction_files(t).items() if r["id"] in text or "Priya" in text]
    t.expect(not leftover, "the ended rule is still in %s" % leftover)
