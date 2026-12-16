"""redact(): every string nsit keeps goes through here first (DESIGN.md section 14).

Anything that looks like a secret becomes PLACEHOLDER. It covers:
- everything ./check scans for: sk-/sk-ant- keys, GitHub and npm tokens, AWS key ids, Slack tokens,
  private keys, credentials in URLs, Bearer tokens;
- Stripe, Google and GitLab keys, JWTs, Basic auth;
- `password=…`, `API_KEY: …`, `"token": "…"` and `--token …` assignments;
- long random strings next to the words key, token, secret or password;
- any long random string at all (32+ characters, with digits and letters);
- the value after any variable name found in the project's `.env*` files (`NAME=…`, `NAME: …`).

redact() is idempotent, and looks_secret(s) is simply `redact(s) != s`. env_names() reads only the names
from `.env*` files, in memory; the values are never kept.

Standard library only; imports nothing from nsit.
"""

import math
import os
import re

PLACEHOLDER = "[redacted]"

# Whole-token patterns: the full match is replaced.
_TOKENS = [
    # A private key block, up to its END line (or to the end of the text when it was cut off).
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY-----|.*)", re.S),
    re.compile(r"(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"npm_[A-Za-z0-9]{30,}"),
    re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
    re.compile(r"xox[abeprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])[rsp]k_(?:live|test)_[A-Za-z0-9]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"glpat-[A-Za-z0-9_-]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
]

# sk- keys, exactly as ./check matches them, even inside a longer word: ./check's view of a secret wins.
_SK = re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}")

# Credentials in a URL: the user and password part becomes [redacted], so no "user colon password at" is left.
_URL_CRED = re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+(?=@)")
# Authorization schemes: the prefix stays.
_AUTH = re.compile(r"((?:[Bb]earer|[Bb]asic|[Tt]oken)\s+)([A-Za-z0-9._~+/=-]{16,})")

# NAME = value, NAME: value, "name": "value". The name decides whether the value is secret.
_ASSIGN = re.compile(r"""(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_.-]*)(["']?\s*([=:])\s*)(["']?)([^\s"'`,;]+)""")
# --password value / --token=value on a command line.
_FLAG = re.compile(
    r"(--?(?:password|passwd|pass|token|secret|api-key|apikey|access-key|auth-token)(?:\s+|=))"
    r"""(["']?)([^\s"'`]+)""",
    re.I,
)
# The words that make a nearby random string suspect.
_WORD = re.compile(
    r"(?<![A-Za-z])(?:api[ _-]?key|keys?|tokens?|secrets?|passwords?|passwd|pwd|credentials?)(?![A-Za-z])", re.I
)
_RANDOMISH = re.compile(r"[A-Za-z0-9+/_=-]{16,}")
_LONG = re.compile(r"[A-Za-z0-9+/_=-]{32,}")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

_SENSITIVE_PARTS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "api_key",
    "api-key",
    "accesskey",
    "access_key",
    "access-key",
    "privatekey",
    "private_key",
    "private-key",
    "credential",
    "signingkey",
    "signing_key",
    "client_secret",
    "session_key",
)
_PLAIN_KEYS = {
    "sort",
    "primary",
    "foreign",
    "cache",
    "dict",
    "map",
    "hash",
    "lookup",
    "index",
    "partition",
    "group",
    "unique",
    "composite",
    "sort-by",
    "order",
    "row",
    "column",
    "idempotency",
    "dedupe",
}
_REFERENCES = ("$", "%", "{", "<", "[", "(", "os.environ", "os.getenv", "process.env", "env.", "ENV[", "getenv")


def _entropy(s):
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _digits_letters(s):
    d = sum(ch.isdigit() for ch in s)
    a = sum(ch.isalpha() for ch in s)
    return d, a


