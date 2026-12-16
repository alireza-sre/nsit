"""Hardening: path guards catch Bash writes, no hook crashes or hangs Claude, and nsit leaves no trace in a project
where nothing happened.

Run: python3 -m unittest discover -s tests
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import nsit_testlib as T

EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "InstructionsLoaded",
    "Stop",
    "PreCompact",
    "SessionEnd",
    "Notification",
)


def run_hook(root, payload, bin_path=T.BIN, env=None, timeout=20):
    e = dict(os.environ, CLAUDE_PLUGIN_ROOT=os.path.dirname(os.path.dirname(bin_path)), CLAUDE_PROJECT_DIR=root)
    e.pop("NSIT_PROBE_DIR", None)
    e.pop("NSIT_PROBE_EMIT", None)
    e.update(env or {})
    t0 = time.monotonic()
    data = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    r = subprocess.run(
        [sys.executable, bin_path, "hook"],
        input=data.encode() if isinstance(data, str) else data,
        cwd=root,
        env=e,
        capture_output=True,
        timeout=timeout,
    )
    return r, time.monotonic() - t0


class BashWritesTests(unittest.TestCase):
    """A path guard at level block, through the real PreToolUse hook."""

    WRITES = [
        "sed -i 's/1099/1299/' generated/prices.py",
        "echo x > generated/prices.py",
        "printf x | tee -a generated/prices.py",
        "python3 -c \"open('generated/prices.py', 'w').write('x')\"",
        "cat > generated/prices.py <<'EOF'\nx\nEOF",
        "bash -c 'echo x >> generated/prices.py'",
        "cd generated && sed -i 's/a/b/' prices.py",
        "cd src; cd ../generated; echo x > prices.py",
        "find generated -name '*.py' -exec sed -i 's/a/b/' {} +",
        "find . -name prices.py -delete",
        "ls generated/*.py | xargs sed -i 's/a/b/'",
        "ln -sf /tmp/x generated/prices.py",
        "rsync /tmp/x generated/prices.py",
        "cp /tmp/x generated/",
        "dd if=/dev/zero of=generated/prices.py count=1",
        "git checkout -- generated/prices.py",
    ]
    READS = [
        "cat generated/prices.py",
        "grep -n mug generated/prices.py",
        "cd generated && cat prices.py",
        "find generated -name '*.py'",
        "find src -exec sed -i 's/a/b/' {} +",
        "grep -l x src/ | xargs sed -i 's/a/b/'",
        "ls generated > /tmp/nsit-list.txt",
        "scripts/gen.sh",
    ]

    @classmethod
    def setUpClass(cls):
        cls.root = T.tmp_project(
            files={
                "generated/prices.py": "PRICES = {}\n",
                "src/a.py": "",
                "scripts/gen.sh": "#!/bin/sh\n",
                "CLAUDE.md": "# P\n",
            }
        )
        r = T.cli(
            cls.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "gen.files",
            "--text",
            "Never hand-edit generated/",
            "--why",
            "scripts/gen.sh rebuilds it",
            "--guard",
            "tool=Edit,path=generated/**,level=block",
        )
        assert r.returncode == 0, r.stdout + r.stderr

    @classmethod
    def tearDownClass(cls):
        T.remove(cls.root)

    def decision(self, cmd):
        r, _t = run_hook(
            self.root,
            {
                "hook_event_name": "PreToolUse",
                "session_id": "s",
                "cwd": self.root,
                "prompt_id": "p",
                "tool_use_id": "t",
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
            },
        )
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        out = json.loads(r.stdout) if r.stdout.strip() else {}
        return (out.get("hookSpecificOutput") or {}).get("permissionDecision"), out

    def test_writes_through_bash_are_blocked(self):
        for cmd in self.WRITES:
            with self.subTest(cmd=cmd):
                decision, out = self.decision(cmd)
                self.assertEqual(decision, "deny")
                reason = out["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertRegex(reason, r"^(Blocked by project record r[0-9a-f]{6}|nsit\b)")  # rule H5

    def test_reads_and_other_folders_are_not(self):
        for cmd in self.READS:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.decision(cmd)[0])


class NeverCrashTests(unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project(files={"CLAUDE.md": "# P\n\n- Use tabs.\n"})
        self.addCleanup(T.remove, self.root)
        r = T.cli(
            self.root,
            "remember",
            "--kind",
            "rule",
            "--slot",
            "a.b",
            "--text",
            "Use tabs",
            "--why",
            "x",
            "--ends",
            "merged:feature",
            "--anchor",
            "src/a.py",
        )
        self.assertEqual(r.returncode, 0)

    def assertFailsOpen(self, payload, **kw):
        r, took = run_hook(self.root, payload, **kw)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn(b"Traceback", r.stderr)
        out = r.stdout.decode("utf-8", "replace").strip()
        if out and not (isinstance(payload, dict) and payload.get("hook_event_name") == "PreCompact"):
            json.loads(out)
        return r, took

    def test_malformed_input_of_every_kind(self):
        junk = [b"", b"not json", b"\xff\xfe\x00garbage", b"[1, 2, 3]", b"null", b'"a string"', b"{" * 5000]
        for raw in junk:
            with self.subTest(raw=raw[:20]):
                r, _t = self.assertFailsOpen(raw)
                self.assertEqual(r.stdout, b"")
        odd_fields = [
            {"session_id": {"x": 1}, "cwd": 42, "prompt": ["list"], "tool_input": "a string"},
            {"session_id": "s", "cwd": "/nonexistent/dir", "tool_name": None, "tool_input": None},
            {
                "session_id": "../../etc/passwd",
                "cwd": self.root,
                "tool_name": "Edit",
                "tool_input": {"file_path": "/etc/passwd", "old_string": 1, "new_string": None},
            },
            {
                "session_id": "s" * 5000,
                "cwd": self.root,
                "prompt": "from now on " * 20000,
                "tool_name": "Bash",
                "tool_input": {"command": "sed -i " + "x" * 100000},
                "tool_response": [1],
                "error": {"a": 1},
            },
            {
                "session_id": "s",
                "cwd": self.root,
                "source": 7,
                "load_reason": "path_glob_match",
                "file_path": ["x"],
                "stop_hook_active": "yes",
                "last_assistant_message": None,
            },
        ]
        for event in EVENTS:
            for fields in odd_fields:
                with self.subTest(event=event, fields=str(fields)[:40]):
                    self.assertFailsOpen(dict(fields, hook_event_name=event))

    def test_a_read_hook_decides_before_loading_anything(self):
        """PostToolUse now hears every Read: an ordinary Read must cost nothing and write nothing."""
        before = {
            p: os.stat(os.path.join(self.root, ".claude/nsit", p)).st_mtime_ns
            for p in os.listdir(os.path.join(self.root, ".claude/nsit"))
        }
        code = (
            "import sys; sys.path.insert(0, %r); from nsit import hook as H; "
            "H._on_post_tool({'tool_name': 'Read', 'session_id': 's', 'tool_input': {'file_path': %r}}, %r); "
            "print(sorted(m for m in sys.modules if m.startswith('nsit.')))"
            % (T.SOLUTION, os.path.join(self.root, "src/a.py"), self.root)
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.stdout.strip(), "['nsit.hook']", r.stderr)
        after = {
            p: os.stat(os.path.join(self.root, ".claude/nsit", p)).st_mtime_ns
            for p in os.listdir(os.path.join(self.root, ".claude/nsit"))
        }
        self.assertEqual(after, before)
        for path in (os.path.join(self.root, "src/a.py"), ["x"], None, 7, "/etc/nsit-x.md"):
            with self.subTest(path=path):
                r, took = self.assertFailsOpen(
                    {
                        "hook_event_name": "PostToolUse",
                        "tool_name": "Read",
                        "session_id": "s",
                        "cwd": self.root,
                        "tool_input": {"file_path": path},
                    }
                )
                self.assertEqual(r.stdout, b"")
                self.assertLess(took, 2.0)

    def test_a_held_store_lock_never_hangs_a_hook(self):
        os.makedirs(os.path.join(self.root, ".claude/nsit/state"), exist_ok=True)
        fd = os.open(os.path.join(self.root, ".claude/nsit/state/lock"), os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.remove(os.path.join(self.root, "src/a.py")) if os.path.exists(os.path.join(self.root, "src/a.py")) else None
        for payload in (
            {"hook_event_name": "SessionStart", "source": "startup"},
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "git merge x"},
                "tool_response": {"stdout": ""},
            },
            {"hook_event_name": "UserPromptSubmit", "prompt": "From now on use spaces."},
        ):
            with self.subTest(event=payload["hook_event_name"]):
                _r, took = self.assertFailsOpen(dict(payload, session_id="s", cwd=self.root))
                self.assertLess(took, 4.0, "a hook waited %.1f s on the lock" % took)

    def test_a_module_that_doesnt_load_fails_open(self):
        plugin = tempfile.mkdtemp(prefix="nsit-broken-")
        self.addCleanup(T.remove, plugin)
        shutil.copytree(T.SOLUTION, os.path.join(plugin, "solution"), ignore=shutil.ignore_patterns("__pycache__"))
        for mod in ("hook.py", "cli.py"):
            target = os.path.join(plugin, "solution", "nsit", mod)
            with open(target) as fh:
                original = fh.read()
            with open(target, "w") as fh:
                fh.write("def broken(:\n" + original)  # what an older Python sees in newer syntax
            with self.subTest(module=mod):
                r, _t = self.assertFailsOpen(
                    {"hook_event_name": "SessionStart", "session_id": "s", "cwd": self.root},
                    bin_path=os.path.join(plugin, "solution", "bin", "nsit"),
                )
                self.assertEqual(r.stdout, b"")
                self.assertIn(b"skipping", r.stderr)
            with open(target, "w") as fh:
                fh.write(original)


class NoTraceTests(unittest.TestCase):
    """A project where nothing worth keeping happened looks exactly as before every hook ran."""

    def snapshot(self, root):
        out = {}
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for f in files:
                p = os.path.join(dirpath, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, root)] = fh.read()
            for d in dirnames:
                out[os.path.relpath(os.path.join(dirpath, d), root) + "/"] = b""
        return out

    def session(self, root, tmp):
        env = {"TMPDIR": tmp}
        sid = "quiet-1"
        calls = [
            {"hook_event_name": "SessionStart", "source": "startup"},
            {"hook_event_name": "UserPromptSubmit", "prompt": "Add a helper; keep it short because it's simple."},
            {"hook_event_name": "UserPromptSubmit", "prompt": "From now on we use tabs, because the linter says so."},
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(root, "src/a.py"), "old_string": "", "new_string": "x = 1\n"},
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(root, "src/a.py")},
                "tool_response": {},
            },
            {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "python3 -m pytest"}},
            {
                "hook_event_name": "PostToolUseFailure",
                "tool_name": "Bash",
                "tool_input": {"command": "python3 -m pytest"},
                "error": "Exit code 1\nNo module named pytest",
                "is_interrupt": False,
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "python3 -m unittest discover"},
                "tool_response": {"stdout": "OK"},
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "git merge main"},
                "tool_response": {"stdout": ""},
            },
            {
                "hook_event_name": "InstructionsLoaded",
                "load_reason": "path_glob_match",
                "file_path": os.path.join(root, ".claude/rules/nsit-x.md"),
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": os.path.join(root, "src/a.py")},
                "tool_response": {},
            },
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": os.path.join(root, ".claude/rules/nsit-x.md")},
                "tool_response": {},
            },
            {"hook_event_name": "Stop", "stop_hook_active": False},
            {"hook_event_name": "PreCompact", "trigger": "manual"},
            {"hook_event_name": "SessionStart", "source": "compact"},
            {"hook_event_name": "Stop", "stop_hook_active": True},
        ]
        for i, c in enumerate(calls):
            r, _t = run_hook(
                root,
                dict({"session_id": sid, "cwd": root, "prompt_id": "p-%d" % i, "tool_use_id": "t-%d" % i}, **c),
                env=env,
            )
            self.assertEqual((r.returncode, r.stderr), (0, b""), c["hook_event_name"])

    def check(self, files):
        root = T.tmp_project(files=files)
        tmp = tempfile.mkdtemp(prefix="nsit-tmp-")
        self.addCleanup(T.remove, root)
        self.addCleanup(T.remove, tmp)
        before = self.snapshot(root)
        self.session(root, tmp)
        self.assertEqual(self.snapshot(root), before)

    def test_no_claude_md(self):
        self.check({"src/a.py": ""})

    def test_a_clean_hand_written_claude_md(self):
        self.check(
            {
                "src/a.py": "",
                "CLAUDE.md": "# P\n\n- Use tabs.\n- Run `make test` before pushing.\n",
                "Makefile": "test:\n\ttrue\n",
            }
        )

    def test_a_missing_path_is_flagged_but_nothing_is_written(self):
        self.check(
            {"src/a.py": "", "CLAUDE.md": "# P\n\n- Before committing, run `scripts/lint.sh`.\n", "scripts/gen.sh": ""}
        )


if __name__ == "__main__":
    unittest.main()
