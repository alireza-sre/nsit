"""The CI dependency guard (.github/scripts/deps_guard.py) passes this repo and catches each kind of drift."""

import importlib.util
import os
import subprocess
import tempfile
import unittest

import nsit_testlib as T

GUARD = os.path.join(T.REPO, ".github", "scripts", "deps_guard.py")
spec = importlib.util.spec_from_file_location("deps_guard", GUARD)
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

PYPROJECT = '[project]\nname = "x"\ndependencies = []\n\n[dependency-groups]\ndev = ["pytest>=8", "ruff>=0.8"]\n'


class DepsGuardTests(unittest.TestCase):
    def repo(self, files):
        root = tempfile.mkdtemp(prefix="nsit-deps-")
        self.addCleanup(T.remove, root)
        files = dict(
            {
                "pyproject.toml": PYPROJECT,
                "solution/nsit/a.py": "import json\nfrom . import b\n",
                "tests/test_a.py": "import pytest\nimport nsit_testlib\n",
                "tests/nsit_testlib.py": "",
            },
            **files,
        )
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)) or root, exist_ok=True)
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        subprocess.run(["git", "init", "-q", root], check=True)
        return root

    def test_this_repo_passes(self):
        self.assertEqual(G.check(T.REPO), [])

    def test_a_clean_tree_passes(self):
        self.assertEqual(G.check(self.repo({})), [])

    def test_each_kind_of_drift_is_caught(self):
        cases = {
            "a third-party import in the plugin": {"solution/nsit/a.py": "import requests\n"},
            "a dev import in the plugin": {"solution/nsit/a.py": "import pytest\n"},
            "a project dependency": {
                "pyproject.toml": PYPROJECT.replace("dependencies = []", 'dependencies = ["requests"]')
            },
            "another dev tool": {"pyproject.toml": PYPROJECT.replace('"ruff>=0.8"', '"ruff>=0.8", "black"')},
            "another manifest": {"requirements.txt": "requests\n"},
            "a third-party import in the tests": {"tests/test_a.py": "import numpy\n"},
        }
        for what, files in cases.items():
            with self.subTest(what):
                self.assertEqual(len(G.check(self.repo(files))), 1, what)


if __name__ == "__main__":
    unittest.main()
