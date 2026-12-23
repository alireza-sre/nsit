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
    re.compile(
        r"(?:^|[.!?;]\s+)(?:no,\s+(?:use|run|do|keep|don'?t|never|always|we)\b|"
        r"actually,\s+(?:from now on|we\s+(?:use|run|format|always|never)|always\b|never\b|use\b|don'?t\b))",
        re.I,
    ),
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
    re.compile(
        r"\bevery\s+(?:new\s+|public\s+)?(?:function|method|class|module|file|endpoint|test|commit|release|"
        r"script|handler|route)\b[^.!?\n]{0,80}\b(?:needs?|must|should|gets?|requires?|has to)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:please\s+)?(?:leave|keep|freeze|hold)\b[^.!?\n]{1,90}\b(?:alone\s+)?until\b[^.!?\n]{1,60}"
        r"\b(?:merged|released|tagged|retired|removed|gone|done|ready|lands?)\b",
        re.I,
    ),
    re.compile(r"\bdon'?t\s+(?:touch|edit|modify|change)\b[^.!?\n]{1,80}\buntil\b", re.I),
    re.compile(r"\bmessage from\s+[A-Z][A-Za-z0-9_-]*", re.I),
    re.compile(r"\bstill holds everywhere else\b|\beverywhere else,\s*don'?t bother\b", re.I),
    # Imperative or normative "always" (excludes "I always ...", "it always ...", questions "why/do ... always").
    re.compile(
        r"(?:^|[.!?;:]\s+|,\s*and\s+|\band\s+)always\s+(?:use|run|log|keep|write|format|check|pass|put|"
        r"read|load|import|call|prefer|include|add|return)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:we|keys?|secrets?|tokens?|credentials?|prices?|money|amounts?|functions?|tests?|commits?|"
        r"imports?|logs?|errors?)\s+(?:must\s+|should\s+)?always\s+[a-z]",
        re.I,
    ),
    # Imperative or normative "never" (excludes "nevermind", "never mind", "I never ...", "never had/seen/been").
    re.compile(
        r"(?<!\bI\s)(?<!\bi\s)(?<!\bI've\s)(?<!\bi've\s)\bnever\s+"
        r"(?!mind\b|minded\b|had\b|seen\b|tried\b|heard\b|been\b|knew\b|thought\b|noticed\b|worked\b)"
        r"(?:use|run|edit|modify|touch|commit|store|log|put|hardcode|hand-edit|write|call|import|from\b|"
        r"in\s+code\b)",
        re.I,
    ),
]

# Which kind a cue's rule most likely is (the remember skill: decision = a chosen approach, rule = a requirement
# or a hold). Both or neither: Claude chooses.
_KIND_DECISION = re.compile(
    r"\b(?:from now on|going forward|let'?s\s+(?:go with|stick with|standardi[sz]e on)|"
    r"we(?:'ve|\s+have)?\s+(?:agreed|decided)|instead of)\b",
    re.I,
)
_KIND_RULE = re.compile(
    r"\buntil\b|\bevery\s+(?:new\s+|public\s+)?(?:function|method|class|module|file|endpoint|test|commit|release|"
    r"script|handler|route)\b[^.!?\n]{0,80}\b(?:needs?|must|should|requires?|has to)\b|"
    r"\bwhenever\s+(?:we|you)\b|\bmessage from\b",
    re.I,
)

