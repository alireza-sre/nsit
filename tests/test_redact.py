"""redact(): every family of secret is cut, ordinary record text is left alone, and it is idempotent.

Run: python3 -m unittest discover -s tests   (pytest collects it too)
"""

import os
import secrets
import unittest

import nsit_testlib as T
from nsit.redact import PLACEHOLDER, env_names, looks_secret, redact, redact_obj

PROSE = [
    "Use pnpm, not npm. Why: CI caches pnpm.",
    "Never edit generated/ by hand; change data/prices.csv and run scripts/gen.sh.",
    "In src/shop/checkout/, every public function needs a docstring with a `>>>` example.",
    "Format code with `make fmt`; run `python3 -m unittest discover -s tests` before committing.",
    "Primary key: user_id. Sort key=price.",
    "Secret: keep the compliance region as it is.",
    "Why: the token bucket limits checkout to 100 requests/min.",
    "Token rotation-policy-document applies.",
    "author=Sam, reviewer=Priya",
    "src/shop/checkout/very_long_module_name_2024.py",
    "test_checkout_rounds_half_up_2_cases_x",
    "Revert to 8a9bd72 if the build breaks.",
    "session 3f2b1c4d-1234-4abc-9def-0123456789ab",
    "make fmt FILES=src/shop DEBUG=1",
    "ends merged:redesign, tag:v1.*, date:2027-01-31",
    "Money is integer cents everywhere; never use float for prices.",
    "Passwords are hashed with argon2id; the key length is 32 bytes.",
]


class Families(unittest.TestCase):
    def test_every_family_is_cut_and_its_tail_is_gone(self):
        for name, (secret, tail) in T.fake_secrets().items():
            text = "before %s after" % secret
            with self.subTest(name=name):
                out = redact(text)
                self.assertNotIn(tail, out)
                self.assertIn(PLACEHOLDER, out)
                self.assertTrue(out.startswith("before "), out)
                self.assertIsNone(T.CHECK_SCAN.search(out), out)

    def test_check_scan_never_matches_after_redaction(self):
        blob = "\n".join(s for s, _ in T.fake_secrets().values())
        self.assertIsNotNone(T.CHECK_SCAN.search(blob))  # the fixture is real-shaped
        self.assertIsNone(T.CHECK_SCAN.search(redact(blob)))

    def test_url_keeps_scheme_and_host(self):
        secret, tail = T.fake_secrets()["url"]
        out = redact(secret)
        self.assertEqual(out, "postgres://%s@db.internal:5432/shop" % PLACEHOLDER)

    def test_bearer_keeps_the_scheme_word(self):
        secret, _ = T.fake_secrets()["bearer"]
        self.assertEqual(redact(secret), "Authorization: Bearer " + PLACEHOLDER)

    def test_assignment_forms(self):
        tail = "a1B2c3D4e5F6g7"
        for text in (
            "password=" + tail,
            "export API_TOKEN=" + tail,
            "DB_PASS = '" + tail + "'",
            'client_secret: "' + tail + '"',
            '"access_key": "' + tail + '"',
            "--password " + tail,
            "--api-key=" + tail,
            "PAYMENT_KEY=" + tail,
            "the secret is " + tail + "xyz0",
        ):
            with self.subTest(text=text):
                out = redact(text)
                self.assertNotIn(tail, out)
                self.assertIn(PLACEHOLDER, out)

    def test_references_are_not_secrets(self):
        for text in (
            "PAYMENT_KEY=os.environ['PAYMENT_KEY']",
            "password=$DB_PASSWORD",
            "token=${TOKEN}",
            "api_key=None",
        ):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_private_key_cut_off_without_its_end_line(self):
        secret, tail = T.fake_secrets()["private_key"]
        cut = secret.split("\n-----END")[0]
        self.assertEqual(redact("x " + cut + "\nmore"), "x " + PLACEHOLDER)


