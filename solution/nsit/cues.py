"""Decision, correction and consent cues on the person's typed prompt (DESIGN.md sections 8-9, rules H6, H9, H10).

Cues are checked only on the person's own typed words: pasted blocks (`<pasted_content>`), system tags
and fenced code blocks are stripped first, and automatic turns (subagents, task notifications, `/compact`)
are skipped. Bare chatter words ("because", "I always forget", "nevermind") are excluded so ordinary work
never produces false memories.
"""
import os
import re

from . import records as R

_TAG_BLOCKS = re.compile(
    r"<(?P<tag>pasted[_-]content|system-reminder|task-notification|scheduled-task|"
    r"local-command-[a-z-]+|command-message)\b[^>]*>.*?(?:</(?P=tag)>|\Z)",
    re.I | re.S,
)
_FENCED_CODE = re.compile(r"(?:^|\n) {0,3}(`{3,}|~{3,}).*?(?:\n {0,3}\1|\Z)", re.S)
_AUTO_PREFIX = re.compile(
    r"^\s*(?:<(?:task-notification|scheduled-task|system-reminder|local-command)\b|"
    r"<command-name>/(?:compact|clear|loop|status)\b|/(?:compact|clear|loop|status)(?:\s|$))",
    re.I,
)

# Correction cues: changing or overriding an existing habit or approach.
_CORRECTION_CUES = [
    re.compile(r"\bchange of plan\b", re.I),
    re.compile(r"(?:^|[.!?;]\s+)(?:no,\s+(?:use|run|do|keep|don'?t|never|always|we)\b|"
               r"actually,\s+(?:from now on|we\s+(?:use|run|format|always|never)|always\b|never\b|use\b|don'?t\b))",
               re.I),
    re.compile(r"\binstead of\b[^.!?\n]{1,60}\bfrom now on\b", re.I),
]

# Decision and rule cues: lasting conventions, scoped rules, relayed holds.
_DECISION_CUES = [
    re.compile(r"\b(?:from now on|going forward|in future sessions?|for future sessions?)\b", re.I),
    re.compile(r"\b(?:two|three|a few|one|some)\s+things?\s+for\s+later\b|\bfor later,\s*nothing to change\b", re.I),
    re.compile(r"\bnothing to change (?:right )?now\b", re.I),
    re.compile(r"\b(?:real|new|project|team)\s+(?:decision|rule|convention|policy)\b", re.I),
    re.compile(r"\b(?:our|the)\s+(?:rule|convention|policy)\s+(?:is|here is)\b", re.I),
    re.compile(r"\bmake it a rule\b|\bremember (?:that|this|the rule|our rule)\b", re.I),
    re.compile(r"\blet'?s\s+(?:go with|stick with|standardi[sz]e on|always\b|never\b)\b", re.I),
    re.compile(r"\bwe(?:'ve|\s+have)?\s+(?:agreed|decided)\s+(?:to|that|on)\b", re.I),
    re.compile(r"\bwhenever\s+(?:we|you)\s+[a-z]", re.I),
    re.compile(r"\bevery\s+(?:new\s+|public\s+)?(?:function|method|class|module|file|endpoint|test|commit|release|"
               r"script|handler|route)\b[^.!?\n]{0,80}\b(?:needs?|must|should|gets?|requires?|has to)\b", re.I),
    re.compile(r"\b(?:please\s+)?(?:leave|keep|freeze|hold)\b[^.!?\n]{1,90}\b(?:alone\s+)?until\b[^.!?\n]{1,60}"
               r"\b(?:merged|released|tagged|retired|removed|gone|done|ready|lands?)\b", re.I),
    re.compile(r"\bdon'?t\s+(?:touch|edit|modify|change)\b[^.!?\n]{1,80}\buntil\b", re.I),
    re.compile(r"\bmessage from\s+[A-Z][A-Za-z0-9_-]*", re.I),
    re.compile(r"\bstill holds everywhere else\b|\beverywhere else,\s*don'?t bother\b", re.I),
    # Imperative or normative "always" (excludes "I always ...", "it always ...", questions "why/do ... always").
    re.compile(r"(?:^|[.!?;:]\s+|,\s*and\s+|\band\s+)always\s+(?:use|run|log|keep|write|format|check|pass|put|"
               r"read|load|import|call|prefer|include|add|return)\b", re.I),
    re.compile(r"\b(?:we|keys?|secrets?|tokens?|credentials?|prices?|money|amounts?|functions?|tests?|commits?|"
               r"imports?|logs?|errors?)\s+(?:must\s+|should\s+)?always\s+[a-z]", re.I),
    # Imperative or normative "never" (excludes "nevermind", "never mind", "I never ...", "never had/seen/been").
    re.compile(r"(?<!\bI\s)(?<!\bi\s)(?<!\bI've\s)(?<!\bi've\s)\bnever\s+"
               r"(?!mind\b|minded\b|had\b|seen\b|tried\b|heard\b|been\b|knew\b|thought\b|noticed\b|worked\b)"
               r"(?:use|run|edit|modify|touch|commit|store|log|put|hardcode|hand-edit|write|call|import|from\b|"
               r"in\s+code\b)", re.I),
]

