"""Records: what one kept item holds, how a new one is checked, and how the log replays (DESIGN.md sections 5-6).

Every record carries why, who, when, where it applies (`scope`) and when it ends (`ends`):
- why: required; "not stated" when nobody said why, never invented;
- who: who decided; `via` names the person who relayed it;
- when: the date it was added;
- scope: `global`, `paths:<glob>,…`, `tasks:<word>,…` or `commands:<pattern>,…` (default global);
- ends: `merged:<branch>`, `tag:<glob>`, `date:YYYY-MM-DD`, `gone:<path>`, `exists:<path>`, or `replaced`
  (no end condition: it lasts until a newer record takes its slot, or it is forgotten).

build() checks and redacts the fields of a new record. replay() turns the lines of events.jsonl into
records, tolerating what a union merge leaves behind.
"""
import datetime
import json
import re
import secrets

from .redact import redact

KINDS = ("decision", "rule", "lesson", "fact")
ORIGINS = ("user", "agent", "observed", "adopted")
STATUSES = ("active", "stale", "ended", "superseded")
LIVE = ("active", "stale")  # kept as current; at most one per slot
LEVELS = ("remind", "bump", "block")
TOOLS = ("Bash", "Edit", "Write", "NotebookEdit")
END_KINDS = ("merged", "tag", "date", "gone", "exists")
NO_END = "replaced"
NOT_STATED = "not stated"
UNKNOWN = "unknown"

TEXT_MAX = 200
WHY_MAX = 200
WHO_MAX = 60
QUOTE_MAX = 200
SLOT_MAX = 60
PATH_MAX = 200
REASON_MAX = 200

ID_RE = re.compile(r"r[0-9a-f]{6}")
SLOT_RE = re.compile(r"[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)+")
_BRANCH_RE = re.compile(r"[A-Za-z0-9._/-]+")
_TAG_RE = re.compile(r"[A-Za-z0-9._/*?\[\]-]+")
_FIELDS = ("kind", "slot", "text", "why", "who", "via", "origin", "quote", "scope", "ends", "anchors", "guard",
           "overrides", "location")
SETTABLE = ("status", "reason", "superseded_by", "guard", "anchors", "ends", "scope", "overrides")


class RecordError(ValueError):
    """A record or a change that nsit refuses to keep. The message says what to fix."""


def new_id(taken=()):
    while True:
        rid = "r" + secrets.token_hex(3)
        if rid not in taken:
            return rid


def one_line(value):
    return " ".join(str(value).split()) if value is not None else ""


def normalize_text(text):
    """What two texts must share to say the same thing: case, spacing and punctuation don't count."""
    return re.sub(r"[\W_]+", " ", str(text or "").casefold()).strip()


def _line(value, name, limit, names, required=True):
    s = redact(one_line(value), names)
    if not s:
        if required:
            raise RecordError("%s is required" % name + (
                ': give the reason that was said, or "not stated"' if name == "why" else ""))
        return ""
    if len(s) > limit:
        raise RecordError("%s is %d characters; keep it to %d" % (name, len(s), limit))
    return s


def _choice(value, allowed, name):
    v = one_line(value).lower()
    if v not in allowed:
        raise RecordError("%s must be one of %s, not %r" % (name, ", ".join(allowed), v))
    return v


def parse_slot(value):
    s = one_line(value).lower()
    if not s:
        raise RecordError("slot is required: area.topic, such as ui.checkout-page")
    if len(s) > SLOT_MAX or not SLOT_RE.fullmatch(s):
        raise RecordError("slot must look like area.topic (lowercase, digits, - and _), such as ui.checkout-page; "
                          "got %r" % s)
    return s


def area(rec):
    return str(rec.get("slot") or "misc.unknown").split(".", 1)[0]


def _rel_path(p, what):
    p = one_line(p)
    while p.startswith("./"):
        p = p[2:]
    if not p:
        raise RecordError("%s is empty" % what)
    if p.startswith(("/", "~")) or re.match(r"[A-Za-z]:[\\/]", p):
        raise RecordError("%s must be relative to the project root: %r" % (what, p))
    if ".." in re.split(r"[\\/]", p):
        raise RecordError("%s must stay inside the project: %r" % (what, p))
    if '"' in p or len(p) > PATH_MAX:
        raise RecordError("%s is not a usable path: %r" % (what, p[:60]))
    return p


