"""Session state, load log and OFF switch (DESIGN.md sections 2, 4, 5 and rules H3, H4, H9, H10).

- OFF switch: `.claude/nsit/OFF` (team) or `.claude/nsit/state/OFF` (local) makes every hook exit at once.
- Before the first record there is no `.claude/nsit/`, so pending turn state lives in `$TMPDIR/nsit-<uid>/`
  and is created only when there is state to keep. Once the store exists, session state lives in
  `.claude/nsit/state/<session>.json` and any earlier temp file for that session is folded in and removed.
- Never stores prompts, tool inputs, tool outputs or transcripts: only ids, flags, timestamps, rule file
  names and redacted notices.
"""

import hashlib
import json
import os
import re
import tempfile
import time

from .redact import looks_secret, redact_obj
from .store import STORE_DIR, SecretRefused, atomic_write

MAX_AGE_SECONDS = 7 * 24 * 3600
_SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]+")


def is_off(root):
    """True when either the committed or local OFF switch is present."""
    nsit_dir = os.path.join(root, STORE_DIR)
    return os.path.exists(os.path.join(nsit_dir, "OFF")) or os.path.exists(os.path.join(nsit_dir, "state", "OFF"))


def temp_state_dir():
    base = os.environ.get("TMPDIR") or tempfile.gettempdir()
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return os.path.join(base, "nsit-%d" % uid)


def safe_session_key(session_id):
    """The state file's name. A session id that looks secret is never part of a file name: it is hashed."""
    session_id = str(session_id or "").strip()
    if looks_secret(session_id):
        return "h-" + hashlib.sha1(session_id.encode("utf-8", "replace")).hexdigest()[:20] + ".json"
    cleaned = _SAFE_ID.sub("_", session_id).strip("._")
    return (cleaned[:80] or "unknown") + ".json"


def _active_session_path(root):
    digest = hashlib.sha1(os.path.realpath(root).encode("utf-8", "replace")).hexdigest()[:16]
    return os.path.join(temp_state_dir(), "active-%s.json" % digest)


def set_active_session(root, session_id):
    """Remember which session just invoked a hook in `root`, in temp state only (never inside the project)."""
    sid = re.sub(r"[^A-Za-z0-9_.:-]", "", str(session_id or ""))[:100]
    if not root or not sid or looks_secret(sid):
        return
    tmp_dir = temp_state_dir()
    os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
    p = _active_session_path(root)
    payload = json.dumps({"session_id": sid, "updated_at": time.time()}, separators=(",", ":")) + "\n"
    atomic_write(p, payload.encode("utf-8"))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def get_active_session(root, max_age=600):
    """Fallback session id for a CLI call launched from Bash when --session and env var are absent."""
    if not root:
        return ""
    data = _read_json(_active_session_path(root))
    if not data or time.time() - float(data.get("updated_at") or 0) > max_age:
        return ""
    return str(data.get("session_id") or "")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _merge_state(older, newer):
    if not older:
        return dict(newer)
    if not newer:
        return dict(older)
    out = dict(older)
    out.update(newer)
    for key in ("reminded", "used_records", "loaded_rules", "pending_notices"):
        combined = list(dict.fromkeys((older.get(key) or []) + (newer.get(key) or [])))
        if combined:
            out[key] = combined
    return out


def load_session(root, session_id, store_exists=None):
    """Return the session state dict (empty when none exists yet)."""
    if not session_id:
        return {}
    if store_exists is None:
        store_exists = os.path.isfile(os.path.join(root, STORE_DIR, "events.jsonl"))
    fname = safe_session_key(session_id)
    tmp_path = os.path.join(temp_state_dir(), fname)
    if not store_exists:
        return _read_json(tmp_path)
    proj_path = os.path.join(root, STORE_DIR, "state", fname)
    tmp_data = _read_json(tmp_path) if os.path.isfile(tmp_path) else {}
    proj_data = _read_json(proj_path) if os.path.isfile(proj_path) else {}
    return _merge_state(tmp_data, proj_data)


def save_session(root, session_id, state, names=(), store_exists=None):
    """Persist session state, redacting every string first. Removes any migrated temp file."""
    if not session_id:
        return
    if store_exists is None:
        store_exists = os.path.isfile(os.path.join(root, STORE_DIR, "events.jsonl"))
    clean = redact_obj(dict(state), names)
    clean["updated_at"] = time.time()
    raw = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    if looks_secret(raw, names):
        raise SecretRefused("session state still looked secret after redaction; not written")
    fname = safe_session_key(session_id)
    tmp_dir = temp_state_dir()
    tmp_path = os.path.join(tmp_dir, fname)
    if store_exists:
        state_dir = os.path.join(root, STORE_DIR, "state")
        os.makedirs(state_dir, exist_ok=True)
        dest = os.path.join(state_dir, fname)
        atomic_write(dest, (raw + "\n").encode("utf-8"))
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
        if os.path.isfile(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    else:
        os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
        try:
            os.chmod(tmp_dir, 0o700)
        except OSError:
            pass
        atomic_write(tmp_path, (raw + "\n").encode("utf-8"))
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass


def clean_old_state(root, store_exists=None, max_age=MAX_AGE_SECONDS):
    """Remove session state files older than max_age seconds. Never creates directories."""
    if store_exists is None:
        store_exists = os.path.isfile(os.path.join(root, STORE_DIR, "events.jsonl"))
    cutoff = time.time() - max_age
    dirs = [temp_state_dir()]
    if store_exists:
        dirs.append(os.path.join(root, STORE_DIR, "state"))
    skip = {"lock", "OFF", "loads.json", "errors.log"}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if name in skip or not name.endswith(".json") or name.startswith("."):
                continue
            p = os.path.join(d, name)
            try:
                if os.path.isfile(p) and os.stat(p).st_mtime < cutoff:
                    os.unlink(p)
            except OSError:
                continue


def record_rule_load(store, rule_filename):
    """Record in state/loads.json that one of nsit's path-scoped rules files loaded (rule H3)."""
    if not store.exists():
        return
    base = os.path.basename(rule_filename)
    if not (base.startswith("nsit-") and base.endswith(".md")):
        return
    loads_path = os.path.join(store.state_dir, "loads.json")
    with store.lock():
        cur = _read_json(loads_path)
        entry = cur.get(base) if isinstance(cur.get(base), dict) else {}
        cur[base] = {"count": int(entry.get("count") or 0) + 1, "last_at": store._now()}
        clean = redact_obj(cur, store.names)
        raw = json.dumps(clean, ensure_ascii=False, indent=2) + "\n"
        if not looks_secret(raw, store.names):
            atomic_write(loads_path, raw.encode("utf-8"))
