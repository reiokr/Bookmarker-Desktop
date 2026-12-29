"""Create a desktop launcher (.desktop), menu entry and icon for the native app."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from . import APP_NAME, paths, theme


def install_launcher() -> tuple[bool, str]:
    """Install launcher wrapper, .desktop entry and SVG icon in the user's home."""
    try:
        root = paths.project_root()
        launcher = root / "bookmarker-desktop"
        if not launcher.exists():
            return False, f"launcher missing: {launcher}"
        # make sure launcher is executable
        try:
            mode = launcher.stat().st_mode
            launcher.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass

        home = Path.home()
        apps_dir = home / ".local" / "share" / "applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        icon_dir = home / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
        icon_dir.mkdir(parents=True, exist_ok=True)
        icon_path = icon_dir / "bookmarker-desktop.svg"
        icon_path.write_text(theme.APP_ICON_SVG, encoding="utf-8")

        bin_dir = home / ".local" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        wrapper = bin_dir / "bookmarker-desktop"
        wrapper.write_text(
            "#!/bin/sh\n"
            f'exec "{launcher}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)

        desktop_path = apps_dir / "bookmarker-desktop.desktop"
        desktop_path.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Version=1.0\n"
            f"Name={APP_NAME}\n"
            "Comment=Local bookmarks, playlists and videos (native Linux app)\n"
            "Comment[et]=Kohalikud järjehoidjad, esitusloendid ja videod (natiivne Linuxi rakendus)\n"
            f'Exec="{launcher}" %U\n'
            f"Icon={icon_path}\n"
            "Terminal=false\n"
            "Categories=Utility;\n"
            "Keywords=bookmarks;youtube;playlists;videos;järjehoidjad;\n"
            "StartupNotify=true\n"
            "StartupWMClass=bookmarker-desktop\n",
            encoding="utf-8",
        )
        try:
            desktop_path.chmod(0o755)
        except OSError:
            pass
        # Convenience shortcut in the user's desktop folder (localised name aware)
        desktop_dir = None
        if shutil.which("xdg-user-dir"):
            try:
                out = subprocess.run(
                    ["xdg-user-dir", "DESKTOP"],
                    capture_output=True, text=True, timeout=5, check=False,
                ).stdout.strip()
                if out and Path(out).is_dir():
                    desktop_dir = Path(out)
            except Exception:  # noqa: BLE001
                desktop_dir = None
        if desktop_dir is None and (home / "Desktop").is_dir():
            desktop_dir = home / "Desktop"
        if desktop_dir is not None:
            try:
                shortcut = desktop_dir / "Bookmarker.desktop"
                shutil.copyfile(desktop_path, shortcut)
                shortcut.chmod(0o755)
            except OSError:
                pass
        # Refresh desktop database best-effort
        if shutil.which("update-desktop-database"):
            try:
                subprocess.run(
                    ["update-desktop-database", str(apps_dir)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                    check=False,
                )
            except Exception:  # noqa: BLE001
                pass
        return True, str(desktop_path)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def desktop_entry_path() -> Path:
    return Path.home() / ".local" / "share" / "applications" / "bookmarker-desktop.desktop"


def ensure_launcher() -> bool:
    """Install the application-menu entry when it is missing (best effort)."""
    if desktop_entry_path().is_file():
        return False
    ok, _ = install_launcher()
    return ok