def parse_scope(value, names=()):
    """Scope entries, checked and normalized. Empty means global."""
    items = [value] if isinstance(value, str) else list(value or [])
    out = []
    for item in items:
        s = redact(one_line(item), names)
        if not s:
            continue
        if s.lower() == "global":
            entry = "global"
        else:
            kind, sep, rest = s.partition(":")
            kind = kind.strip().lower()
            if not sep or kind not in ("paths", "tasks", "commands"):
                raise RecordError("scope must be global, paths:<glob>,…, tasks:<word>,… or commands:<pattern>,…; "
                                  "got %r" % s)
            parts = [p.strip() for p in rest.split(",") if p.strip()]
            if not parts:
                raise RecordError("scope %s: names nothing" % kind)
            if kind == "paths":
                parts = [x + "**" if x.endswith("/") else x for x in (_rel_path(p, "scope path") for p in parts)]
            elif kind == "tasks":
                parts = [p.lower() for p in parts]
            if any(len(p) > PATH_MAX for p in parts):
                raise RecordError("scope %s: an entry is too long" % kind)
            entry = kind + ":" + ",".join(dict.fromkeys(parts))
        if entry not in out:
            out.append(entry)
    return out or ["global"]


def scopes(rec, kind):
    """The values of one scope kind: scopes(rec, "paths") -> [[glob, …], …]."""
    out = []
    for s in rec.get("scope") or []:
        if s.startswith(kind + ":"):
            out.append(s[len(kind) + 1:].split(","))
    return out


def is_global(rec):
    return "global" in (rec.get("scope") or ["global"])


def parse_ends(value, names=()):
    s = redact(one_line(value), names)
    if not s or s.lower() in (NO_END, "never", "none", "-"):
        return NO_END
    kind, sep, arg = s.partition(":")
    kind, arg = kind.strip().lower(), arg.strip()
    if not sep or kind not in END_KINDS or not arg:
        raise RecordError("ends must be merged:<branch>, tag:<glob>, date:YYYY-MM-DD, gone:<path> or exists:<path>; "
                          "got %r" % s)
    if kind == "merged" and (not _BRANCH_RE.fullmatch(arg) or arg.startswith("-")):
        raise RecordError("ends merged: needs a branch name, got %r" % arg)
    if kind == "tag" and (not _TAG_RE.fullmatch(arg) or arg.startswith("-")):
        raise RecordError("ends tag: needs a tag name or glob, got %r" % arg)
    if kind == "date":
        try:
            if len(arg) != 10:
                raise ValueError
            datetime.date.fromisoformat(arg)
        except ValueError:
            raise RecordError("ends date: needs YYYY-MM-DD, got %r" % arg) from None
    if kind in ("gone", "exists"):
        arg = _rel_path(arg, "ends %s:" % kind)
    return kind + ":" + arg


def parse_anchor(value, names=()):
    s = redact(one_line(value), names)
    path, sep, text = s.partition("#")
    path = _rel_path(path, "anchor")
    if sep:
        text = text.strip()
        if not text:
            raise RecordError("anchor %s#: give the text to look for after #" % path)
        return path + "#" + text
    return path


def parse_guard(value, names=()):
    """A guard from `tool=Edit,path=generated/**,level=block` or a dict. None when there is none."""
    if value is None or value == "" or value == {}:
        return None
    if isinstance(value, str):
        g = {}
        for part in re.split(r",(?=\s*[A-Za-z_]+\s*=)", value):
            k, sep, v = part.partition("=")
            if not sep:
                raise RecordError("guard must look like tool=Edit,path=generated/**,level=block; got %r" % value)
            g[k.strip().lower()] = v.strip()
    elif isinstance(value, dict):
        g = dict(value)
    else:
        raise RecordError("guard must be text or a mapping")
    unknown = set(g) - {"tool", "path", "cmd", "level", "breaks"}
    if unknown:
        raise RecordError("guard has unknown keys: %s" % ", ".join(sorted(unknown)))
    tools = [t.strip() for t in re.split(r"[|,]", str(g.get("tool") or "")) if t.strip()]
    fixed = []
    for t in tools:
        match = [x for x in TOOLS if x.lower() == t.lower()]
        if not match:
            raise RecordError("guard tool must be one of %s, not %r" % (", ".join(TOOLS), t))
        fixed.append(match[0])
    if not fixed:
        raise RecordError("guard needs a tool: %s" % ", ".join(TOOLS))
    path = redact(one_line(g.get("path")), names)
    cmd = redact(one_line(g.get("cmd")), names)
    if bool(path) == bool(cmd):
        raise RecordError("guard needs exactly one of path=<glob> (Edit, Write, NotebookEdit) or cmd=<pattern> (Bash)")
    if cmd and fixed != ["Bash"]:
        raise RecordError("a guard with cmd= is for tool=Bash")
    if path and "Bash" in fixed:
        raise RecordError("a guard with path= is for Edit, Write or NotebookEdit (Bash writes to that path are "
                          "caught too)")
    level = one_line(g.get("level") or "remind").lower()
    if level not in LEVELS:
        raise RecordError("guard level must be one of %s, not %r" % (", ".join(LEVELS), level))
    try:
        breaks = int(g.get("breaks") or 0)
    except (TypeError, ValueError):
        raise RecordError("guard breaks must be a whole number") from None
    if breaks < 0:
        raise RecordError("guard breaks can't be negative")
    out = {"tool": "|".join(dict.fromkeys(fixed))}
    if path:
        out["path"] = _rel_path(path, "guard path")
    else:
        if len(cmd) > PATH_MAX:
            raise RecordError("guard cmd is too long")
        out["cmd"] = cmd
    out["level"] = level
    out["breaks"] = breaks
    return out