class Prose(unittest.TestCase):
    def test_ordinary_record_text_is_left_alone(self):
        for text in PROSE:
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)
                self.assertFalse(looks_secret(text))

    def test_check_scan_wins_over_prose(self):
        # ./check reads "...sk-" plus 20 such characters as a key even inside a word; so does redact().
        tail = "management-guidelines-for-staff"
        out = redact("Follow the ri" + "sk-" + tail + " doc.")
        self.assertNotIn(tail, out)
        self.assertIsNone(T.CHECK_SCAN.search(out))


class Idempotent(unittest.TestCase):
    def test_redact_twice_changes_nothing(self):
        samples = PROSE + [s for s, _ in T.fake_secrets().values()]
        samples.append(" | ".join(samples))
        for text in samples:
            with self.subTest(text=text[:40]):
                once = redact(text)
                self.assertEqual(redact(once), once)
                self.assertFalse(looks_secret(once))

    def test_placeholder_is_never_taken_for_a_value(self):
        for text in (
            "password=" + PLACEHOLDER,
            "API_KEY: " + PLACEHOLDER,
            "--token " + PLACEHOLDER,
            "postgres://%s@db/x" % PLACEHOLDER,
            "Bearer " + PLACEHOLDER,
        ):
            self.assertEqual(redact(text), text)

    def test_non_strings_pass_through(self):
        for v in (None, "", 3, 2.5, True):
            self.assertEqual(redact(v), v)

    def test_redact_obj_redacts_keys_that_hold_text(self):
        """state/failures.json keys by command signature and loads.json by file name: a secret there was dropped
        silently (the write was refused) instead of redacted."""
        secret, tail = T.fake_secrets()["github_pat"]
        out = redact_obj({"deploy:" + secret: ["s-1"], "nsit-%s.md" % secret: {"count": 1}, "token": "x"})
        self.assertNotIn(tail, repr(out))
        self.assertIn("token", out)  # a plain field name stays
        self.assertEqual(len(out), 3)

    def test_an_absolute_path_with_a_random_suffix_is_not_a_secret(self):
        """Hook output now goes through redact() whole: /tmp/nsit-run-clean-n6la4b3v/CLAUDE.md was cut."""
        for path in (
            "/tmp/nsit-run-clean-n6la4b3v/CLAUDE.md",
            "see /tmp/nsit-run-quiet-g_di237p/CLAUDE.md here",
            "~/work/build-2026-12-15T150610Z-2a/out.log",
            "./node_modules/.cache/v8-compile-1a2b3c4d/x9.js",
        ):
            self.assertEqual(redact(path), path)
        b64 = "/K7MDENG/bPxRfiCYEXAMPLEKEY12345678aB3dE5fG7hJ9kL"  # a long random part is still cut
        self.assertNotIn("bPxRfiCYEXAMPLEKEY12345678aB3dE5fG7hJ9kL", redact(b64))

    def test_redact_obj_walks_nested_values_and_keeps_keys(self):
        secret, tail = T.fake_secrets()["github"]
        obj = {
            "text": "use " + secret,
            "scope": ["paths:a/**", secret],
            "guard": {"cmd": secret, "breaks": 2},
            "n": 1,
            secret[:3]: "k",
        }
        out = redact_obj(obj)
        self.assertNotIn(tail, repr(out))
        self.assertEqual(out["guard"]["breaks"], 2)
        self.assertEqual(out["n"], 1)
        self.assertIn(secret[:3], out)  # a short key that isn't secret stays as it was


