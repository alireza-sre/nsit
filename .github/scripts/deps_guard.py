#!/usr/bin/env python3
"""Dependency guard: the plugin stays standard-library only, and the dev tools stay the two we chose.

Fails (exit 1, one line per problem) when:
- pyproject.toml's [project].dependencies is not empty;
- a dev dependency other than pytest and ruff appears;
- anything under solution/ imports a module outside the standard library and the nsit package;
- harness/ or tests/ import anything beyond the standard library, pytest, and the repo's own modules;
- another dependency manifest is committed (requirements*.txt, setup.py, package.json, …).

uv.lock is checked separately in CI with `uv lock --check`.

Usage: python3 .github/scripts/deps_guard.py [repo root]
"""

import ast
import os
import re
import subprocess
import sys

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

DEV_ALLOWED = {"pytest", "ruff"}
TEST_ALLOWED = {"pytest"}
MANIFESTS = re.compile(
    r"(^|/)(requirements[^/]*\.txt|setup\.py|setup\.cfg|Pipfile(\.lock)?|poetry\.lock|package(-lock)?\.json|"
    r"yarn\.lock|pnpm-lock\.yaml|environment\.ya?ml)$"
)


def tracked(root):
    out = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True)
    return [p for p in out.stdout.splitlines() if p and not p.startswith("harness/runs/")]


def top_imports(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module.split(".")[0]


def local_modules(root, files):
    """Module names the repo provides itself: every .py file's stem and every package folder."""
    names = {"nsit"}
    for p in files:
        if p.endswith(".py"):
            names.add(os.path.basename(p)[:-3])
    return names


def check(root):
    problems = []
    files = tracked(root)

    if tomllib is not None and os.path.isfile(os.path.join(root, "pyproject.toml")):
        with open(os.path.join(root, "pyproject.toml"), "rb") as fh:
            py = tomllib.load(fh)
        if py.get("project", {}).get("dependencies"):
            problems.append("pyproject.toml: [project].dependencies must stay empty (the plugin is stdlib only)")
        for group, deps in (py.get("dependency-groups") or {}).items():
            for d in deps:
                name = re.split(r"[\s<>=!~\[;]", str(d), maxsplit=1)[0].lower()
                if name not in DEV_ALLOWED:
                    problems.append(
                        "pyproject.toml: dev dependency %r in group %r is not one of %s"
                        % (name, group, sorted(DEV_ALLOWED))
                    )

    for p in files:
        if MANIFESTS.search(p):
            problems.append("%s: another dependency manifest (only pyproject.toml and uv.lock are allowed)" % p)

    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    local = local_modules(root, files)
    for p in files:
        is_py = p.endswith(".py") or p == "solution/bin/nsit"
        if not is_py or not p.startswith(("solution/", "harness/", "tests/", ".github/")):
            continue
        allowed = stdlib | {"nsit"} if p.startswith("solution/") else stdlib | local | TEST_ALLOWED
        if p.startswith(".github/"):
            allowed = stdlib
        for line, mod in top_imports(os.path.join(root, p)):
            if mod not in allowed:
                problems.append(
                    "%s:%d: imports %r, which is not %s"
                    % (p, line, mod, "the standard library" if p.startswith("solution/") else "allowed here")
                )
    return problems


def main(argv):
    root = os.path.abspath(argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(__file__), "..", ".."))
    problems = check(root)
    for line in problems:
        print("deps guard: " + line)
    if not problems:
        print("deps guard: ok (plugin stdlib only; dev tools %s)" % ", ".join(sorted(DEV_ALLOWED)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
