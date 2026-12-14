"""Command-line dispatch: `nsit hook | remember | list | sync | version`.

The first line of every command's output is `nsit: <verb> …` (DESIGN.md section 11); the PostToolUse hook
will turn it into the notice the person sees. Exit codes: 0 done (a refused duplicate included: nothing
needed saving), 1 refused for consent, 2 a bad argument, 3 an unexpected failure.
"""
import argparse
import os
import sys

from . import __version__


def main(argv, t0=None):
    cmd = argv[0] if argv else ""
    if cmd == "hook":
        from .hook import run
        return run(t0)
    if cmd in ("version", "--version"):
        print("nsit " + __version__)
        return 0
    try:
        return _commands(argv)
    except Exception as exc:  # the first line still starts with "nsit:"; the details go to state/errors.log
        print("nsit: failed: %s" % type(exc).__name__)
        try:
            from .store import Store, find_root
            Store(find_root()).log_error(exc)
        except Exception:
            pass
        return 3


def _parser():
    ap = argparse.ArgumentParser(prog="nsit", description="nsit: project memory for Claude Code.")
    sub = ap.add_subparsers(dest="cmd")

    def with_root(p):
        p.add_argument("--root", help="project root (default: found from the current folder)")
        return p

    r = with_root(sub.add_parser("remember", help="keep a record; one in the same slot is replaced"))
    r.add_argument("--kind", required=True, help="decision | rule | lesson | fact")
    r.add_argument("--slot", required=True, help="area.topic, such as ui.checkout-page: one current record per slot")
    r.add_argument("--text", required=True, help="the instruction, one line")
    r.add_argument("--why", required=True, help='the reason that was given, or "not stated"')
    r.add_argument("--quote", help="the person's words, at most 200 characters")
    r.add_argument("--scope", action="append", default=[],
                   help="global | paths:<glob>,… | tasks:<word>,… | commands:<pattern>,… (repeatable)")
    r.add_argument("--ends", help="merged:<branch> | tag:<glob> | date:YYYY-MM-DD | gone:<path> | exists:<path>")
    r.add_argument("--anchor", action="append", default=[], help="path or path#text the record is about (repeatable)")
    r.add_argument("--guard", help="tool=Edit,path=<glob>,level=remind|bump|block (or tool=Bash,cmd=<pattern>)")
    r.add_argument("--origin", default="user", help="user | agent | observed | adopted")
    r.add_argument("--who", help="who decided (default: git user.name; claude for agent and observed)")
    r.add_argument("--via", help="who relayed it (default: git user.name when --who names someone else)")
    r.add_argument("--overrides", help="id of the broader record this one overrides in its scope")
    r.add_argument("--location", help="for adopted lines: FILE:the line's text")
    r.add_argument("--session", help="session id (default: $CLAUDE_CODE_SESSION_ID)")

    ls = with_root(sub.add_parser("list", help="current records"))
    ls.add_argument("--all", action="store_true", help="also ended and superseded records")

    with_root(sub.add_parser("sync", help="rebuild CLAUDE.md block, rules files and RECORDS.md from the log"))
    return ap


def _commands(argv):
    from . import records as R
    from .render import regenerate
    from .store import NeedsConsent, Store, find_root

    ap = _parser()
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_usage(sys.stderr)
        return 2
    store = Store(args.root or find_root())

    if args.cmd == "remember":
        fields = {"kind": args.kind, "slot": args.slot, "text": args.text, "why": args.why, "quote": args.quote,
                  "scope": args.scope, "ends": args.ends, "anchors": args.anchor, "guard": args.guard,
                  "origin": args.origin, "who": args.who, "via": args.via, "overrides": args.overrides,
                  "location": args.location}
        session = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        try:
            res = store.add({k: v for k, v in fields.items() if v not in (None, "", [])}, session=session)
        except NeedsConsent as exc:
            print("nsit: refused: %s" % exc)
            return 1
        except R.RecordError as exc:
            print("nsit: refused: %s" % exc)
            return 2
        rec = res.record
        if res.verb == "duplicate":
            print('nsit: duplicate %s "%s": already kept in slot %s; nothing saved' % (
                rec["id"], rec.get("text"), rec.get("slot")))
            return 0
        rpt = regenerate(store)
        where = rpt.where(rec["id"])
        for s in rec.get("scope") or []:
            if s.startswith("tasks:"):
                where.append("prompts about " + s[6:])
            elif s.startswith("commands:"):
                where.append("before commands " + s[9:])
        print('nsit: saved %s %s "%s"%s%s' % (
            rec["id"], rec["kind"], rec["text"], " → " + ", ".join(where) if where else "",
            " (replaces %s)" % res.replaced if res.replaced else ""))
        _report_notes(rpt, rec["id"])
        return 0

    if args.cmd == "list":
        rep = store.replay()
        recs = list(rep.records.values()) if args.all else rep.live()
        if not recs:
            print("nsit: list: no records")
            return 0
        print("nsit: list %d record%s" % (len(recs), "" if len(recs) == 1 else "s"))
        for r in recs:
            print("%s %-10s %-8s %s: %s (why: %s; %s, %s; ends: %s)" % (
                r["id"], r["status"], r["kind"], r["slot"], r["text"], r["why"], r["who"], r["when"], r["ends"]))
        return 0

    if args.cmd == "sync":
        rpt = regenerate(store)
        if not store.exists():
            print("nsit: sync: no records yet; nothing written")
            return 0
        print("nsit: synced: %d file%s changed%s" % (
            len(rpt.changed), "" if len(rpt.changed) == 1 else "s",
            ": " + ", ".join(rpt.changed) if rpt.changed else ""))
        _report_notes(rpt)
        return 0
    return 2


def _report_notes(rpt, rid=None):
    from .render import SOFT_LINES
    for what in rpt.repaired:
        print("repaired: %s" % what)
    for path, ids in rpt.overflow.items():
        print("over budget: %s holds too many records; not shown there: %s. Merge similar records." % (
            path, ", ".join(ids)))
        if rid in ids:
            print("note: the new record %s is kept but doesn't fit in %s" % (rid, path))
    for path in rpt.over_soft:
        print("note: %s is past %d lines" % (path, SOFT_LINES))
    for path in rpt.skipped:
        print("skipped: %s is not written by nsit, so it was left alone" % path)