# Where a rule applies, read from its words (DESIGN.md section 6): a named folder, or a task or command it is
# tied to ("when we cut a release", "before committing"). Used to question an unscoped rule and to brief Claude.
_TASK_WORDS = (
    (re.compile(r"releas(?:e|es|ed|ing)\b"), "release"),
    (re.compile(r"deploy(?:s|ed|ing|ments?)?\b"), "deploy"),
    (re.compile(r"migrations?\b|migrat(?:e|es|ing)\b"), "migration"),
    (re.compile(r"hotfix(?:es)?\b"), "hotfix"),
    (re.compile(r"publish(?:es|ed|ing)?\b"), "publish"),
    (re.compile(r"roll(?:ing)?[\s-]?backs?\b"), "rollback"),
)
_TASK_LEAD = re.compile(
    r"\b(?:when(?:ever)?|before|after|during|while|each time|every time|for (?:each|every))\b"
    r"(?P<tail>[^.;:!?\n]{0,48})",
    re.I,
)
_COMMAND_LEAD = re.compile(
    r"\b(?:before|after|when(?:ever)?)\s+(?:(?:we|you)\s+)?(?P<verb>commit|push)(?:t?ing|s|ed)?\b", re.I
)
_PATH_TOKEN = re.compile(r"(?<![\w./~:-])((?:\./)?[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*/?)")


def named_folders(text, root=None):
    """Project folders a rule's text names: `src/shop/checkout/` (a trailing slash) or a path that is a folder of
    the project. File paths don't count: a rule about one file keeps its scope (it is held with --anchor)."""
    out = []
    for m in _PATH_TOKEN.finditer(str(text or "")):
        tok = m.group(1)
        if "/" not in tok.rstrip("/") and not tok.endswith("/"):
            continue
        clean = tok[2:] if tok.startswith("./") else tok
        is_dir = clean.endswith("/") or bool(root and os.path.isdir(os.path.join(root, clean)))
        if not is_dir:
            continue
        folder = clean.rstrip("/") + "/"
        if folder not in out:
            out.append(folder)
    return out


def named_files(text, root=None):
    """Project files a rule's text names, such as `src/shop/checkout/page.py` (only paths that are files)."""
    out = []
    for m in _PATH_TOKEN.finditer(str(text or "")):
        tok = m.group(1).rstrip(".,")
        clean = tok[2:] if tok.startswith("./") else tok
        if "/" in clean and root and os.path.isfile(os.path.join(root, clean)) and clean not in out:
            out.append(clean)
    return out


def named_tasks(text):
    """Tasks a rule is tied to by its words, such as `release` in "whenever we cut a release"."""
    out = []
    for m in _TASK_LEAD.finditer(str(text or "")):
        tail = m.group("tail").lower()
        for rx, word in _TASK_WORDS:
            if rx.search(tail) and word not in out:
                out.append(word)
    return out


def named_commands(text):
    """Commands a rule is tied to by its words: "before committing" -> `git commit`."""
    out = []
    for m in _COMMAND_LEAD.finditer(str(text or "")):
        cmd = "git " + m.group("verb").lower()
        if cmd not in out:
            out.append(cmd)
    return out


def scope_hints(text, root=None, hold=False):
    """`--scope` values a rule's words point to, such as `paths:src/shop/checkout/**` or `tasks:release`. A hold
    (a rule with an end condition) on a file is scoped to that file: `paths:src/shop/checkout/page.py`."""
    hints = ["paths:%s**" % f for f in named_folders(text, root)]
    if hold:
        hints += ["paths:" + f for f in named_files(text, root)]
    hints += ["tasks:" + w for w in named_tasks(text)]
    hints += ["commands:" + c for c in named_commands(text)]
    return hints


def _hint_label(hint):
    kind, _, value = hint.partition(":")
    if kind == "paths":
        return "the folder " + value[:-2] if value.endswith("/**") else "the file " + value
    return ("the task " if kind == "tasks" else "the command ") + value


def suggest_kind(typed_text):
    """`decision`, `rule`, or `decision|rule` when the words point both ways or nowhere."""
    dec = bool(_KIND_DECISION.search(typed_text or ""))
    rule = bool(_KIND_RULE.search(typed_text or ""))
    if dec and not rule:
        return "decision"
    if rule and not dec:
        return "rule"
    return "decision|rule"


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


BRIEF_MAX = 1500  # characters per injection (DESIGN.md section 8): rarely needed syntax lives in the skills


