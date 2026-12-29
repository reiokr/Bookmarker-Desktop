"""Application entry point for Bookmarker Desktop."""
from __future__ import annotations

import os
import sys
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import APP_ID, APP_NAME, __version__
from . import paths, theme
from .db import Database
from .desktop_integration import ensure_launcher
from .importer import import_legacy_dump
from .main_window import MainWindow


def ensure_initial_data(db: Database) -> bool:
    """On first run, import the legacy Django bookmark dump when available."""
    if db.get_setting("legacy_imported", False) or db.count_bookmarks() > 0:
        return False
    dump = paths.legacy_dump_path()
    if dump.is_file():
        res = import_legacy_dump(db, dump)
        return bool(res.get("ok") and res.get("added"))
    db.set_setting("legacy_imported", True)
    return False


def create_app(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Bookmarker")
    app.setDesktopFileName(APP_ID)
    app.setStyle("Fusion")
    return app  # type: ignore[return-value]


def main(argv: list[str] | None = None) -> int:
    app = create_app(argv)
    if not os.environ.get("BOOKMARKER_HOME"):
        try:
            ensure_launcher()
        except Exception:  # noqa: BLE001
            pass
    db = Database()
    ensure_initial_data(db)
    settings = db.get_settings()
    theme.apply_theme(app, str(settings.get("theme") or "system"))
    app.setWindowIcon(theme.make_app_icon())
    window = MainWindow(db)
    window.show()
    # Support `bookmarker-desktop <url>` for quick adding from other apps
    args = [a for a in (argv if argv is not None else sys.argv[1:]) if not a.startswith("-")]
    if args and window:
        window.open_add_dialog("\n".join(args))
    return app.exec()


if __name__ == "__main":  # pragma: no cover
    sys.exit(main())
