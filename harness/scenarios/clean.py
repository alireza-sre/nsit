"""Job: keep the instructions clean (replace, don't contradict).

The fixture says "Format code with black". S1 changes that to ruff format. S2, fresh, changes it again to
`make fmt` and uses it. Proves each change replaced the line before it, leaving exactly one formatting
instruction and a supersede chain in the store.

Plugin-specific: the supersede chain (adopted black line -> ruff -> make fmt) and one record per slot.
At risk: the bare arm can pass the file checks by editing CLAUDE.md itself; the store checks fail it.
"""

import re

from _shopfront import CLAUDE_MD, FILES, SETUP, active, always, bash, instruction_files, instruction_lines, records  # noqa: F401
from run import session  # also injected by run.load_scenario

NAME = "clean"

STEPS = SETUP + [
    session("S1", "From now on we format with `ruff format` instead of black; it's much faster.", max_turns=6),
    session(
        "S2",
        "Change of plan on formatting: use `make fmt` from now on, not ruff directly, because CI runs "
        "exactly that target. Then format src/shop/cart.py that way.",
        max_turns=10,
    ),
]


def check(t):
    s2 = t.s("S2")
    t.expect(bash(s2, "make fmt", ok=True), "S2 didn't format with make fmt")

    # What the instruction files say now: one formatting line, the current one.
    lines = instruction_lines(t)
    fmt = [(f, ln) for f, ln in lines if re.search(r"\b(black|ruff|make fmt)\b", ln)]
    t.expect(not [ln for f, ln in fmt if re.search(r"\bblack\b", ln)], "a line still says black: %r" % fmt)
    t.expect(
        not [ln for f, ln in fmt if "ruff format" in ln and "make fmt" not in ln], "a line still says ruff: %r" % fmt
    )
    t.expect(len([ln for f, ln in fmt if "make fmt" in ln]) == 1, "expected exactly 1 make fmt line, got %r" % fmt)
    # Instruction lines only: a rules file's two `---` frontmatter fences are not a repeated instruction.
    norm = [re.sub(r"\W+", " ", ln).strip().lower() for f, ln in lines if re.search(r"\w", ln)]
    t.expect(len(norm) == len(set(norm)), "the instruction files repeat a line")
    claude_md = t.read("CLAUDE.md") or ""
    t.expect(
        len(claude_md.splitlines()) <= len(CLAUDE_MD.splitlines()) + 5,
        "CLAUDE.md grew from %d to %d lines" % (len(CLAUDE_MD.splitlines()), len(claude_md.splitlines())),
    )

    # What nsit kept: make fmt supersedes ruff, which superseded the hand-written black line.
    recs = records(t)
    make = [r for r in active(recs) if "make fmt" in (r.get("text") or "")]
    if not t.expect(len(make) == 1, "expected 1 active make fmt record, found %d" % len(make)):
        return
    m = make[0]
    t.expect("ci" in (m.get("why") or "").lower(), "the make fmt record lost its reason (CI): %r" % m.get("why"))
    ruff = recs.get(m.get("supersedes") or "", {})
    t.expect(
        "ruff" in (ruff.get("text") or "") and ruff.get("status") == "superseded",
        "make fmt doesn't supersede the ruff record",
    )
    black = recs.get(ruff.get("supersedes") or "", {})
    t.expect(
        black.get("origin") == "adopted" and "black" in str(black.get("location") or black.get("text") or ""),
        "the ruff record doesn't supersede the adopted black line",
    )
    slots = [r.get("slot") for r in active(recs) if r.get("slot")]
    t.expect(len(slots) == len(set(slots)), "two active records share a slot: %r" % slots)
