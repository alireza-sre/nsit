"""Command-line dispatch: `nsit hook | remember | why | list | forget | end | audit | allow | sync | version`.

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
        try:
            from .hook import run
        except (SyntaxError, ImportError) as exc:  # fail open: never a traceback in Claude's way
            sys.stderr.write("nsit: hook unavailable (%s); skipping\n" % type(exc).__name__)
            return 0
        return run(t0)
    if cmd in ("version", "--version"):
        print("nsit " + __version__)
        return 0
    import contextlib
    import io

    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = _commands(argv)
    except Exception as exc:  # the first line still starts with "nsit:"; the details go to state/errors.log
        print("nsit: failed: %s" % type(exc).__name__, file=buf)
        try:
            from .store import Store, find_root

            Store(find_root()).log_error(exc)
        except Exception:
            pass
        code = 3
    finally:
        sys.stdout.write(_redacted_output(buf.getvalue(), argv))
        sys.stdout.flush()
    return code


def _redacted_output(text, argv):
    """What a command prints reaches Claude's context: it goes through redact() as one text, with the names of
    the project's .env variables (DESIGN.md section 14)."""
    from .redact import env_names, redact

    try:
        from .store import find_root

        root = argv[argv.index("--root") + 1] if "--root" in argv[:-1] else find_root()
        names = env_names(root)
    except Exception:
        names = ()
    return redact(text, names)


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
    r.add_argument(
        "--scope",
        action="append",
        default=[],
        help="global | paths:<glob>,… | tasks:<word>,… | commands:<pattern>,… (repeatable)",
    )
    r.add_argument("--ends", help="merged:<branch> | tag:<glob> | date:YYYY-MM-DD | gone:<path> | exists:<path>")
    r.add_argument("--anchor", action="append", default=[], help="path or path#text the record is about (repeatable)")
    r.add_argument("--guard", help="tool=Edit,path=<glob>,level=remind|bump|block (or tool=Bash,cmd=<pattern>)")
    r.add_argument("--origin", default="user", help="user | agent | observed | adopted")
    r.add_argument("--who", help="who decided (default: git user.name; claude for agent and observed)")
    r.add_argument("--via", help="who relayed it (default: git user.name when --who names someone else)")
    r.add_argument(
        "--overrides",
        help="id of the broader record this one overrides in its scope, or the text "
        "of a hand-written CLAUDE.md line (nsit adopts it first)",
    )
    r.add_argument("--location", help="for adopted lines: FILE:the line's text")
    r.add_argument("--replaces", help="hand-written CLAUDE.md line that this record replaces")
    r.add_argument("--session", help="session id (default: $CLAUDE_CODE_SESSION_ID)")

    why = with_root(sub.add_parser("why", help="show a record with its reason, author, date and quote"))
    why.add_argument("query", nargs="+", help="record id (r3f9a1c) or words to search for")
    why.add_argument("--all", action="store_true", help="search ended and superseded records too")

    ls = with_root(sub.add_parser("list", help="current records"))
    ls.add_argument("--all", action="store_true", help="also ended and superseded records")

    fg = with_root(sub.add_parser("forget", help="mark a record forgotten (or --purge to drop it from the log)"))
    fg.add_argument("id", help="record id, such as r3f9a1c")
    fg.add_argument("--purge", action="store_true", help="rewrite events.jsonl without this record (needs consent)")
    fg.add_argument("--session", help="session id")

    en = with_root(sub.add_parser("end", help="end a record with a reason"))
    en.add_argument("id", help="record id, such as r3f9a1c")
    en.add_argument("--reason", required=True, help="why the record ended")
    en.add_argument("--session", help="session id")

    al = with_root(sub.add_parser("allow", help="record a one-shot guard exception when typed by the person"))
    al.add_argument("id", help="record id, such as r7c2e10")
    al.add_argument("--session", help="session id")

    with_root(sub.add_parser("audit", help="check duplicates, contradictions, stale anchors, overflow and secrets"))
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
        fields = {
            "kind": args.kind,
            "slot": args.slot,
            "text": args.text,
            "why": args.why,
            "quote": args.quote,
            "scope": args.scope,
            "ends": args.ends,
            "anchors": args.anchor,
            "guard": args.guard,
            "origin": args.origin,
            "who": args.who,
            "via": args.via,
            "overrides": args.overrides,
            "location": args.location,
        }
        from .state import get_active_session

        session = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID", "") or get_active_session(store.root)
        consent = _turn_consent(store, session)
        clean = {k: v for k, v in fields.items() if v not in (None, "", [])}
        try:  # a bad field is refused before any hand-written line gets adopted
            R.build(
                dict(clean, overrides=None, who=clean.get("who") or "check"),
                when="2000-01-01",
                session=session,
                names=store.names,
            )
        except R.RecordError as exc:
            print("nsit: refused: %s" % exc)
            return 2
        question = _scope_question(args, store.root)
        if question:
            print(store.redact(question))
            return 2
        handwritten = []
        if args.replaces:
            item, old = _adopt_handwritten(store, args.replaces, args.slot, session, consent, keep_guard=False)
            if item is None:
                print("note: --replaces matched no hand-written line in CLAUDE.md")
            else:
                handwritten.append(item)
                if old is not None and old.get("status") in R.LIVE:
                    fields["slot"] = old["slot"]  # the new record supersedes the adopted line: the chain survives
        if args.overrides and not R.ID_RE.fullmatch(R.one_line(args.overrides).lower()):
            # Rule H2 against a hand-written line: adopt it as the global record, then override that.
            item, base = _adopt_handwritten(store, args.overrides, None, session, consent)
            if item is None or base is None or base.get("status") not in R.LIVE:
                print("nsit: refused: --overrides names no record id and no hand-written CLAUDE.md line")
                return 2
            handwritten.append(item)
            fields["overrides"] = base["id"]
        try:
            res = store.add(
                {k: v for k, v in fields.items() if v not in (None, "", [])}, session=session, consent=consent
            )
        except NeedsConsent as exc:
            print("nsit: refused: %s" % exc)
            return 1
        except R.RecordError as exc:
            print("nsit: refused: %s" % exc)
            return 2
        rec = res.record
        if res.verb == "duplicate":
            print(
                'nsit: duplicate %s "%s": already kept in slot %s; nothing saved'
                % (rec["id"], rec.get("text"), rec.get("slot"))
            )
            return 0
        rpt = regenerate(store)
        where = rpt.where(rec["id"])
        for s in rec.get("scope") or []:
            if s.startswith("tasks:"):
                where.append("prompts about " + s[6:])
            elif s.startswith("commands:"):
                where.append("before commands " + s[9:])
        print(
            'nsit: saved %s %s "%s"%s%s%s'
            % (
                rec["id"],
                rec["kind"],
                rec["text"],
                " → " + ", ".join(where) if where else "",
                " (replaces %s)" % res.replaced if res.replaced else "",
                " (an exception to %s, which still holds everywhere else)" % rec["overrides"]
                if rec.get("overrides")
                else "",
            )
        )
        for item in handwritten:
            print(
                "action required: nsit now keeps this hand-written line of %s; remove it with your Edit tool and "
                "change nothing else: %s" % (item["file"], item["raw_line"])
            )
        _report_notes(rpt, rec["id"])
        return 0

    if args.cmd == "why":
        return _cmd_why(store, " ".join(args.query), include_all=args.all)

    if args.cmd == "list":
        rep = store.replay()
        recs = list(rep.records.values()) if args.all else rep.live()
        if not recs:
            print("nsit: list: no records")
            return 0
        print("nsit: list %d record%s" % (len(recs), "" if len(recs) == 1 else "s"))
        for r in recs:
            print(
                "%s %-10s %-8s %s: %s (why: %s; %s, %s; ends: %s)"
                % (r["id"], r["status"], r["kind"], r["slot"], r["text"], r["why"], r["who"], r["when"], r["ends"])
            )
        return 0

    if args.cmd == "forget":
        return _cmd_forget(store, args.id, purge=args.purge, raw_session=args.session)

    if args.cmd == "end":
        return _cmd_end(store, args.id, reason=args.reason, raw_session=args.session)

    if args.cmd == "allow":
        return _cmd_allow(store, args.id, raw_session=args.session)

    if args.cmd == "audit":
        return _cmd_audit(store)

    if args.cmd == "sync":
        if not store.exists():
            print("nsit: sync: no records yet; nothing written")
            return 0
        from .checks import run_checks

        chk = run_checks(store, os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
        rpt = regenerate(store)
        print(
            "nsit: synced: %d file%s changed%s"
            % (
                len(rpt.changed),
                "" if len(rpt.changed) == 1 else "s",
                ": " + ", ".join(rpt.changed) if rpt.changed else "",
            )
        )
        for line in chk.notices:
            print(line)
        _report_notes(rpt)
        return 0
    return 2


def _resolve_session(store, raw_session):
    from .state import get_active_session

    return raw_session or os.environ.get("CLAUDE_CODE_SESSION_ID", "") or get_active_session(store.root)


def _turn_consent(store, session_id):
    if not session_id:
        return ()
    from .state import load_session

    st = load_session(store.root, session_id, store_exists=store.exists())
    turn = st.get("turn") if isinstance(st.get("turn"), dict) else {}
    return tuple(turn.get("allows") or ())


def _cmd_allow(store, raw_id, raw_session=None):
    from . import records as R
    from .state import load_session, save_session

    rid = R.one_line(raw_id).lower()
    if not R.ID_RE.fullmatch(rid):
        print("nsit: refused: allow needs a record id such as r7c2e10")
        return 2
    session = _resolve_session(store, raw_session)
    consent = _turn_consent(store, session)
    if rid not in consent:
        print(
            'nsit: refused: only the person can grant a one-time exception by typing "allow %s" in their prompt' % rid
        )
        return 1
    st = load_session(store.root, session, store_exists=store.exists())
    turn = dict(st.get("turn") or {})
    credits = dict(turn.get("allow_credits") or {})
    if int(credits.get(rid) or 0) < 1:
        credits[rid] = 1
        turn["allow_credits"] = credits
        st["turn"] = turn
        save_session(store.root, session, st, store.names if store.exists() else (), store_exists=store.exists())
    print("nsit: allowed %s for one matching action in this turn" % rid)
    return 0


def _cmd_forget(store, raw_id, purge=False, raw_session=None):
    import json

    from . import records as R
    from .render import regenerate
    from .store import atomic_write

    rid = R.one_line(raw_id).lower()
    if not R.ID_RE.fullmatch(rid):
        print("nsit: refused: forget needs a record id such as r3f9a1c")
        return 2
    if not store.exists():
        print("nsit: refused: no record %s" % rid)
        return 2
    rep = store.replay()
    rec = rep.get(rid)
    if rec is None:
        print("nsit: refused: no record %s" % rid)
        return 2
    session = _resolve_session(store, raw_session)
    consent = _turn_consent(store, session)
    if (rec.get("guard") or purge) and rid not in consent:
        why = "purging " + rid if purge else "%s carries a guard; forgetting it" % rid
        print('nsit: refused: %s needs the person\'s consent (they type "allow %s")' % (why, rid))
        return 1
    if purge:
        with store.lock():
            kept = []
            for line in store.read_lines():
                s = line.strip()
                if not s:
                    continue
                try:
                    ev = json.loads(s)
                except ValueError:
                    kept.append(store.redact(s))
                    continue
                if isinstance(ev, dict) and ev.get("id") == rid:
                    continue
                kept.append(
                    json.dumps(store.redact_obj(ev), ensure_ascii=False, separators=(",", ":"))
                    if store.looks_secret(s)
                    else s
                )
            data = ("\n".join(kept) + ("\n" if kept else "")).encode("utf-8")
            atomic_write(store.events_path, data)
        regenerate(store)
        print("nsit: purged %s" % rid)
        return 0
    store.set(rid, {"status": "ended", "reason": "forgotten"}, session=session)
    regenerate(store)
    print('nsit: forgotten %s "%s"' % (rid, rec.get("text", "")))
    return 0


def _cmd_end(store, raw_id, reason, raw_session=None):
    from . import records as R
    from .render import regenerate

    rid = R.one_line(raw_id).lower()
    if not R.ID_RE.fullmatch(rid):
        print("nsit: refused: end needs a record id such as r3f9a1c")
        return 2
    if not store.exists():
        print("nsit: refused: no record %s" % rid)
        return 2
    rec = store.replay().get(rid)
    if rec is None:
        print("nsit: refused: no record %s" % rid)
        return 2
    session = _resolve_session(store, raw_session)
    if rec.get("guard") and rid not in _turn_consent(store, session):
        print(
            'nsit: refused: %s carries a guard; ending it needs the person\'s consent (they type "allow %s")'
            % (rid, rid)
        )
        return 1
    try:
        checked = store.set(rid, {"status": "ended", "reason": reason}, session=session)
    except R.RecordError as exc:
        print("nsit: refused: %s" % exc)
        return 2
    regenerate(store)
    print("nsit: ended %s (%s)" % (rid, checked["reason"]))
    return 0


def _scope_question(args, root):
    """An unscoped decision or rule whose text names a folder or a task, or a hold whose text names a file, is
    questioned, not saved: left out, --scope means the whole project, and such a rule usually belongs where it
    names. `--scope global` answers."""
    from .cues import _hint_label, scope_hints

    if args.scope or args.guard or str(args.kind or "").strip().lower() not in ("decision", "rule"):
        return ""  # a guarded rule is enforced wherever its guard matches: the whole project is its scope
    if str(args.origin or "user").strip().lower() not in ("user", "agent"):
        return ""
    from . import records as R

    hints = scope_hints(args.text, root, hold=R.parse_ends(args.ends) != R.NO_END if args.ends else False)
    if not hints:
        return ""
    return (
        "nsit: refused: the text names %s, but no --scope was given, which means the whole project; nothing "
        "saved. Run it again with %s if the rule applies only there, or with --scope global if it applies "
        "everywhere."
        % (", ".join(_hint_label(h) for h in hints[:4]), " or ".join("--scope '%s'" % h for h in hints[:4]))
    )


def _adopt_handwritten(store, line, slot, session, consent, keep_guard=True):
    """The hand-written CLAUDE.md line that `line` names, and the adopted record that carries it (adopting it
    now if no record does yet). Returns `(line item or None, record or None)`. A "never edit <path>" line
    is adopted with its guard, unless it is adopted only to be replaced at once (`keep_guard=False`): the
    replacing record then says what holds."""
    from . import records as R
    from .checks import _adopted_location_lines, _slug, handwritten_claude_lines
    from .guards import adopted_guard

    want = R.normalize_text(str(line or "").lstrip("-* "))
    want_stems = R.content_stems(line)
    _rel, items = handwritten_claude_lines(store.root)
    best = next((it for it in items if want and R.normalize_text(it["body"]) == want), None)
    best = best or next(
        (it for it in items if want and (want in R.normalize_text(it["body"]) or R.normalize_text(it["body"]) in want)),
        None,
    )
    best = best or next((it for it in items if R.near_duplicate(want_stems, it["stems"])), None)
    if best is None:
        return None, None
    rep = store.replay() if store.exists() else None
    if rep is not None:
        rec = _adopted_location_lines(rep).get(R.one_line(best["raw_line"]))
        if rec is not None:
            return best, rep.get(rec["id"])
    fields = {
        "kind": "rule",
        "slot": R.one_line(slot).lower() or "conventions." + _slug(best["body"]),
        "text": best["body"],
        "why": R.NOT_STATED,
        "origin": "adopted",
        "location": "%s:%s" % (best["file"], best["raw_line"]),
    }
    guard = adopted_guard(best["raw_line"], store.root) if keep_guard else None
    if guard:  # a "never edit <path>" line keeps being enforced once nsit carries it
        fields["guard"] = guard
    try:
        res = store.add(fields, session=session, consent=consent)
    except R.RecordError:
        return best, None
    return best, res.record


def _cmd_audit(store):
    from .checks import audit_store

    info = audit_store(store)
    cm = info["claude_md"]
    problems = []
    for st in cm["stale"]:
        problems.append(
            "%s line %d: %s %s"
            % (
                cm["file"],
                st["item"]["line_no"],
                st["old_path"],
                "moved to " + st["new_path"] if st["new_path"] else "doesn't exist",
            )
        )
    for group in cm["duplicates"]:
        problems.append("%s lines %s say the same thing" % (cm["file"], ", ".join(str(i["line_no"]) for i in group)))
    for mp in cm["misplaced"]:
        problems.append("%s line %d is a rule for %s only" % (cm["file"], mp["item"]["line_no"], mp["folder"]))
    for rid, why in info["stale_records"]:
        problems.append("record %s is stale: %s" % (rid, why))
    for a, b, shared in info["overlapping_records"]:
        problems.append("records %s and %s overlap (%s) with no overrides link" % (a, b, ", ".join(shared[:4])))
    for path, ids in info["overflow"].items():
        problems.append("%s is over budget; not shown: %s" % (path, ", ".join(ids)))
    for path in info["over_soft"]:
        problems.append("%s is past 30 lines" % path)
    for path in info["never_loaded_rules"]:
        problems.append("%s has never loaded" % path)
    if info["secret_lines"]:
        problems.append("events.jsonl lines %s look secret" % ", ".join(map(str, info["secret_lines"])))
    print("nsit: audit: %d finding%s" % (len(problems), "" if len(problems) == 1 else "s"))
    for p in problems:
        print("- " + store.redact(p))
    return 0


def _cmd_why(store, query, include_all=False):
    import re

    from . import records as R

    q = store.redact(R.one_line(query))
    if not store.exists():
        print("nsit: why: no records in this project")
        return 0
    rep = store.replay()
    matches = []
    if R.ID_RE.fullmatch(q.lower()):
        rec = rep.get(q.lower())
        if rec is not None:
            matches = [rec]
    else:
        tokens = [t for t in re.findall(r"[a-z0-9_.-]+", q.lower()) if t]
        pool = list(rep.records.values()) if include_all else rep.live()
        if not pool and not include_all:
            pool = list(rep.records.values())
        scored = []
        for r in pool:
            blob = " ".join(str(r.get(k) or "") for k in ("id", "slot", "text", "why", "who", "via", "quote")).lower()
            hits = sum(1 for t in tokens if t in blob)
            if hits:
                scored.append((1 if hits == len(tokens) else 0, hits, 1 if r.get("status") == "active" else 0, r))
        scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        if scored:
            top_all = [x[3] for x in scored if x[0] == 1]
            matches = (top_all or [scored[0][3]])[:5]
    if not matches:
        print('nsit: why: no matching record for "%s"' % q[:80])
        return 0
    print("nsit: why %s" % ", ".join(r["id"] for r in matches))
    for r in matches:
        who = r.get("who", R.UNKNOWN) + (" (relayed by %s)" % r["via"] if r.get("via") else "")
        print("%s [%s] %s · %s" % (r["id"], r.get("status"), r.get("kind"), r.get("slot")))
        print("  Text:  %s" % r.get("text"))
        print("  Why:   %s" % r.get("why"))
        print("  Who:   %s" % who)
        print("  When:  %s" % r.get("when"))
        print("  Scope: %s" % ", ".join(r.get("scope") or ["global"]))
        print("  Ends:  %s" % r.get("ends"))
        if r.get("quote"):
            print('  Quote: "%s"' % r.get("quote"))
    return 0


def _report_notes(rpt, rid=None):
    from .render import SOFT_LINES

    for what in rpt.repaired:
        print("repaired: %s" % what)
    for path, ids in rpt.overflow.items():
        print(
            "over budget: %s holds too many records; not shown there: %s. Merge similar records."
            % (path, ", ".join(ids))
        )
        if rid in ids:
            print("note: the new record %s is kept but doesn't fit in %s" % (rid, path))
    for path in rpt.over_soft:
        print("note: %s is past %d lines" % (path, SOFT_LINES))
    for path in rpt.skipped:
        print("skipped: %s is not written by nsit, so it was left alone" % path)
