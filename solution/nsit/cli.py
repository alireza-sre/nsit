"""Command-line dispatch. Only `hook` and `version` exist so far."""
import sys

from . import __version__


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "hook":
        from .hook import run
        return run()
    if cmd in ("version", "--version"):
        print("nsit " + __version__)
        return 0
    sys.stderr.write("usage: nsit hook | version\n")
    return 2
