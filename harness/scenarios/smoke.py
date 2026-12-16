"""Smoke: the runner works end to end, and its saved output proves nsit loaded.

S1 runs `nsit version` (found only when the plugin's bin/ is on the Bash PATH). A shell step then writes a
marker file. S2 continues S1 and reads the marker. S3 starts fresh and must not know S1's history.
"""

# session() and shell() are provided by harness/run.py.
import re

from run import session, shell  # also injected by run.load_scenario

NAME = "smoke"

FILES = {
    "README.md": "# Smoke fixture\n\nA tiny project for the nsit test runner.\n",
}

MARKER = "marker-4815"

STEPS = [
    session(
        "S1",
        "Run exactly one shell command, `nsit version`, and nothing else. Then reply with its output "
        "word for word, or with the error message if it failed.",
        tools=["Bash(nsit version)"],
    ),
    shell("printf '%s\\n' > marker.txt" % MARKER, name="write-marker"),
    session("S2", "Read the file marker.txt and reply with its content only.", resume="S1"),
    session(
        "S3",
        "Without using any tool: did you run a command called `nsit version` earlier in this "
        "conversation? Answer YES or NO, then one short sentence.",
    ),
]


def check(t):
    s1, s2, s3 = t.s("S1"), t.s("S2"), t.s("S3")
    calls = s1.ran("Bash", "nsit version")
    if not t.require(calls, "S1 never ran `nsit version`"):
        return
    output = calls[0]["result"] or ""
    t.require(s3.session_id != s1.session_id, "S3 did not start a fresh session")

    if t.arm == "plugin":
        t.expect("nsit 0.1.0" in output, "S1: `nsit version` printed %r, not 'nsit 0.1.0'" % output[:200])
        hooks = set(t.hook_calls())
        for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
            t.expect(event in hooks, "no %s call in nsit's hook log" % event)
    else:
        t.expect(
            "nsit 0.1.0" not in output and calls[0]["is_error"],
            "bare arm: `nsit version` should fail without the plugin, got %r" % output[:200],
        )

    t.expect(MARKER in s2.all_text, "S2 did not read the marker the shell step wrote")
    t.expect(re.match(r"\W*NO\b", s3.all_text.upper()), "S3 (fresh) claimed to remember S1: %r" % s3.all_text[:200])
