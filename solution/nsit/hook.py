"""`nsit hook`: the single entry point for every Claude Code hook event (DESIGN.md sections 4, 8, 8b).

Test switches:
- NSIT_PROBE_DIR=<dir>   log each call to <dir>: raw stdin, what nsit printed, the time it took
                         (`elapsed_ms`, from bin/nsit's first line), and any error (type and line only).
- NSIT_PROBE_EMIT=<file> answer with test outputs from a JSON file instead (see harness/probe.py).

The probe log is the one place nsit keeps raw input, by design: it exists only while the harness sets
NSIT_PROBE_DIR (outside the project), and the canaries scenario reads it to prove a canary reached the hooks.

Always exits 0 (fail open): any internal exception is reported on stderr as class and line only, and written
to `.claude/nsit/state/errors.log` once the store exists, never with the input text.
"""

import json
import os
import sys
import time

# Environment values worth recording in probe logs; for every other variable only the name is kept.
_ENV_VALUES = (
    "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_PLUGIN_DATA",
    "CLAUDE_ENV_FILE",
    "CLAUDE_EFFORT",
    "CLAUDE_CODE_ENTRYPOINT",
)


def run(t0=None):
    t0 = t0 if t0 is not None else time.perf_counter()
    from . import store as _store

    _store.LOCK_TIMEOUT = 1.5  # well inside the shortest hook timeout (5 s in hooks.json)
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    probe_dir = os.environ.get("NSIT_PROBE_DIR")
    event, text, error = "unparsed", None, None
    data = None
    try:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            event = data.get("hook_event_name", "unknown")
        out = _probe_answer(event, data, raw, probe_dir) if probe_dir else None
        if out is None:
            out = _redacted(_answer(event, data), data)
        if isinstance(out, (dict, list)):
            text = json.dumps(out)
        elif isinstance(out, str):
            text = out
        if text is not None:
            sys.stdout.write(text)
            sys.stdout.flush()
    except Exception as exc:  # fail open
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        error = "%s at line %d" % (type(exc).__name__, tb.tb_lineno if tb is not None else 0)
        sys.stderr.write("nsit hook error: %s\n" % error)
        try:
            from .store import Store, find_root

            start = os.environ.get("CLAUDE_PROJECT_DIR") or (data.get("cwd") if isinstance(data, dict) else None)
            Store(find_root(start)).log_error(exc)
        except Exception:
            pass
    if probe_dir:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            _record(probe_dir, event, raw, text, error, elapsed_ms)
        except Exception as exc:
            sys.stderr.write("nsit hook error: probe log: %s\n" % type(exc).__name__)
    return 0


def _redacted(out, data):
    """Every answer goes through redact() once more as a whole, whatever built it (DESIGN.md section 14)."""
    if out is None:
        return None
    from .redact import env_names, redact, redact_obj

    names = env_names(_fast_root(data))
    return redact(out, names) if isinstance(out, str) else redact_obj(out, names)


