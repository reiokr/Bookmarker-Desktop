"""Filesystem locations for the native desktop app."""
from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    """Directory containing the desktop package (the workspace root)."""
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Per-user data directory (override with BOOKMARKER_HOME for tests)."""
    override = os.environ.get("BOOKMARKER_HOME")
    if override:
        base = Path(override).expanduser()
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "bookmarker-desktop"
    base.mkdir(parents=True, exist_ok=True)
    return base


def db_path() -> Path:
    return data_dir() / "bookmarker.db"


def thumbs_dir() -> Path:
    p = data_dir() / "thumbnails"
    p.mkdir(parents=True, exist_ok=True)
    return p


def backups_dir() -> Path:
    p = data_dir() / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def legacy_dump_path() -> Path:
    env = os.environ.get("BOOKMARKER_LEGACY_DUMP")
    if env:
        return Path(env).expanduser()
    personal = project_root() / "db.backup.pgsql"
    if personal.is_file():
        return personal
    demo = project_root() / "data" / "demo-backup.pgsql"
    if demo.is_file():
        return demo
    return personal


def env_file_path() -> Path:
    return project_root() / ".env"


def offline_mode() -> bool:
    return os.environ.get("BOOKMARKER_OFFLINE", "").strip() in ("1", "true", "yes")


def read_env_value(key: str) -> str:
    """Read a single value from the project's .env file (without loading secrets)."""
    if os.environ.get("BOOKMARKER_NO_ENV_KEY", "") == "1":
        return ""
    path = env_file_path()
    if not path.is_file():
        return ""
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                v = v.strip().strip('"').strip("'")
                return v
    except OSError:
        return ""
    return ""