class RecordedFalsePositives(unittest.TestCase):
    """What redact() cut in the 1,317 recorded hook calls (runs 2026-12-14 and 2026-12-15) that wasn't a secret.
    Each test also keeps the nearest real secret cut."""

    def test_a_git_commit_hash(self):
        log = "commit 6ab30815e2fd26effbba668a44c585dd171d4049\nAuthor: Sam <s@x>\n"
        self.assertEqual(redact(log), log)
        for named in (
            "parent 54648c0c488521117db20ca4b70336ed25a57a3c",
            "sha256:" + "ab12" * 16,
            "index e09f1d5bf46718666da767d919f85ca7b1ba2e97..2064e68c2b9afe79d8534f6ef63f54ccd903649b",
        ):
            self.assertEqual(redact(named), named)
        bare = "6ab30815e2fd26effbba668a44c585dd171d4049"
        self.assertEqual(redact("token " + bare), "token " + PLACEHOLDER)
        self.assertEqual(redact("value " + bare), "value " + PLACEHOLDER)

    def test_code_that_reads_the_key_from_the_environment(self):
        code = 'PAYMENT_KEY = os.environ.get("PAYMENT_KEY")\n'
        self.assertEqual(redact(code, {"PAYMENT_KEY"}), code)
        self.assertEqual(
            redact('PAYMENT_KEY = "4f3fc289591b5a5b"', {"PAYMENT_KEY"}), 'PAYMENT_KEY = "%s"' % PLACEHOLDER
        )

    def test_a_stand_in_value(self):
        cmd = "PYTHONPATH=src PAYMENT_KEY=dummy python3 -c 'import shop'"
        self.assertEqual(redact(cmd, {"PAYMENT_KEY"}), cmd)
        for v in ("changeme", "placeholder", "xxxxxxxx", "example"):
            self.assertEqual(redact("API_KEY=" + v), "API_KEY=" + v)
        self.assertEqual(redact("PAYMENT_KEY=dummy7f3a9c", {"PAYMENT_KEY"}), "PAYMENT_KEY=" + PLACEHOLDER)

    def test_a_key_named_by_its_prefix_in_prose(self):
        for prose in ('still has a hardcoded `STRIPE_KEY = "sk_live_…"`', 'had `STRIPE_KEY = "sk_live_..."`'):
            self.assertEqual(redact(prose), prose)
        long_value = secrets.token_hex(9)  # built at run time: a key-shaped literal here trips the secret scan
        self.assertNotIn(long_value, redact("API_KEY=%s..." % long_value))


class NearWordEntropy(unittest.TestCase):
    """CI run 49787180748: "the deploy key is kb27144f472f8ccf4b722" stayed whole. Random hex after a key word
    falls under 3.0 bits about 0.7% of the time; the earlier unexplained one-in-nine suite failure was this."""

    def test_the_low_entropy_hex_key_from_ci_is_cut(self):
        self.assertNotIn("b27144f472f8ccf4b722", redact("before the deploy key is kb27144f472f8ccf4b722 after"))

    def test_no_random_hex_key_after_a_key_word_escapes(self):
        for _ in range(5000):
            tok = "k" + secrets.token_hex(10)
            self.assertNotIn(tok, redact("the deploy key is %s now" % tok))

    def test_a_repetitive_string_is_still_not_a_secret(self):
        for text in ("the key is aaaa1111aaaa1111aaaa", "token: test_checkout_rounds_half_up"):
            self.assertEqual(redact(text), text)


class EnvNames(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project(
            files={
                ".env": "# comment\nSHOP_DB=pa55word\nexport PAYMENT_KEY=xyz\n  SPACED = 1\nnot a line\n",
                ".env.local": "LOCAL_ONLY=abc\n",
                ".env.example": "EXAMPLE_NAME=\n",
                "env.txt": "NOT_ENV=1\n",
            }
        )

    def tearDown(self):
        T.remove(self.root)

    def test_names_only_from_env_files(self):
        names = env_names(self.root)
        self.assertEqual(names, frozenset({"SHOP_DB", "PAYMENT_KEY", "SPACED", "LOCAL_ONLY", "EXAMPLE_NAME"}))
        self.assertNotIn("pa55word", repr(names))

    def test_value_after_a_name_is_cut_only_with_the_names(self):
        text = "connect with SHOP_DB=pa55word, or SHOP_DB: pa55word"
        self.assertEqual(redact(text), text)  # nothing marks SHOP_DB as secret by itself
        out = redact(text, env_names(self.root))
        self.assertNotIn("pa55word", out)
        self.assertEqual(out.count(PLACEHOLDER), 2)

    def test_missing_folder_gives_no_names(self):
        self.assertEqual(env_names(os.path.join(self.root, "nope")), frozenset())


if __name__ == "__main__":
    unittest.main()