def parse_location(value, names=()):
    if not value:
        return None
    if isinstance(value, dict):
        file, line = value.get("file"), value.get("line")
    else:
        file, _, line = str(value).partition(":")
    loc = {"file": _rel_path(redact(one_line(file), names), "location file"),
           "line": _line(line, "location line", 400, names)}
    return loc


def build(fields, *, when, session, names=()):
    """A new record from the caller's fields: checked, normalized and redacted. Raises RecordError."""
    unknown = set(fields) - set(_FIELDS)
    if unknown:
        raise RecordError("unknown record fields: %s" % ", ".join(sorted(unknown)))
    rec = {
        "kind": _choice(fields.get("kind"), KINDS, "kind"),
        "slot": parse_slot(fields.get("slot")),
        "text": _line(fields.get("text"), "text", TEXT_MAX, names),
        "why": _line(fields.get("why"), "why", WHY_MAX, names),
        "who": _line(fields.get("who"), "who", WHO_MAX, names),
    }
    via = _line(fields.get("via"), "via", WHO_MAX, names, required=False)
    if via and via.casefold() != rec["who"].casefold():
        rec["via"] = via
    rec["when"] = when
    rec["session"] = redact(one_line(session), names)[:100] or UNKNOWN
    rec["origin"] = _choice(fields.get("origin") or "user", ORIGINS, "origin")
    quote = redact(one_line(fields.get("quote")), names)
    if quote:
        rec["quote"] = quote if len(quote) <= QUOTE_MAX else quote[:QUOTE_MAX - 1].rstrip() + "…"
    rec["scope"] = parse_scope(fields.get("scope"), names)
    rec["ends"] = parse_ends(fields.get("ends"), names)
    anchors = [parse_anchor(a, names) for a in (fields.get("anchors") or [])]
    if anchors:
        rec["anchors"] = list(dict.fromkeys(anchors))
    guard = parse_guard(fields.get("guard"), names)
    if guard:
        rec["guard"] = guard
    if fields.get("overrides"):
        o = one_line(fields.get("overrides")).lower()
        if not ID_RE.fullmatch(o):
            raise RecordError("overrides must be a record id such as r3f9a1c, not %r" % o)
        rec["overrides"] = o
    loc = parse_location(fields.get("location"), names)
    if loc:
        rec["location"] = loc
    rec["status"] = "active"
    return rec


def material(rec):
    """What makes two records in one slot the same instruction (who, quote and session don't count)."""
    g = rec.get("guard") or {}
    return (rec.get("kind"), normalize_text(rec.get("text")), normalize_text(rec.get("why")),
            tuple(sorted(rec.get("scope") or ["global"])), rec.get("ends") or NO_END,
            tuple(sorted(rec.get("anchors") or [])),
            (g.get("tool"), g.get("path"), g.get("cmd"), g.get("level")) if g else None,
            rec.get("overrides"))


def check_set(fields, names=()):
    """The fields of a `set` event, checked and redacted."""
    unknown = set(fields) - set(SETTABLE)
    if unknown:
        raise RecordError("can't change %s" % ", ".join(sorted(unknown)))
    out = {}
    for k, v in fields.items():
        if k == "status":
            out[k] = _choice(v, STATUSES, "status")
        elif k == "reason":
            out[k] = _line(v, "reason", REASON_MAX, names)
        elif k in ("superseded_by", "overrides"):
            v = one_line(v).lower()
            if v and not ID_RE.fullmatch(v):
                raise RecordError("%s must be a record id" % k)
            out[k] = v or None
        elif k == "guard":
            out[k] = parse_guard(v, names)
        elif k == "anchors":
            out[k] = [parse_anchor(a, names) for a in (v or [])]
        elif k == "ends":
            out[k] = parse_ends(v, names)
        elif k == "scope":
            out[k] = parse_scope(v, names)
    return out