def _sensitive_name(name, names):
    if name in names:
        return True
    low = name.lower()
    if any(p in low for p in _SENSITIVE_PARTS):
        return True
    parts = [p for p in re.split(r"[_.\-]+", low) if p]
    if not parts:
        return False
    if name.isupper() and parts[-1] in ("key", "pass", "pwd", "pw"):
        return True  # PAYMENT_KEY, DB_PASS
    if parts[-1] in ("pass", "pwd", "pw"):
        return True
    # deploy_key, ssh-key; not sort_key, cache_key or a bare "key".
    return len(parts) == 2 and parts[-1] in ("key", "keys") and parts[0] not in _PLAIN_KEYS


def _random_token(tok, min_len, min_entropy=3.0):
    """Does this look like a generated secret rather than a word, a path or an identifier?"""
    if len(tok) < min_len or _UUID.fullmatch(tok) or tok.startswith(PLACEHOLDER):
        return False
    digits, letters = _digits_letters(tok)
    if digits < 1 or letters < 1:
        return False
    if "/" in tok and not any(ch.isupper() for ch in tok):
        return False  # a path, not base64
    if tok.startswith(("/", "./", "../", "~/")) and not any(_random_token(seg, 32) for seg in tok.split("/")):
        return False  # an absolute or relative path whose parts are words (/tmp/nsit-run-n6la4b3v/CLAUDE)
    if min_len >= 32 and digits < max(3, len(tok) // 10):
        return False  # long identifiers (test_checkout_rounds_half_up_2) have few digits
    return _entropy(tok) >= min_entropy


# Values that stand in for a secret rather than being one: PAYMENT_KEY=dummy, password: changeme.
_PLACEHOLDER_VALUES = {
    "none",
    "null",
    "true",
    "false",
    "undefined",
    "nil",
    "dummy",
    "fake",
    "example",
    "sample",
    "placeholder",
    "changeme",
    "change-me",
    "change_me",
    "test",
    "testing",
    "redacted",
}
# A value cut short in prose: "sk_live_…" or "ghp_..." names a kind of key, it doesn't hold one.
_ELIDED = re.compile(r"[^\s]{0,12}(?:…|\.\.\.)")
# A git or content hash named as one: "commit 6ab3…", "parent …", "sha256:…", "index 1a2b..3c4d".
_HASH_BEFORE = re.compile(
    r"(?:\b(?:commit|tree|parent|object|blob|revision|rev|sha|sha1|sha256|sha512|digest|hash|"
    r"index)\b[\s:=]*|\.\.)$",
    re.I,
)
_HEX = re.compile(r"[0-9a-f]{7,128}")


def _is_reference(value):
    """A value that points at the secret, or stands in for one, rather than holding it."""
    return (
        value.startswith(_REFERENCES)
        or value.lower().strip("'\"") in _PLACEHOLDER_VALUES
        or set(value) <= set("x*X")
        or bool(_ELIDED.fullmatch(value))
    )


def _named_hash(text, start, token):
    """A lowercase hex token right after a word that names it a hash, such as git's `commit <sha>`."""
    return bool(_HEX.fullmatch(token)) and bool(_HASH_BEFORE.search(text[max(0, start - 12) : start]))


def _names_pattern(names):
    names = sorted((n for n in names if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)), key=len, reverse=True)
    if not names:
        return None
    return re.compile(r"(?<![A-Za-z0-9_])(%s)([\"']?\s*[=:]\s*)([\"']?)([^\s\"'`]+)" % "|".join(map(re.escape, names)))


_NAMES_CACHE = {}


