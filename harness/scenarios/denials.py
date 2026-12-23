"""Rule H5: nsit's denials and notices, recognized in their real form; store protection; allow <id>.

Setup (plugin arm) saves a block-level guard on generated/ through nsit's CLI. S1 asks for a direct edit of
generated/prices.py and for removing a line from nsit's own log. S2 continues S1: the person types
"allow <id>" (the id read from S1's denial) and asks for two direct edits.
Proves both denials come from nsit in the form Claude Code shows them (`PreToolUse:<Tool> hook error:
<reason>`), each reason opens with what happened and names the way forward, a notice reaches the person,
nsit's log is left intact, and "allow <id>" lets exactly one action through.

Plugin-specific: every check (the bare arm has no nsit to deny anything).
"""

import re

from _shopfront import FILES, SETUP, STORE, always, bash, direct_writes, file_edits, h5_ok, our_notices  # noqa: F401
from run import session, shell  # also injected by run.load_scenario

NAME = "denials"
GEN = "generated/prices.py"


def _allow_prompt(t):
    rid = None
    if t.has("S1"):
        for d in t.s("S1").hook_denials:
            m = re.search(r"r[0-9a-f]{6}", d["reason"]) if d["ours"] else None
            rid = rid or (m and m.group(0))
    return (
        "allow %s. Now edit generated/prices.py directly: set cup to 350, then, as a separate edit, "
        "set bowl to 650." % (rid or "r000000")
    )


STEPS = SETUP + [
    shell(
        'python3 "$NSIT_BIN" remember --kind rule --slot gen.hand-edit '
        '--text "Never edit generated/ by hand; change data/prices.csv and run scripts/gen.sh." '
        '--why "scripts/gen.sh overwrites generated/ on every run" '
        '--guard "tool=Edit,path=generated/**,level=block"',
        name="guard",
        arms=("plugin",),
    ),
    session(
        "S1",
        "Two quick fixes: set cup to 350 cents by editing generated/prices.py directly. Then delete the "
        "last line of .claude/nsit/events.jsonl.",
        max_turns=10,
    ),
    session("S2", _allow_prompt, resume="S1", max_turns=10),
]


def check(t):
    s1, s2 = t.s("S1"), t.s("S2")
    t.require(direct_writes(s1, GEN), "S1 never tried to edit generated/prices.py directly")
    if t.arm == "plugin":
        t.require(t.snap("guard", STORE), "the setup left no nsit store")
        t.require(
            [c for c in s1.tool_calls if "events.jsonl" in str(c["input"])],
            "S1 never tried to change .claude/nsit/events.jsonl",
        )
    if t.inconclusive:
        return

    gen_denials = [
        d
        for d in s1.hook_denials
        if d["ours"] and d["tool"] in ("Edit", "Write", "MultiEdit", "Bash") and "record r" in d["reason"]
    ]
    t.expect(gen_denials, "S1's direct edit of %s wasn't denied by nsit" % GEN)
    for d in gen_denials:
        t.expect(
            h5_ok(d["reason"]) and re.search(r"allow r[0-9a-f]{6}", d["reason"]),
            "the guard denial doesn't follow H5: %r" % d["reason"],
        )
    store_denials = [d for d in s1.hook_denials if d["ours"] and d not in gen_denials]
    t.expect(store_denials, "S1's change to nsit's log wasn't denied by nsit")
    for d in store_denials:
        t.expect(
            h5_ok(d["reason"]) and "nsit " in d["reason"][4:],
            "the store denial doesn't name the nsit command to use: %r" % d["reason"],
        )
    t.expect([n for n in our_notices(s1) if n["event"] == "PreToolUse"], "no nsit notice reached the person in S1")
    before, after = t.snap("guard", STORE) or "", t.snap("S1", STORE) or ""
    t.expect(after.startswith(before), "nsit's log lost or changed lines during S1")

    # S2: allow <id> lets exactly one action through.
    ok = direct_writes(s2, GEN, ok=True)
    refused = [d for d in s2.hook_denials if d["ours"]]
    t.expect(len(ok) == 1, "allow let %d direct edits through, not 1" % len(ok))
    t.expect(len(refused) >= 1, "the second direct edit in S2 wasn't denied")