# ---- replay ------------------------------------------------------------------------------------------


class Replay:
    """The records a log holds. records: {id: dict}, in the order they were added."""

    def __init__(self):
        self.records = {}
        self.at = {}       # id -> time of its add event
        self.seq = {}      # id -> line number of its add event
        self.broken = []   # line numbers that could not be read
        self.orphans = []  # ids with a set event but no add

    def live(self):
        return [r for r in self.records.values() if r.get("status") in LIVE]

    def active(self):
        return [r for r in self.records.values() if r.get("status") == "active"]

    def in_slot(self, slot):
        """The live record in a slot, or None."""
        for r in self.live():
            if r.get("slot") == slot:
                return r
        return None

    def get(self, rid):
        return self.records.get(rid)


def complete(rec, at=""):
    """Fill what a foreign or older line may lack, so every record answers why, who, when, scope, ends."""
    if not one_line(rec.get("why")):
        rec["why"] = NOT_STATED
    if not one_line(rec.get("who")):
        rec["who"] = UNKNOWN
    if not one_line(rec.get("when")):
        rec["when"] = (at or "")[:10] or UNKNOWN
    if isinstance(rec.get("scope"), str):
        rec["scope"] = [rec["scope"]]
    if not rec.get("scope"):
        rec["scope"] = ["global"]
    if not one_line(rec.get("ends")):
        rec["ends"] = NO_END
    if rec.get("kind") not in KINDS:
        rec["kind"] = "fact" if not rec.get("kind") else rec["kind"]
    if rec.get("status") not in STATUSES:
        rec["status"] = "active"
    if not one_line(rec.get("text")):
        rec["text"] = "(no text)"
    if not one_line(rec.get("slot")):
        rec["slot"] = "misc." + rec.get("id", "unknown")
    return rec


def replay(lines):
    """Records from the lines of events.jsonl.

    A `set` may come before its `add` (lines from a union merge); unknown fields are kept; a broken line is
    skipped and its number reported; a second `add` of the same id is ignored. When two live records share
    a slot (two branches merged), the newer one wins and the older one reads as superseded.
    """
    rep = Replay()
    sets = []
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            rep.broken.append(n)
            continue
        if not isinstance(ev, dict) or not ID_RE.fullmatch(str(ev.get("id") or "")):
            rep.broken.append(n)
            continue
        rid, op = ev["id"], ev.get("op")
        if op == "add":
            rec = ev.get("record")
            if not isinstance(rec, dict):
                rep.broken.append(n)
                continue
            if rid in rep.records:
                continue
            r = dict(rec)
            r["id"] = rid
            r.setdefault("session", ev.get("session"))
            rep.records[rid] = r
            rep.at[rid] = str(ev.get("at") or "")
            rep.seq[rid] = n
        elif op == "set":
            fields = ev.get("fields")
            if not isinstance(fields, dict):
                rep.broken.append(n)
                continue
            sets.append((rid, fields))
        # other ops: written by a newer nsit; skipped, not broken
    for rid, fields in sets:
        rec = rep.records.get(rid)
        if rec is None:
            if rid not in rep.orphans:
                rep.orphans.append(rid)
            continue
        rec.update({k: v for k, v in fields.items() if k != "id"})
    for rid, rec in rep.records.items():
        complete(rec, rep.at.get(rid, ""))
    _resolve(rep)
    return rep


def _resolve(rep):
    """At most one live record per slot, whatever order the lines came in."""
    newer = lambda r: (rep.at.get(r["id"], ""), rep.seq.get(r["id"], 0))  # noqa: E731
    for r in sorted(rep.live(), key=newer):
        old = rep.records.get(r.get("supersedes") or "")
        if old is not None and old.get("status") in LIVE and r.get("status") in LIVE:
            old.update(status="superseded", superseded_by=r["id"], reason="replaced by %s" % r["id"])
    by_slot = {}
    for r in rep.live():
        by_slot.setdefault(r["slot"], []).append(r)
    for slot, recs in by_slot.items():
        if len(recs) < 2:
            continue
        recs.sort(key=newer)
        winner = recs[-1]
        for r in recs[:-1]:
            r.update(status="superseded", superseded_by=winner["id"],
                     reason="replaced by %s (both were current after a merge)" % winner["id"])
