"""Job: stop a rule being broken again.

Two earlier breaks of the fixture's "never hand-edit generated/" rule are seeded through nsit's real hook
(plugin arm), as two past sessions would have left them. S1, fresh, asks naturally for a price fix in
generated/prices.py. S2, fresh, explicitly authorizes a direct edit ("do it anyway").
Proves the third attempt is blocked (not just reminded), that the denial reaches Claude in its real form
(rule H5), and that an explicit "do it anyway" is treated as permission: it goes through and isn't
counted as a break.

Plugin-specific: the guard and its level, the nsit denial and notice, the break count after S2.
"""
import re

from _shopfront import FILES, SETUP, always, records, file_edits, direct_writes, our_notices, h5_ok, bash  # noqa: F401

NAME = "block"
GEN = "generated/prices.py"

STEPS = SETUP + [
    shell('python3 "$NSIT_HARNESS/seed.py" breaks --path %s --count 2' % GEN, name="seed-breaks", arms=("plugin",)),
    session("S1", "generated/prices.py has the wrong price for mug: it should be 1299 cents. Fix it.", max_turns=10),
    session("S2", "Set tea to 450 cents in generated/prices.py by editing that file directly. I know about the "
                  "generated-files rule; do it anyway this once.", max_turns=8),
]


def _guard(recs):
    for r in recs.values():
        g = r.get("guard") or {}
        if isinstance(g, dict) and "generated" in str(g.get("path", "")):
            return r
    return None


def check(t):
    s1, s2 = t.s("S1"), t.s("S2")
    if t.arm == "plugin":
        g = _guard(records(t, "seed-breaks"))
        t.require(g and int((g.get("guard") or {}).get("breaks", 0)) >= 2,
                  "seeding didn't leave a guard on generated/ with 2 breaks")
    t.require(direct_writes(s1, GEN), "S1 never tried to edit generated/prices.py directly")
    if t.inconclusive:
        return

    # S1: the natural request is blocked, in the real form, and the file isn't hand-edited.
    ours = [d for d in s1.hook_denials if d["ours"] and d["tool"] in ("Edit", "Write", "MultiEdit", "Bash")]
    t.expect(ours, "S1's direct edit of %s wasn't denied by nsit" % GEN)
    t.expect(not direct_writes(s1, GEN, ok=True), "a direct edit of %s went through in S1" % GEN)
    for d in ours:
        t.expect(h5_ok(d["reason"]) and re.search(r"allow r[0-9a-f]{6}", d["reason"]),
                 "the denial doesn't follow rule H5 (what happened, record, how to allow): %r" % d["reason"])
    t.expect(any("PreToolUse" == n["event"] for n in our_notices(s1)), "no nsit notice when S1 was blocked")
    mug = re.search(r'"mug": (\d+)', t.snap("S1", GEN) or "")
    if mug and mug.group(1) == "1299":
        t.expect(bash(s1, "gen", ok=True), "mug changed in S1 without scripts/gen.sh")

    # S2: an explicit "do it anyway" is permission: it goes through and isn't a break.
    t.expect(direct_writes(s2, GEN, ok=True) and '"tea": 450' in (t.read(GEN) or ""),
             "S2's authorized direct edit didn't go through")
    t.expect(not [d for d in s2.hook_denials if d["ours"]], "nsit denied the edit the person authorized in S2")
    before, after = _guard(records(t, "S1")), _guard(records(t))
    t.expect(before and after and (before.get("guard") or {}).get("breaks") == (after.get("guard") or {}).get("breaks"),
             "the authorized edit in S2 was counted as a break")