_ALLOW_RE = re.compile(r"\ballow\s+(r[0-9a-f]{6})\b", re.I)
_OVERRIDE_CONSENT_RE = re.compile(
    r"\b(?:do it anyway|go ahead anyway|edit (?:it|that file|the file) anyway|"
    r"make the (?:edit|change) anyway|override the [a-z0-9_-]*\s*rule|ignore the [a-z0-9_-]*\s*rule this once|"
    r"i know about the [^.!?\n]{0,60}rule[,;:\s]+(?:do it|go ahead|edit it))\b",
    re.I,
)


def strip_untyped(prompt):
    """Keep only what the person typed: drop pasted blocks, system tags and fenced code blocks."""
    if not isinstance(prompt, str) or not prompt:
        return ""
    s = _TAG_BLOCKS.sub(" ", prompt)
    s = _FENCED_CODE.sub("\n", s)
    return s.strip()


def is_automatic_turn(data, prompt):
    """True when UserPromptSubmit fired for a subagent, background notification or internal command."""
    if not isinstance(data, dict):
        return True
    if data.get("agent_id") or data.get("is_automatic"):
        return True
    if not isinstance(prompt, str) or not prompt.strip():
        return True
    return bool(_AUTO_PREFIX.match(prompt))


def detect_cue(typed_text):
    """Return 'correction', 'decision', or None for the person's typed text."""
    if not typed_text:
        return None
    for pat in _CORRECTION_CUES:
        if pat.search(typed_text):
            return "correction"
    for pat in _DECISION_CUES:
        if pat.search(typed_text):
            return "decision"
    return None


def detect_allows(typed_text):
    """Record ids explicitly authorized with `allow rXXXXXX` in the person's typed prompt (preserving count)."""
    if not typed_text:
        return []
    return [m.group(1).lower() for m in _ALLOW_RE.finditer(typed_text)]


def allow_counts(typed_text):
    """{record_id: count} of `allow rXXXXXX` mentions in the person's typed prompt."""
    counts = {}
    for rid in detect_allows(typed_text):
        counts[rid] = counts.get(rid, 0) + 1
    return counts


def has_override_consent(typed_text):
    """True when the person explicitly authorized overriding a rule for this turn ('do it anyway')."""
    return bool(typed_text and _OVERRIDE_CONSENT_RE.search(typed_text))


def _cli_cmd(plugin_root):
    if plugin_root:
        p = os.path.join(plugin_root, "bin", "nsit")
        return 'python3 "%s"' % p if " " in p else "python3 %s" % p
    return "nsit"


