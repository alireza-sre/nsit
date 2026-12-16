"""Concurrent writers: processes and threads adding and regenerating at once lose nothing and break nothing.

Run: python3 -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
import unittest

import nsit_testlib as T
from nsit import render as V
from nsit import store as S

CHILD = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, {solution!r})
    from nsit.store import Store
    from nsit.render import regenerate
    root, n, m, go = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    while not os.path.exists(go):
        time.sleep(0.001)
    st = Store(root)
    for k in range(m):
        st.add({{"kind": "rule", "slot": "p%d.s%d" % (n, k), "text": "Process %d rule %d" % (n, k), "why": "test"}},
               session="proc-%d" % n)
        st.add({{"kind": "rule", "slot": "shared.slot", "text": "Shared from %d number %d" % (n, k), "why": "test"}},
               session="proc-%d" % n)
        if k % 3 == 0:
            regenerate(st)
""")


class Check:
    def assert_consistent(self, root, adds_expected, shared_expected):
        st = S.Store(root)
        lines = [x for x in st.read_lines() if x.strip()]
        events = [json.loads(x) for x in lines]  # every line is whole JSON
        adds = [e for e in events if e["op"] == "add"]
        self.assertEqual(len(adds), adds_expected)
        self.assertEqual(len({e["id"] for e in adds}), adds_expected)
        rep = st.replay()
        self.assertEqual(rep.broken, [])
        slots = {}
        for r in rep.live():
            slots.setdefault(r["slot"], []).append(r["id"])
        self.assertTrue(all(len(v) == 1 for v in slots.values()), slots)
        shared = [r for r in rep.records.values() if r["slot"] == "shared.slot"]
        self.assertEqual(len(shared), shared_expected)
        # One straight chain: every shared record but the first replaced exactly one, each replaced once.
        links = [r.get("supersedes") for r in shared if r.get("supersedes")]
        self.assertEqual(len(links), shared_expected - 1)
        self.assertEqual(len(set(links)), shared_expected - 1)
        superseded = {r["id"] for r in shared if r["status"] == "superseded"}
        self.assertEqual(set(links), superseded)
        for r in shared:
            if r["status"] == "superseded":
                self.assertEqual(rep.get(r["superseded_by"])["supersedes"], r["id"])
        sets = [e for e in events if e["op"] == "set"]
        self.assertEqual(len(sets), shared_expected - 1)  # no supersede line was lost


class Processes(Check, unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project(
            files={"CLAUDE.md": "# Project\n\n<!-- DO NOT EDIT -->\nkeep\n<!-- END DO NOT EDIT -->\n"}
        )

    def tearDown(self):
        T.remove(self.root)

    def test_parallel_adds_and_regenerates(self):
        n, m = 8, 6
        go = os.path.join(self.root, "go")
        code = CHILD.format(solution=T.SOLUTION)
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", code, self.root, str(i), str(m), go],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for i in range(n)
        ]
        time.sleep(0.3)
        open(go, "w").close()
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err)
        os.unlink(go)
        self.assert_consistent(self.root, adds_expected=n * m * 2, shared_expected=n * m)
        st = S.Store(self.root)
        V.regenerate(st)
        self.assertEqual(V.regenerate(st).changed, [])
        text = T.read(self.root, "CLAUDE.md")
        self.assertEqual(text.count(V.BEGIN), 1)
        self.assertIn("<!-- DO NOT EDIT -->\nkeep\n<!-- END DO NOT EDIT -->\n", text)
        leftovers = [f for f in T.written_files(self.root) if ".nsit-tmp" in f]
        self.assertEqual(leftovers, [])

    def test_lock_times_out_while_another_process_holds_it(self):
        st = S.Store(self.root)
        st.add({"kind": "fact", "slot": "a.b", "text": "x", "why": "y"})
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                textwrap.dedent("""
            import fcntl, os, sys, time
            fd = os.open(sys.argv[1], os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            print("held", flush=True)
            time.sleep(3)
        """),
                st.lock_path,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            t0 = time.monotonic()
            with self.assertRaises(S.LockTimeout):
                with st.lock(timeout=0.3):
                    pass
            self.assertLess(time.monotonic() - t0, 2.0)
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        with st.lock(timeout=2):
            pass


class Threads(Check, unittest.TestCase):
    def setUp(self):
        self.root = T.tmp_project()

    def tearDown(self):
        T.remove(self.root)

    def test_parallel_threads_with_their_own_store(self):
        n, m = 6, 5
        errors = []
        start = threading.Event()

        def work(i):
            try:
                st = S.Store(self.root)
                start.wait()
                for k in range(m):
                    st.add(
                        {
                            "kind": "rule",
                            "slot": "t%d.s%d" % (i, k),
                            "text": "Thread %d rule %d" % (i, k),
                            "why": "test",
                        }
                    )
                    st.add({"kind": "rule", "slot": "shared.slot", "text": "Shared %d-%d" % (i, k), "why": "test"})
                    V.regenerate(st)
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(repr(exc))

        threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        start.set()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        self.assert_consistent(self.root, adds_expected=n * m * 2, shared_expected=n * m)

    def test_lock_is_reentrant_in_one_thread(self):
        st = S.Store(self.root)
        st.add({"kind": "fact", "slot": "a.b", "text": "x", "why": "y"})
        with st.lock(timeout=0.5):
            with st.lock(timeout=0.5):
                st.add({"kind": "fact", "slot": "a.c", "text": "z", "why": "y"})
            V.regenerate(st)
        self.assertEqual(len(st.replay().active()), 2)


if __name__ == "__main__":
    unittest.main()
