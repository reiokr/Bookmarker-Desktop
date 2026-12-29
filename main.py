#!/usr/bin/env python3
"""Entry point Craft Anything's "Open app" button runs.

It hands over to the same ``bookmarker-desktop`` launcher that the Linux
application-menu entry uses, so both ways of opening the app take the exact
same path (and pick a Python interpreter that has PySide6 installed).
"""
from __future__ import annotations

import os
import sys


def main() -> int:
    root = os.path.dirname(os.path.abspath(__file__))
    launcher = os.path.join(root, "bookmarker-desktop")
    if os.path.isfile(launcher):
        try:
            if not os.access(launcher, os.X_OK):
                os.chmod(launcher, 0o755)
            os.execv(launcher, [launcher, *sys.argv[1:]])
        except OSError:
            pass
    # Fallback if the launcher file is unavailable: run the package with the
    # system Python in its own environment (the package re-execs the same way).
    sys.path.insert(0, root)
    if sys.executable != "/usr/bin/python3" and os.path.exists("/usr/bin/python3"):
        os.execv("/usr/bin/python3", ["/usr/bin/python3", "-m", "bookmarker_desktop", *sys.argv[1:]])
    from bookmarker_desktop.app import main as app_main

    return app_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