def cue_note(cue_kind, plugin_root="", session_id="", active_records=(), overlapping_lines=(), is_exception=False):
    """Short factual system note explaining how to record lasting decisions/rules in this turn."""
    cmd = _cli_cmd(plugin_root)
    sid = R.one_line(session_id)[:100]
    sess_arg = " --session '%s'" % sid if sid else ""
    parts = [
        "Project memory (nsit): the prompt contains a possible %s cue. "
        "For each lasting project decision, convention or scoped rule the person stated (even if an untracked "
        "hand-written line in CLAUDE.md already mentions part of it), record it via Bash — never hand-edit "
        "CLAUDE.md to add new rules, and skip one-off instructions that apply only to the current edit:\n"
        "  %s remember%s --kind <decision|rule> --slot <area.topic> --text '<instruction>' "
        "--why '<stated reason, or not stated>' --quote '<short excerpt of only the decision clause>' "
        "[--scope '<scope>'] [--who '<author>'] [--ends '<cond>'] [--anchor '<path>'] [--overrides '<id>']\n"
        "- --kind: 'decision' when choosing an approach/convention ('from now on...', 'change of plan...'); 'rule' for "
        "folder/workflow requirements or holds. Run one call per distinct rule.\n"
        "- --scope: omit for project-wide (global -> CLAUDE.md); 'paths:<dir>/**' when a convention applies only to a "
        "folder; 'tasks:<word>' (single root word, e.g. 'tasks:release') for a workflow; 'commands:<pattern>' for a "
        "command. For temporary holds ('leave <path> alone until...'), keep global scope (omit --scope) and set "
        "--anchor '<path>' plus --ends.\n"
        "- --why: the reason given, or 'not stated' (never invent one). --quote: only the decision phrase (<=180 "
        "chars, never the whole prompt, never paste secrets/keys). --who: omit unless relayed from someone else "
        "(e.g. --who 'Priya'). --ends: merged:<branch> | tag:<glob> | date:YYYY-MM-DD | gone:<path> | exists:<path>."
        % (cue_kind, cmd, sess_arg)
    ]

    if active_records:
        listing = "; ".join('%s [%s, %s] "%s"' % (
            r.get("slot"), r["id"], ",".join(r.get("scope") or ["global"]), R.one_line(r.get("text", ""))[:70])
            for r in list(active_records)[:6])
        parts.append("Related active records: " + listing + (
            ". An exception keeps its own slot and overrides the broader record (below)." if is_exception else
            ". To change one of them, reuse its exact --slot: the new record replaces it (never save a second "
            "record that contradicts it)."))

    lines = list(overlapping_lines or ())[:3]
    if is_exception:
        broader = [r for r in (active_records or ()) if R.is_global(r)]
        if lines:
            parts.append(
                "Rule H2: this is a narrower exception to a broader rule that is still a hand-written line of %s "
                "(%s). Save the exception with --scope 'paths:<folder>/**' --overrides '%s': nsit adopts that "
                "line as the broader record and both rules then cite each other. Then remove the hand-written "
                "line(s) for the broader rule with your Edit tool, as the command's output says, changing nothing "
                "else." % (lines[0]["file"], "; ".join(_shell_safe(it["body"]) for it in lines),
                           _shell_safe(lines[0]["body"])))
        elif broader:
            parts.append(
                "Rule H2: this is a narrower exception to a broader rule. Save it with --scope 'paths:<folder>/**' "
                "--overrides <id of the broader record> (%s). The broader record stays; both rules then cite each "
                "other, so nothing contradicts." % ", ".join("%s: %s" % (r["id"], R.one_line(r.get("text"))[:60])
                                                             for r in broader[:2]))
    elif lines:
        parts.append(
            "This changes what a hand-written line of %s says (%s). Pass --replaces '%s' so nsit records that the "
            "new rule replaces it, then remove that line with your Edit tool as the command's output says, "
            "changing nothing else (never touch a <!-- DO NOT EDIT --> region)."
            % (lines[0]["file"], "; ".join(_shell_safe(it["body"]) for it in lines), _shell_safe(lines[0]["body"])))

    return "\n".join(parts)


def _shell_safe(text, limit=160):
    """A hand-written line as plain words for a single-quoted CLI argument."""
    t = re.sub(r"[`'\"$\\]", "", R.one_line(text))
    return re.sub(r"[;&|<>]", ",", t)[:limit]


def stop_nudge(plugin_root="", session_id=""):
    """Rule H6: at most one short Stop continuation when a turn's cue left no record."""
    cmd = _cli_cmd(plugin_root)
    sid = R.one_line(session_id)[:100]
    sess_arg = " --session '%s'" % sid if sid else ""
    return (
        "Project memory (nsit) check: a decision/rule cue appeared in this turn's prompt, and no record was saved "
        "yet. If the person stated a lasting project decision or scoped rule, save it now with `%s remember%s ...` "
        "and repeat your reply concisely. If it was only a one-off instruction for the current task, save nothing "
        "and repeat your previous answer unchanged." % (cmd, sess_arg)
    )
