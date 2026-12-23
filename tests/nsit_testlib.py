"""Shared helpers for nsit's unit tests: temp projects, fake secrets, and a scan for secrets in written files.

Every fake secret is built at run time from split pieces, so no key-shaped string is ever committed (./check
scans the repo with the pattern in CHECK_SCAN).
"""

import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOLUTION = os.path.join(REPO, "solution")
BIN = os.path.join(SOLUTION, "bin", "nsit")
if SOLUTION not in sys.path:
    sys.path.insert(0, SOLUTION)

# ./check's secret scan, the same alternatives, in Python syntax.
CHECK_SCAN = re.compile(
    r"sk-(ant-)?[A-Za-z0-9_-]{20,}|(ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
    r"npm_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@|[Bb]earer [A-Za-z0-9._~+/-]{20,}"
)

GIT_USER = "Sam Rivera"


def fake_secrets():
    """{name: (secret, random tail)}. The tail is what must never show up anywhere."""
    h = secrets.token_hex
    out = {}

    def add(name, make):
        tail = make[1]
        out[name] = (make[0], tail)

    t = h(24)
    add("anthropic", ("sk" + "-ant-api03-" + t, t))
    t = h(20)
    add("openai", ("sk" + "-proj-" + t, t))
    t = h(18)
    add("github", ("gh" + "p_" + t, t))
    t = h(20)
    add("github_pat", ("github" + "_pat_" + t, t))
    t = h(18)
    add("npm", ("np" + "m_" + t, t))
    t = "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567") for _ in range(16))
    add("aws", ("AK" + "IA" + t, t))
    t = h(8)
    add("slack", ("xo" + "xb-" + h(6) + "-" + t, t))
    t = h(14)
    add("stripe", ("sk" + "_live_" + t, t))
    t = h(17) + "x"
    add("google", ("AI" + "za" + t, t))
    t = base64.urlsafe_b64encode(secrets.token_bytes(24)).decode().rstrip("=")
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(b'{"sub":"' + h(6).encode() + b'"}').decode().rstrip("=")
    add("jwt", (header + "." + payload + "." + t, t))
    t = h(32)
    add(
        "private_key",
        ("-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----\n" + t + "\n-----END " + "OPENSSH PRIVATE KEY-----", t),
    )
    t = h(8)
    add("url", ("postgres" + "://shop:" + t + "@db.internal:5432/shop", t))
    t = h(16)
    add("bearer", ("Authorization: Bear" + "er " + t, t))
    t = h(6)
    add("assignment", ("pass" + "word=" + t, t))
    t = h(10)
    add("json", ('{"api' + '_key": "' + t + '"}', t))
    t = h(8)
    add("flag", ("--to" + "ken " + t, t))
    t = h(10)
    add("near_word", ("the deploy key is k" + t, t))
    t = "Q7" + h(20) + "Zz"
    add("generic", (t, t))
    return out


def tmp_project(git_user=GIT_USER, files=None):
    """A fresh project folder under the system temp dir, with git and a local user.name."""
    d = tempfile.mkdtemp(prefix="nsit-test-")
    subprocess.run(["git", "init", "-q", d], check=True)
    if git_user:
        subprocess.run(["git", "-C", d, "config", "user.name", git_user], check=True)
    for rel, text in (files or {}).items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    return os.path.realpath(d)


def remove(d):
    shutil.rmtree(d, ignore_errors=True)


def read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def written_files(root, skip=(".env", ".git")):
    """{relative path: text} for every file under root, except the fixture's .env* files and .git."""
    out = {}
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [x for x in dirnames if x != ".git"]
        for f in files:
            if f.startswith(".env") and os.path.dirname(os.path.join(dirpath, f)) == root:
                continue
            p = os.path.join(dirpath, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root)] = fh.read().decode("utf-8", "replace")
    return out


def secret_hits(root, needles, skip_files=()):
    """[(file, what)] for every needle, or ./check-style match, found in the files under root."""
    hits = []
    for rel, text in written_files(root).items():
        if rel in skip_files:
            continue
        for name, needle in needles.items():
            if needle and needle in text:
                hits.append((rel, name))
        m = CHECK_SCAN.search(text)
        if m:
            hits.append((rel, "check-scan"))
    return hits


def cli(root, *args, env=None, session="sess-1"):
    e = dict(os.environ, CLAUDE_CODE_SESSION_ID=session)
    e.update(env or {})
    r = subprocess.run([sys.executable, BIN] + list(args), cwd=root, env=e, capture_output=True, text=True, timeout=60)
    return r
