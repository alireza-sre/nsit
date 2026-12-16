"""The store: `.claude/nsit/events.jsonl`, append-only, one JSON event per line (DESIGN.md sections 4-5).

    {"v":1,"op":"add","id":"r3f9a1c","at":"2026-12-14T10:02:11Z","session":"…","record":{…}}
    {"v":1,"op":"set","id":"r3f9a1c","at":"…","session":"…","fields":{"status":"ended","reason":"…"}}

- Lazy: nothing is written into the project until the first record is added.
- Safe under concurrency: every write holds `fcntl.flock` on `state/lock`, and the lines of one change
  (an add and the supersede it causes) go out in a single `write()` with O_APPEND.
- Nothing secret-looking is written: every event is redacted field by field, then checked as a whole, and
  refused if anything still looks secret. Generated files go through write_generated(), which does the same.
"""

import contextlib
import json
import os
import re
import subprocess
import threading
import time

from . import records as R
from .redact import env_names, looks_secret, redact, redact_obj

try:
    import fcntl
except ImportError:  # not POSIX: no locking, nsit still works for a single session
    fcntl = None

STORE_DIR = os.path.join(".claude", "nsit")
GITIGNORE = "state/\n"
GITATTRIBUTES = "events.jsonl merge=union\nRECORDS.md merge=union\n"
SCHEMA = 1


class LockTimeout(RuntimeError):
    pass


class SecretRefused(RuntimeError):
    """Something about to be written still looked secret after redaction; nothing was written."""


class NeedsConsent(R.RecordError):
    """The change would replace a guarded record, which needs the person's consent."""


# Seconds to wait for the store lock. Hooks lower it (hook.run) so a stuck writer never reaches Claude Code's own
# hook timeout: the hook gives up, logs it and fails open.
LOCK_TIMEOUT = 5.0


def _exception_slot(rec):
    """`legacy.money-integer-cents` for an exception in src/shop/legacy/** to `conventions.money-integer-cents`."""
    first = rec["scope"][0][len("paths:") :].split(",")[0]
    parts = [p for p in first.split("/") if p and not any(c in p for c in "*?[")]
    folder = re.sub(r"[^a-z0-9_-]+", "-", (parts[-1] if parts else "paths").lower()).strip("-") or "paths"
    topic = rec["slot"].split(".", 1)[1] if "." in rec["slot"] else rec["slot"]
    return ("%s.%s" % (folder, topic))[: R.SLOT_MAX].rstrip("-_")


class AddResult:
    def __init__(self, verb, record, replaced=None, duplicate_of=None):
        self.verb = verb  # "saved" or "duplicate"
        self.record = record  # the saved record, or the one already saying it
        self.replaced = replaced  # id of the record this one superseded
        self.duplicate_of = duplicate_of  # id of the record that already says this

    @property
    def id(self):
        return self.record["id"]


def find_root(start=None):
    """The project root: nearest ancestor holding .claude/nsit/, else the git top level, else start."""
    start = os.path.realpath(start or os.getcwd())
    d = start
    while True:
        if os.path.isdir(os.path.join(d, STORE_DIR)):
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