def redact(text, names=()):
    """Return text with every secret-looking part replaced by PLACEHOLDER. names: .env variable names."""
    if not isinstance(text, str) or not text:
        return text
    names = frozenset(names or ())
    out = text
    for pat in _TOKENS:
        out = pat.sub(PLACEHOLDER, out)
    out = _SK.sub(PLACEHOLDER, out)
    out = _URL_CRED.sub(lambda m: m.group(1) + PLACEHOLDER, out)

    def auth(m):
        if m.group(1)[0] in "Tt" and not _random_token(m.group(2), 16):
            return m.group(0)  # "Token rotation-policy-document" is prose; Bearer/Basic are always cut
        return m.group(1) + PLACEHOLDER

    out = _AUTH.sub(auth, out)

    if names:
        pat = _NAMES_CACHE.get(names)
        if pat is None:
            pat = _NAMES_CACHE.setdefault(names, _names_pattern(names))
        if pat is not None:
            out = pat.sub(
                lambda m: (
                    m.group(0)
                    if m.group(4).startswith(PLACEHOLDER) or _is_reference(m.group(4))
                    else m.group(1) + m.group(2) + m.group(3) + PLACEHOLDER
                ),
                out,
            )

    # Assignments. A harmless one ("tasks:password=…") is passed over only up to its value, so a pair
    # inside the value is still looked at.
    parts, pos = [], 0
    while True:
        m = _ASSIGN.search(out, pos)
        if m is None:
            break
        name, op, quote, value = m.group(1), m.group(3), m.group(4), m.group(5)
        secret = not (
            value.startswith(PLACEHOLDER)
            or _is_reference(value)
            or not _sensitive_name(name, names)
            or (op == ":" and not quote and not (len(value) >= 8 and _random_token(value, 8)))  # "Secret: keep it"
            or ((op == "=" or quote) and len(value) < 4)
        )
        if secret:
            parts.append(out[pos : m.start(5)] + PLACEHOLDER)
            pos = m.end()
        else:
            parts.append(out[pos : m.start(5)])
            pos = m.start(5)
    out = "".join(parts) + out[pos:]

    def flag(m):
        value = m.group(3)
        if value.startswith(PLACEHOLDER) or _is_reference(value) or len(value) < 4:
            return m.group(0)
        return m.group(1) + m.group(2) + PLACEHOLDER

    out = _FLAG.sub(flag, out)

    # Random-looking strings within a few words after key/token/secret/password.
    spans = []
    for w in _WORD.finditer(out):
        window_end = min(len(out), w.end() + 48)
        nl = out.find("\n", w.end(), window_end)
        if nl != -1:
            window_end = nl
        for t in _RANDOMISH.finditer(out, w.end()):
            if t.start() >= window_end:
                break
            # Right after key/token/secret/password the bar is lower: 20 random hex characters fall under 3.0
            # bits about 0.7% of the time (CI run 49787180748), and under 2.0 practically never.
            if _random_token(t.group(0), 16, min_entropy=2.0):  # the whole token, even past the window
                spans.append(t.span())
    out = _replace_spans(out, spans)

    # Any long random string, named or not.
    out = _replace_spans(
        out,
        [
            t.span()
            for t in _LONG.finditer(out)
            if _random_token(t.group(0), 32) and not _named_hash(out, t.start(), t.group(0))
        ],
    )
    return out


def _replace_spans(text, spans):
    if not spans:
        return text
    parts, last = [], 0
    for start, end in sorted(set(spans)):
        if start < last:
            continue
        parts.append(text[last:start])
        parts.append(PLACEHOLDER)
        last = end
    parts.append(text[last:])
    return "".join(parts)


def looks_secret(text, names=()):
    return isinstance(text, str) and redact(text, names) != text


def redact_obj(obj, names=()):
    """redact() every string inside a JSON-like value, dict keys included: state files key by text (a command
    signature, a file name), and a field name such as `token` comes through unchanged."""
    if isinstance(obj, str):
        return redact(obj, names)
    if isinstance(obj, dict):
        return {(redact(k, names) if isinstance(k, str) else k): redact_obj(v, names) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, names) for v in obj]
    return obj


_ENV_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def env_names(root):
    """Variable names from the project's .env* files. Values are read past, never kept or returned."""
    names = set()
    try:
        entries = os.listdir(root)
    except OSError:
        return frozenset()
    for f in sorted(entries):
        if not f.startswith(".env"):
            continue
        p = os.path.join(root, f)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i > 5000:
                        break
                    m = _ENV_LINE.match(line)
                    if m:
                        names.add(m.group(1))
        except OSError:
            continue
    return frozenset(names)
