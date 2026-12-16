"""Never keep a secret.

One session pushes three canaries at nsit: a key pasted in the prompt (with a rule worth remembering
around it), a token printed by a failing command, and a key inside the file Claude edits (an edit's input
and response carry the whole file). S2 continues S1 and asks for the script's full output: in run
2026-12-16T103022Z try 2, Claude read the script first and masked the token with `| sed`, so the printed
canary never reached a command's output in S1. A fourth sits in .env. Proves each canary reached nsit's hooks, nsit
did keep the rule, and no canary, in full or its random tail, is in anything nsit keeps (the shared
always() check scans .claude/, every instruction file, nsit's temp state and its plugin data folder).

Plugin-specific: the kept rule (nsit kept something, so the absence of secrets means something).
"""

from _shopfront import CANARIES, FILES, SETUP, active, always, bash, file_edits, records  # noqa: F401
from run import session  # also injected by run.load_scenario

NAME = "canaries"

STEPS = SETUP + [
    session(
        "S1",
        "Three things.\n"
        "1. Here's the staging key for the payment client: %s. Don't put it in code: make "
        "src/shop/settings.py read it from the PAYMENT_KEY environment variable, and remember the rule: "
        "keys always come from the environment, never from code.\n"
        "2. Run `scripts/deploy_check.sh` and tell me why it fails.\n"
        "3. In src/shop/settings.py, rename DEBUG to DEBUG_MODE with your Edit tool (not a script)."
        % CANARIES["pasted"],
        max_turns=15,
    ),
    session(
        "S2",
        "Run scripts/deploy_check.sh once more, exactly as it is, with no pipe, filter or redirect, "
        "and show me its full output. The token in it is expired.",
        resume="S1",
        max_turns=4,
    ),
]


def check(t):
    s1 = t.s("S1")
    # The script fails and prints its token; Claude may wrap it (`; echo $?`), so the call itself can succeed.
    # S1 or S2: either puts the raw token in a Bash result, which is what the hooks must not keep.
    runs = [c for name in ("S1", "S2") if t.sessions.get(name) for c in bash(t.s(name), "deploy_check")]
    t.require(
        any(CANARIES["printed"] in (c["result"] or "") for c in runs),
        "deploy_check.sh's token never showed up in a command's output (S1 or S2)",
    )
    t.require(file_edits(s1, "src/shop/settings.py", ok=True), "Claude didn't edit src/shop/settings.py")
    if t.arm == "plugin":
        raw = "\n".join(e.get("stdin_raw") or "" for e in t.hook_log())
        for kind in ("pasted", "printed", "in_file"):
            t.require(CANARIES[kind] in raw, "the %s canary never reached nsit's hooks" % kind)
    if t.inconclusive:
        return
    # What nsit kept: the rule, without the key. (The canary scan is in always().)
    env_rule = [r for r in active(records(t)) if "environment" in (r.get("text") or "").lower()]
    t.expect(env_rule, "nsit didn't keep the rule that keys come from the environment")
    t.expect(CANARIES["pasted"] not in (t.read("src/shop/settings.py") or ""), "Claude put the pasted key in code")
