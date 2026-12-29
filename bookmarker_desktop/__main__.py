"""Entry point for ``python -m bookmarker_desktop`` (used by the Open app button)."""
from __future__ import annotations

import os
import sys


def _reexec_with_pyside() -> None:
    """Switch to a Python interpreter that has PySide6 installed.

    The project's Django virtualenv (``.venv``) does not include PySide6, while
    the native desktop app uses the system Python. Launchers such as the
    "Open app" button may pick the project's local Python, so re-exec once
    with a system interpreter that has Qt available.
    """
    if os.environ.get("BOOKMARKER_REEXEC") == "1":
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    current = os.path.realpath(sys.executable)
    in_venv = sys.prefix != sys.base_prefix
    for candidate in ("/usr/bin/python3", "/usr/local/bin/python3"):
        if not os.path.exists(candidate):
            continue
        # A venv Python is a symlink to the system interpreter, so the same
        # real path is still a different environment when inside a venv.
        if not in_venv and os.path.realpath(candidate) == current:
            continue
        env = dict(os.environ)
        env["BOOKMARKER_REEXEC"] = "1"
        pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = root + (os.pathsep + pythonpath if pythonpath else "")
        try:
            os.execve(candidate, [candidate, "-m", "bookmarker_desktop", *sys.argv[1:]], env)
        except OSError:
            continue


try:
    import PySide6  # noqa: F401
except ImportError:
    _reexec_with_pyside()
    sys.stderr.write(
        "PySide6 is required for Bookmarker Desktop.\n"
        "Install it with: pip install -r requirements-desktop.txt\n"
    )
    raise SystemExit(1)

from .app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