def _fast_root(data):
    """Find project root without importing heavy modules."""
    start = os.environ.get("CLAUDE_PROJECT_DIR") or (data.get("cwd") if isinstance(data, dict) else None) or os.getcwd()
    start = os.path.realpath(start)
    store_rel = os.path.join(".claude", "nsit")
    d = start
    while True:
        if os.path.isdir(os.path.join(d, store_rel)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    d = start
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return start
        d = parent


def _fast_off(root):
    nsit_dir = os.path.join(root, ".claude", "nsit")
    return os.path.exists(os.path.join(nsit_dir, "OFF")) or os.path.exists(os.path.join(nsit_dir, "state", "OFF"))


def _out(event, context=None, system_message=None):
    if not context and not system_message:
        return None
    res = {}
    if context:
        res["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": context}
    if system_message:
        res["systemMessage"] = system_message
    return res


def _count_session_adds(store, session_id):
    if not session_id or not store.exists():
        return 0
    count = 0
    for line in store.read_lines():
        s = line.strip()
        if not s:
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("op") == "add" and ev.get("session") == session_id:
            count += 1
    return count


def _answer(event, data):
    """nsit's real answer to one hook event."""
    if not isinstance(data, dict):
        return None
    root = _fast_root(data)
    if _fast_off(root):
        return None

    if event == "SessionStart":
        return _on_session_start(data, root)
    if event == "UserPromptSubmit":
        return _on_user_prompt(data, root)
    if event == "PreToolUse":
        return _on_pre_tool(data, root)
    if event == "PostToolUse":
        return _on_post_tool(data, root)
    if event == "PostToolUseFailure":
        return _on_post_tool_failure(data, root)
    if event == "InstructionsLoaded":
        return _on_instructions_loaded(data, root)
    if event == "Stop":
        return _on_stop(data, root)
    if event == "PreCompact":
        return _on_pre_compact(data, root)
    return None


def _on_session_start(data, root):
    from . import records as R
    from .render import regenerate
    from .scope import format_records_context
    from .state import clean_old_state, load_session, save_session, set_active_session
    from .store import Store

    session_id = str(data.get("session_id") or "")
    source = str(data.get("source") or "startup")
    if session_id:
        set_active_session(root, session_id)
    from .checks import housekeep, run_checks, stale_brief

    store = Store(root)
    exists = store.exists()
    clean_old_state(root, store_exists=exists)
    # Rule H1: rebuild generated files, end what has ended and adopt the day-one problem lines of the hand-written
    # CLAUDE.md, all before Claude reads CLAUDE.md.
    rpt = regenerate(store) if exists else None
    chk = run_checks(store, session_id) if exists else None
    hk_brief, hk_notices = housekeep(store, session_id)
    if not store.exists():
        if source in ("compact", "clear") and session_id:
            st = load_session(root, session_id, store_exists=False)
            if st:
                save_session(root, session_id, {}, store_exists=False)
        if hk_notices and session_id:  # flags only (nothing adopted): rule H4 still applies
            st = load_session(root, session_id, store_exists=False)
            st["pending_notices"] = list(dict.fromkeys(list(st.get("pending_notices") or []) + hk_notices))
            save_session(root, session_id, st, store_exists=False)
        return _out("SessionStart", "\n".join(hk_brief) or None, "; ".join(hk_notices) or None)
    if rpt is None:
        rpt = regenerate(store)

    st = load_session(root, session_id, store_exists=True)
    changed = False
    ctx_parts, notices = [], []

    # Ends and anchors (DESIGN.md section 6), then the day-one housekeeping: told to Claude and, rule H4, kept
    # for the first prompt's notice.
    found = (chk.notices if chk else []) + hk_notices
    if found:
        notices.extend(found)
        pending = list(st.get("pending_notices") or [])
        st["pending_notices"] = list(dict.fromkeys(pending + found))
        changed = True
    if chk and chk.brief_lines:
        ctx_parts.append("\n".join(chk.brief_lines))
    stale_lines = stale_brief(store.replay(), store.names, skip=[rid for rid, _r, _w in (chk.staled if chk else [])])
    if stale_lines:
        ctx_parts.append("\n".join(stale_lines))
    if hk_brief:
        ctx_parts.append("\n".join(hk_brief))

    if source in ("compact", "clear"):
        if st.get("loaded_rules") or st.get("reminded"):
            st["loaded_rules"] = []
            st["reminded"] = []
            changed = True
        if source == "compact":
            rep = store.replay()
            used = [rep.get(rid) for rid in (st.get("used_records") or [])]
            used = [r for r in used if r and r.get("status") == "active" and not R.is_global(r)]
            if used:
                txt = format_records_context(
                    used, rep, store.names, header="Active scoped records from earlier in this session (nsit):"
                )
                if txt:
                    ctx_parts.append(txt)
                    st["reminded"] = [r["id"] for r in used]
                    changed = True

    if rpt.repaired:
        msg = store.redact("nsit: repaired " + "; ".join(rpt.repaired))
        notices.append(msg)
        pending = list(st.get("pending_notices") or [])
        if msg not in pending:
            pending.append(msg)
            st["pending_notices"] = pending
            changed = True
        ctx_parts.append("Project memory (nsit): repaired " + store.redact("; ".join(rpt.repaired)) + ".")

    if rpt.overflow or rpt.over_soft:
        over_files = sorted(set(list(rpt.overflow) + list(rpt.over_soft)))
        ctx_parts.append(
            "Project memory (nsit): %s grew past 30 lines; merge similar records with `nsit remember` "
            "where possible without losing meaning." % ", ".join(over_files)
        )

    if any(p.startswith(".claude/rules/nsit-") for p in rpt.files):
        # The hint names no rules folder. In run 2026-12-15T095957Z (scope), Claude went to read the rules file
        # itself in the turn it Read a matching file, and the path rule then never loaded the usual way.
        ctx_parts.append(
            "Project memory (nsit): some folders have their own rules, which load when you Read, Edit "
            "or Write a file in them, not through Bash, so use those tools for project files."
        )

    if changed and session_id:
        save_session(root, session_id, st, store.names, store_exists=True)
    return _out("SessionStart", "\n\n".join(ctx_parts) if ctx_parts else None, "; ".join(notices) if notices else None)


def _on_user_prompt(data, root):
    from .cues import (
        allow_counts,
        cue_note,
        detect_allows,
        detect_cue,
        has_override_consent,
        is_automatic_turn,
        strip_untyped,
    )
    from .scope import format_records_context, match_task_records
    from .state import load_session, save_session, set_active_session
    from .store import Store

    session_id = str(data.get("session_id") or "")
    prompt_id = str(data.get("prompt_id") or "")
    prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
    if session_id:
        set_active_session(root, session_id)

    store = Store(root)
    exists = store.exists()
    st = load_session(root, session_id, store_exists=exists)
    changed = False
    notices, ctx_parts = [], []

    # Rule H4: show pending SessionStart notices on the first prompt of the session.
    if st.get("pending_notices"):
        notices.extend(st.pop("pending_notices"))
        changed = True

    auto = is_automatic_turn(data, prompt)
    typed = "" if auto else strip_untyped(prompt)

    if exists and typed:
        rep = store.replay()
        reminded = list(st.get("reminded") or [])
        matched = match_task_records(rep, typed, exclude_ids=reminded)
        if matched:
            txt = format_records_context(matched, rep, store.names)
            if txt:
                ctx_parts.append(txt)
                used = list(st.get("used_records") or [])
                for r in matched:
                    if r["id"] not in reminded:
                        reminded.append(r["id"])
                    if r["id"] not in used:
                        used.append(r["id"])
                st["reminded"] = reminded
                st["used_records"] = used
                changed = True

    if not auto and typed:
        cue = detect_cue(typed)
        allows = list(dict.fromkeys(detect_allows(typed)))
        credits = allow_counts(typed)
        override_ok = has_override_consent(typed)
        if cue or allows or override_ok:
            st["turn"] = {
                "prompt_id": prompt_id,
                "cue": cue or "",
                "nudged": False,
                "session_adds": _count_session_adds(store, session_id) if cue else 0,
                "allows": allows,
                "allow_credits": credits,
                "override": bool(override_ok),
            }
            changed = True
        elif "turn" in st:
            st.pop("turn", None)
            changed = True
        if cue:
            from .checks import find_overlapping_handwritten, is_exception, related_records

            plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or ""
            rep = store.replay() if exists else None
            related = related_records(rep, typed, min_shared=1)[:6] if rep is not None else []
            overlapping = find_overlapping_handwritten(root, typed, rep)
            ctx_parts.append(
                store.redact(
                    cue_note(
                        cue,
                        plugin_root,
                        session_id,
                        active_records=related,
                        overlapping_lines=overlapping,
                        is_exception=is_exception(typed),
                        typed_text=typed,
                        root=root,
                    )
                )
            )

    if changed and session_id:
        save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
    return _out(
        "UserPromptSubmit", "\n\n".join(ctx_parts) if ctx_parts else None, "; ".join(notices) if notices else None
    )


def _on_pre_tool(data, root):
    from .guards import evaluate_guards, parse_nsit_cli, protect_store, self_approve
    from .state import load_session, save_session, set_active_session
    from .store import Store

    tool = str(data.get("tool_name") or "")
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    session_id = str(data.get("session_id") or "")
    cwd = str(data.get("cwd") or root)
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or ""
    store = Store(root)

    is_nsit = False
    if tool == "Bash":
        cmd = str(tool_input.get("command") or "")
        sub, _rest, _safe = parse_nsit_cli(cmd, plugin_root)
        is_nsit = sub is not None
        if is_nsit and session_id:
            set_active_session(root, session_id)
        approved = self_approve(cmd, plugin_root, store)
        if approved is not None:
            return approved

    denied = protect_store(tool, tool_input, root, cwd, is_nsit_call=is_nsit)
    if denied is not None:
        return denied

    if is_nsit:
        return None

    exists = store.exists()
    st = load_session(root, session_id, store_exists=exists)
    guard_out, guard_changed = evaluate_guards(tool, tool_input, data, root, cwd, store, st)
    if guard_changed and session_id:
        save_session(root, session_id, st, store.names if exists else (), store_exists=exists)

    if guard_out is not None:
        decision = (guard_out.get("hookSpecificOutput") or {}).get("permissionDecision")
        if decision == "deny":
            return guard_out

    if not exists:
        return guard_out

    from .scope import format_records_context, match_command_records, match_path_records, project_rel_path

    rep = store.replay()
    reminded = list(st.get("reminded") or [])
    matched = []
    if tool == "Bash":
        matched = match_command_records(rep, str(tool_input.get("command") or ""), exclude_ids=reminded)
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        fp = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        rel = project_rel_path(root, cwd, fp)
        if rel:
            matched = match_path_records(rep, rel, loaded_rules=st.get("loaded_rules") or (), exclude_ids=reminded)

    scoped_txt = format_records_context(matched, rep, store.names) if matched else ""
    if matched and scoped_txt:
        used = list(st.get("used_records") or [])
        for r in matched:
            if r["id"] not in reminded:
                reminded.append(r["id"])
            if tool == "Bash" and r["id"] not in used:
                used.append(r["id"])
        st["reminded"] = reminded
        st["used_records"] = used
        if session_id:
            save_session(root, session_id, st, store.names, store_exists=True)

    if guard_out is None:
        return _out("PreToolUse", scoped_txt) if scoped_txt else None
    if scoped_txt:
        prev_ctx = (guard_out.get("hookSpecificOutput") or {}).get("additionalContext") or ""
        combined = (prev_ctx + "\n\n" + scoped_txt).strip() if prev_ctx else scoped_txt
        return _out("PreToolUse", combined, guard_out.get("systemMessage"))
    return guard_out


def _on_post_tool(data, root):
    tool = str(data.get("tool_name") or "")
    if tool == "Read":  # every Read lands here: decide before importing anything
        return _on_read(data, root)
    from .guards import parse_nsit_cli, record_guard_break
    from .lessons import masked_failure, record_failure, spot_fix
    from .state import load_session, save_session
    from .store import Store

    session_id = str(data.get("session_id") or "")
    tool_use_id = str(data.get("tool_use_id") or "")
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or ""
    store = Store(root)
    exists = store.exists()
    st = load_session(root, session_id, store_exists=exists) if session_id else {}
    changed = False

    if tool_use_id and st.get("pending_breaks"):
        if record_guard_break(tool_use_id, session_id, store, st):
            exists = store.exists()
            changed = True

    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cmd = str(tool_input.get("command") or "") if tool == "Bash" else ""
    is_cli = bool(cmd) and "nsit" in cmd and parse_nsit_cli(cmd, plugin_root)[0] is not None

    # Ends and anchors again after git commands and file changes (DESIGN.md section 6).
    check_ctx, check_msg = "", ""
    if exists and not is_cli:
        from .checks import run_checks, should_recheck_after_tool

        kind = should_recheck_after_tool(tool, tool_input)
        if kind:
            chk = run_checks(store, session_id, only_files=(kind == "files"))
            check_ctx, check_msg = "\n".join(chk.brief_lines), "; ".join(chk.notices)

    if tool != "Bash":
        if changed and session_id:
            save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
        return _out("PostToolUse", check_ctx or None, check_msg or None)

    if is_cli:
        sub, _rest, _safe = parse_nsit_cli(cmd, plugin_root)
        if sub in ("remember", "forget", "end", "sync", "allow"):
            if changed and session_id:
                save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
            resp = data.get("tool_response") if isinstance(data.get("tool_response"), dict) else {}
            stdout = str(resp.get("stdout") or "").strip()
            if stdout:
                first = stdout.splitlines()[0].strip()
                if first.startswith("nsit: ") and not first.startswith("nsit: duplicate "):
                    return {"systemMessage": store.redact(first)}
            return None

    if masked_failure(data, plugin_root, store.names if exists else ()):
        # `… 2>&1 | tail -20` returns 0 even when the command failed, and no PostToolUseFailure follows.
        lesson_note, lesson_changed = None, False
        if session_id and record_failure(data, store, st, plugin_root=plugin_root, masked=True):
            changed = True
    else:
        lesson_note, lesson_changed = spot_fix(data, store, st, plugin_root=plugin_root, session_id=session_id)
    if lesson_changed:
        changed = True
        turn = dict(st.get("turn") or {})
        if not turn.get("cue"):
            turn.update(
                {
                    "prompt_id": str(data.get("prompt_id") or ""),
                    "cue": "lesson",
                    "nudged": False,
                    "session_adds": _count_session_adds(store, session_id),
                }
            )
            st["turn"] = turn

    if changed and session_id:
        save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
    ctx = "\n\n".join(x for x in (check_ctx, lesson_note) if x)
    return _out("PostToolUse", ctx or None, check_msg or None)


def _on_post_tool_failure(data, root):
    from .guards import record_guard_break
    from .lessons import record_failure
    from .state import load_session, save_session
    from .store import Store

    session_id = str(data.get("session_id") or "")
    if not session_id:
        return None
    tool_use_id = str(data.get("tool_use_id") or "")
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or ""
    store = Store(root)
    exists = store.exists()
    st = load_session(root, session_id, store_exists=exists)
    changed = False

    if tool_use_id and st.get("pending_breaks"):
        if record_guard_break(tool_use_id, session_id, store, st):
            exists = store.exists()
            changed = True

    if str(data.get("tool_name") or "") == "Bash":
        if record_failure(data, store, st, plugin_root=plugin_root):
            changed = True

    if changed:
        save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
    return None


def _on_instructions_loaded(data, root):
    # Rule H3: log only path_glob_match loads of nsit's own .claude/rules/nsit-*.md files.
    if data.get("load_reason") != "path_glob_match":
        return None
    fp = str(data.get("file_path") or "").replace("\\", "/")
    base = os.path.basename(fp)
    if "/.claude/rules/" not in fp or not (base.startswith("nsit-") and base.endswith(".md")):
        return None
    _mark_rule_shown(root, str(data.get("session_id") or ""), base)
    return None


def _mark_rule_shown(root, session_id, base):
    """Claude has seen nsit's rules file `base` in this session: the PreToolUse fallback won't give its records
    again (rule H3's load log)."""
    from .state import load_session, record_rule_load, save_session
    from .store import Store

    store = Store(root)
    if not store.exists():
        return
    if session_id:
        st = load_session(root, session_id, store_exists=True)
        loaded = list(st.get("loaded_rules") or [])
        if base not in loaded:
            loaded.append(base)
            st["loaded_rules"] = loaded
            save_session(root, session_id, st, store.names, store_exists=True)
    record_rule_load(store, base)


def _on_read(data, root):
    """Claude Read one of nsit's rules files itself. Claude Code then doesn't load that file again for a matching
    path (measured: 0 of 2 sessions, 1 of 1 without the Read), so the Read is what showed the rules: log it as
    shown, or PreToolUse would give the same records a second time."""
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    if "/.claude/rules/nsit-" not in "/" + str(tool_input.get("file_path") or "").replace("\\", "/"):
        return None
    from .scope import project_rel_path

    rel = project_rel_path(root, str(data.get("cwd") or root), tool_input.get("file_path") or "")
    base = os.path.basename(rel or "")
    if rel and rel == ".claude/rules/" + base and base.startswith("nsit-") and base.endswith(".md"):
        _mark_rule_shown(root, str(data.get("session_id") or ""), base)
    return None


def _on_stop(data, root):
    # Rule H6: nudge at most once per turn when a cue went unrecorded, never when stop_hook_active is true.
    if data.get("stop_hook_active"):
        return None
    session_id = str(data.get("session_id") or "")
    if not session_id:
        return None
    from .cues import _cli_cmd, stop_nudge
    from .state import load_session, save_session
    from .store import Store

    store = Store(root)
    exists = store.exists()
    st = load_session(root, session_id, store_exists=exists)
    turn = st.get("turn") if isinstance(st.get("turn"), dict) else None
    if not turn or not turn.get("cue") or turn.get("nudged"):
        return None
    prompt_id = str(data.get("prompt_id") or "")
    if prompt_id and turn.get("prompt_id") and turn["prompt_id"] != prompt_id:
        return None

    before_adds = int(turn.get("session_adds") or 0)
    now_adds = _count_session_adds(store, session_id)
    turn["nudged"] = True
    st["turn"] = turn
    save_session(root, session_id, st, store.names if exists else (), store_exists=exists)
    if now_adds > before_adds:
        return None
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or ""
    if turn.get("cue") == "lesson":
        cmd = _cli_cmd(plugin_root)
        txt = (
            "Project memory (nsit) check: a failed command was followed by a working variant in this turn, "
            "and no lesson was saved yet. If it shows how commands must be run in this project, save it now "
            "with `%s remember --session '%s' --kind lesson --origin observed ...` (without raw tracebacks) "
            "and repeat your reply concisely; otherwise repeat your previous answer unchanged."
            % (cmd, session_id[:100])
        )
        return _out("Stop", txt)
    return _out("Stop", stop_nudge(plugin_root, session_id))


def _on_pre_compact(data, root):
    from .scope import format_records_context
    from .state import load_session
    from .store import Store

    store = Store(root)
    if not store.exists():
        return None
    session_id = str(data.get("session_id") or "")
    rep = store.replay()
    st = load_session(root, session_id, store_exists=True) if session_id else {}
    used_ids = set(st.get("used_records") or ())
    keep = [r for r in rep.active() if (session_id and r.get("session") == session_id) or r["id"] in used_ids]
    if not keep:
        return None
    return (
        format_records_context(
            keep[:8],
            rep,
            store.names,
            header="When summarizing this session, keep these active project records (nsit):",
        )
        or None
    )


def _get(data, path):
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _matches(rule, data, raw):
    for path, want in (rule.get("match") or {}).items():
        got = _get(data, path)
        if isinstance(want, str) and not isinstance(got, bool):
            if got is None or want not in str(got):
                return False
        elif got != want:
            return False
    contains = rule.get("contains")
    if contains is not None and contains not in raw:
        return False
    return True


def _probe_answer(event, data, raw, probe_dir):
    """Pick the first matching rule for this event from NSIT_PROBE_EMIT and act on it."""
    spec_path = os.environ.get("NSIT_PROBE_EMIT")
    if not spec_path or not os.path.exists(spec_path):
        return None
    os.makedirs(probe_dir, exist_ok=True)
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    for i, rule in enumerate(spec.get(event) or []):
        if not _matches(rule, data, raw):
            continue
        if rule.get("once"):
            marker = os.path.join(probe_dir, ".once-%s-%d" % (event, i))
            if os.path.exists(marker):
                continue
            open(marker, "w").close()
        write = rule.get("write")
        if write:
            root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
            with open(os.path.join(root, write["path"]), "w", encoding="utf-8") as fh:
                fh.write(write["content"])
        return rule.get("out")
    return None


def _record(probe_dir, event, raw, text, error=None, elapsed_ms=None):
    os.makedirs(probe_dir, exist_ok=True)
    path_entries = os.environ.get("PATH", "").split(os.pathsep)
    root = os.environ.get("CLAUDE_PLUGIN_ROOT", "")
    entry = {
        "event": event,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "python": sys.version.split()[0],
        "env": {k: os.environ[k] for k in _ENV_VALUES if k in os.environ},
        "env_names": sorted(k for k in os.environ if k.startswith(("CLAUDE", "NSIT"))),
        "path_has_plugin_bin": bool(root) and os.path.join(root, "bin") in path_entries,
        "stdin_raw": raw,
        "stdout": text,
        "error": error,
        "elapsed_ms": elapsed_ms,
    }
    name = "%d-%d-%s.json" % (time.time_ns(), os.getpid(), event)
    with open(os.path.join(probe_dir, name), "w", encoding="utf-8") as fh:
        json.dump(entry, fh, indent=2)