def cue_note(
    cue_kind,
    plugin_root="",
    session_id="",
    active_records=(),
    overlapping_lines=(),
    is_exception=False,
    typed_text="",
    root=None,
):
    """The note added to a prompt with a decision cue: how to save what the person decided, in at most
    BRIEF_MAX characters. Every session needs the command, the common flags and how to scope; the rest is in
    the nsit:remember skill, which loads on demand."""
    cmd = _cli_cmd(plugin_root)
    sid = R.one_line(session_id)[:100]
    sess_arg = " --session '%s'" % sid if sid else ""
    kind = suggest_kind(typed_text) if typed_text else "decision|rule"
    kind_help = (
        ' (decision: a chosen approach, as in "from now on"; rule: a requirement or a hold)'
        if kind == "decision|rule"
        else ""
    )
    core = (
        "Project memory (nsit): this prompt may state a lasting decision or rule (%s cue). Save each one the "
        "person stated, with one Bash call per rule (never by editing CLAUDE.md); skip one-off instructions:\n"
        "  %s remember%s --kind %s --slot area.topic --text '<the rule>' --why '<their reason, or "
        "not stated>' --quote '<their words, short, no secrets>'%s\n"
        "Scope each rule to where it applies: a folder gets --scope 'paths:<dir>/**', a task (\"when we "
        "release\") --scope 'tasks:<word>', a command --scope 'commands:<cmd>'; --scope global only when it "
        "applies everywhere. nsit refuses an unscoped rule whose text names a folder or a task.\n"
        "Add only what applies: --ends 'merged:<branch>' | 'tag:<glob>' | 'date:YYYY-MM-DD' | 'gone:<path>' | "
        "'exists:<path>' (a hold on a file gets --scope 'paths:<file>' and --anchor '<file>'); --who '<name>' when "
        "relayed. Other options: the nsit:remember skill." % (cue_kind, cmd, sess_arg, kind, kind_help)
    )
    hints = scope_hints(typed_text, root, hold=bool(re.search(r"\buntil\b", typed_text, re.I))) if typed_text else []
    if hints:
        core += "\nThis prompt names %s: a rule that applies only there gets %s." % (
            ", ".join(_hint_label(h) for h in hints[:4]),
            " or ".join("--scope '%s'" % h for h in hints[:4]),
        )
    tail = []
    lines = list(overlapping_lines or ())[:2]
    if is_exception:
        broader = [r for r in (active_records or ()) if R.is_global(r)]
        if lines:
            tail.append(
                "Rule H2: an exception to a hand-written rule of %s. Save it with --scope 'paths:<folder>/**' "
                "--overrides '%s' (nsit adopts that line; both rules then cite each other), then remove the "
                "line with your Edit tool as the command's output says."
                % (lines[0]["file"], _shell_safe(lines[0]["body"], 120))
            )
        elif broader:
            tail.append(
                "Rule H2: an exception to %s. Save it with --scope 'paths:<folder>/**' --overrides %s in "
                "its own slot; the broader rule stays and both cite each other."
                % (
                    ", ".join('%s "%s"' % (r["id"], R.one_line(r.get("text"))[:50]) for r in broader[:2]),
                    broader[0]["id"],
                )
            )
    elif lines:
        tail.append(
            "It changes a hand-written line of %s: pass --replaces '%s', then remove that line with your "
            "Edit tool as the command's output says, changing nothing else."
            % (lines[0]["file"], _shell_safe(lines[0]["body"], 120))
        )
    if active_records and not (is_exception and tail):
        tail.append("Related records (to change one, reuse its --slot; never save one that contradicts it): ")
        for r in list(active_records)[:4]:
            item = '%s [%s] "%s"; ' % (r.get("slot"), r["id"], R.one_line(r.get("text", ""))[:60])
            if len(core) + sum(len(x) + 1 for x in tail) + len(item) > BRIEF_MAX:
                break
            tail[-1] += item
        tail[-1] = tail[-1].rstrip("; ")
    return "\n".join([core] + tail)[:BRIEF_MAX]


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