def git_user(root):
    try:
        r = subprocess.run(["git", "-C", root, "config", "user.name"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return ""
    return R.one_line(r.stdout) if r.returncode == 0 else ""


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def local_today():
    return time.strftime("%Y-%m-%d", time.localtime())


def _expand_dir_scopes(root, raw_scope):
    """Turn bare existing project folder paths in `paths:src/foo` into `paths:src/foo/**`."""
    items = [raw_scope] if isinstance(raw_scope, str) else list(raw_scope or [])
    out = []
    for item in items:
        s = R.one_line(item)
        kind, sep, rest = s.partition(":")
        if sep and kind.strip().lower() == "paths":
            fixed = []
            for p in rest.split(","):
                c = p.strip()
                clean = c[2:] if c.startswith("./") else c
                if (
                    clean
                    and not clean.endswith("/")
                    and not any(ch in clean for ch in "*?[")
                    and ".." not in clean.split("/")
                    and not os.path.isabs(clean)
                    and os.path.isdir(os.path.join(root, clean))
                ):
                    c = clean + "/**"
                if c:
                    fixed.append(c)
            out.append("paths:" + ",".join(fixed) if fixed else s)
        else:
            out.append(item)
    return out


def atomic_write(path, data):
    """Replace a file's bytes in one step (temp file + rename), keeping its mode."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.nsit-tmp-%d-%d" % (os.path.basename(path), os.getpid(), threading.get_ident()))
    try:
        mode = os.stat(path).st_mode & 0o7777
    except OSError:
        mode = 0o644
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class Store:
    def __init__(self, root, now=None, today=None):
        self.root = os.path.realpath(root)
        self.dir = os.path.join(self.root, STORE_DIR)
        self.events_path = os.path.join(self.dir, "events.jsonl")
        self.state_dir = os.path.join(self.dir, "state")
        self.lock_path = os.path.join(self.state_dir, "lock")
        self._now = now or utc_now
        self._today = today or local_today
        self._local = threading.local()
        self._names = None

    # ---- reading ----

    def exists(self):
        return os.path.isfile(self.events_path)

    @property
    def names(self):
        """Variable names from the project's .env* files (in memory only), for redact()."""
        if self._names is None:
            self._names = env_names(self.root)
        return self._names

    def redact_obj(self, obj):
        return redact_obj(obj, self.names)

    def looks_secret(self, text):
        return looks_secret(text, self.names)

    def redact(self, text):
        return redact(text, self.names)

    def read_lines(self):
        try:
            with open(self.events_path, encoding="utf-8", errors="replace") as fh:
                return fh.read().split("\n")
        except FileNotFoundError:
            return []

    def replay(self):
        return R.replay(self.read_lines())

    # ---- locking ----

    @contextlib.contextmanager
    def lock(self, timeout=None):
        """Exclusive lock on state/lock, re-entrant within one thread. Creates state/ (store must be wanted)."""
        depth = getattr(self._local, "depth", 0)
        if depth:
            self._local.depth = depth + 1
            try:
                yield
            finally:
                self._local.depth -= 1
            return
        timeout = LOCK_TIMEOUT if timeout is None else timeout
        os.makedirs(self.state_dir, exist_ok=True)
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if fcntl is not None:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise LockTimeout("another nsit process held the store lock for %.1f s" % timeout) from None
                        time.sleep(0.005)
            self._local.depth = 1
            try:
                yield
            finally:
                self._local.depth = 0
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    # ---- writing ----

    def _init(self):
        """Create the store on the first record: dir, state/, .gitignore, .gitattributes."""
        os.makedirs(self.state_dir, exist_ok=True)
        for name, text in ((".gitignore", GITIGNORE), (".gitattributes", GITATTRIBUTES)):
            p = os.path.join(self.dir, name)
            if not os.path.exists(p):
                atomic_write(p, text.encode())

    def _event(self, op, rid, session, body_key, body):
        ev = {
            "v": SCHEMA,
            "op": op,
            "id": rid,
            "at": self._now(),
            "session": R.one_line(session)[:100] or R.UNKNOWN,
            body_key: body,
        }
        return redact_obj(ev, self.names)

    def append(self, events):
        """Append events as lines, in one write() under the lock. Refuses anything still secret-looking."""
        lines = [json.dumps(ev, ensure_ascii=False, separators=(",", ":")) for ev in events]
        for line in lines:
            if looks_secret(line, self.names):
                raise SecretRefused("an event still looked secret after redaction; nothing was written")
        data = ("\n".join(lines) + "\n").encode("utf-8")
        with self.lock():
            self._init()
            fd = os.open(self.events_path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                size = os.fstat(fd).st_size
                if size and os.pread(fd, 1, size - 1) != b"\n":
                    data = b"\n" + data  # never glue onto a line someone left unfinished
                written = os.write(fd, data)
                if written != len(data):
                    raise OSError("short write to events.jsonl (%d of %d bytes)" % (written, len(data)))
            finally:
                os.close(fd)

    def add(self, fields, session="", consent=()):
        """Keep a new record. A record already live in its slot is superseded by it.

        Refused (verb "duplicate", nothing written) when a live record already says the same thing: the same
        instruction in the same slot, or the same text in another slot. Replacing a guarded record needs its
        id in `consent`. Raises RecordError for a bad field.
        """
        fields = dict(fields)
        origin = R.one_line(fields.get("origin") or "user").lower()
        me = git_user(self.root)
        if not R.one_line(fields.get("who")):
            fields["who"] = "claude" if origin in ("agent", "observed") else (me or R.UNKNOWN)
        elif (
            origin == "user"
            and me
            and not R.one_line(fields.get("via"))
            and R.one_line(fields["who"]).casefold() != me.casefold()
        ):
            fields["via"] = me  # relayed: someone else decided, the person passed it on
        if fields.get("scope"):
            fields["scope"] = _expand_dir_scopes(self.root, fields["scope"])
        rec = R.build(fields, when=self._today(), session=session, names=self.names)  # before any write
        with self.lock():
            rep = self.replay()
            if rec.get("overrides"):
                target = rep.get(rec["overrides"])
                if target is None or target.get("status") not in R.LIVE:
                    raise R.RecordError("overrides %s: no current record has that id" % rec["overrides"])
            cur = rep.in_slot(rec["slot"])
            if (
                cur is not None
                and R.is_global(cur)
                and not rec.get("overrides")
                and rec.get("scope")
                and all(x.startswith("paths:") for x in rec["scope"])
            ):
                # Rule H2: a folder rule saved into a global rule's slot is an exception to it, not its end.
                rec["overrides"] = cur["id"]
                rec["slot"] = _exception_slot(rec)
                cur = rep.in_slot(rec["slot"])
            if cur is not None and cur["status"] == "active" and R.material(cur) == R.material(rec):
                return AddResult("duplicate", cur, duplicate_of=cur["id"])
            norm = R.normalize_text(rec["text"])
            for other in rep.live():
                if other["slot"] != rec["slot"] and R.normalize_text(other.get("text")) == norm:
                    return AddResult("duplicate", other, duplicate_of=other["id"])
            if cur is None:
                # The same instruction in other words, with the same scope, under another slot: it replaces
                # that record instead of standing beside it (one current line per subject).
                stems = R.content_stems(rec["text"])
                scope = sorted(rec.get("scope") or ["global"])
                for other in rep.live():
                    if (
                        other["slot"] != rec["slot"]
                        and sorted(other.get("scope") or ["global"]) == scope
                        and rec.get("overrides") != other["id"]
                        and R.near_duplicate(stems, R.content_stems(other.get("text")))
                    ):
                        rec["slot"] = other["slot"]
                        cur = other
                        break
            if cur is not None and cur.get("guard") and cur["id"] not in set(consent or ()):
                raise NeedsConsent(
                    "%s carries a guard; replacing it needs the person's consent (they type "
                    '"allow %s")' % (cur["id"], cur["id"])
                )
            rid = R.new_id(rep.records)
            if cur is not None:
                rec["supersedes"] = cur["id"]
            events = [self._event("add", rid, session, "record", rec)]
            if cur is not None:
                events.append(
                    self._event(
                        "set",
                        cur["id"],
                        session,
                        "fields",
                        {"status": "superseded", "superseded_by": rid, "reason": "replaced by %s" % rid},
                    )
                )
                # Rule H2 survives a new version: exceptions to the old record now point at the new one.
                for other in rep.live():
                    if other.get("overrides") == cur["id"] and other["id"] != rid:
                        events.append(self._event("set", other["id"], session, "fields", {"overrides": rid}))
            self.append(events)
        saved = dict(events[0]["record"], id=rid)
        return AddResult("saved", saved, replaced=cur["id"] if cur is not None else None)

    def set(self, rid, fields, session=""):
        """Change fields of an existing record (status, reason, guard, …) with a `set` event."""
        checked = R.check_set(fields, self.names)
        if not self.exists():
            raise R.RecordError("no record %s: nothing is kept in this project yet" % rid)
        with self.lock():
            if self.replay().get(rid) is None:
                raise R.RecordError("no record %s" % rid)
            self.append([self._event("set", rid, session, "fields", checked)])
        return checked

    def write_generated(self, path, text):
        """Write a file nsit generates, only if its bytes change. Returns True when written."""
        text = self.redact(text)
        if looks_secret(text, self.names):
            raise SecretRefused("generated text still looked secret; %s not written" % os.path.basename(path))
        data = text.encode("utf-8")
        try:
            with open(path, "rb") as fh:
                if fh.read() == data:
                    return False
        except FileNotFoundError:
            pass
        atomic_write(path, data)
        return True

    def log_error(self, exc):
        """Append the exception's class and innermost file:line to state/errors.log. Never its message."""
        if not os.path.isdir(self.dir):
            return
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        where = "%s:%d" % (os.path.basename(tb.tb_frame.f_code.co_filename), tb.tb_lineno) if tb else "?"
        line = self.redact("%s %s at %s\n" % (self._now(), type(exc).__name__, where))
        os.makedirs(self.state_dir, exist_ok=True)
        fd = os.open(os.path.join(self.state_dir, "errors.log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
