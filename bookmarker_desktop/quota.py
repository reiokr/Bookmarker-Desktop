"""YouTube API mode gating and local daily quota accounting."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from . import paths
from .db import Database

COST_VIDEOS_LIST = 1
COST_COMMENT_THREADS = 1
COST_COMMENTS_LIST = 1
COST_PLAYLIST_ITEMS = 1
COST_PLAYLISTS_LIST = 1
COST_CHANNELS_LIST = 1
COST_SEARCH_LIST = 100


class QuotaError(Exception):
    """Raised when a quota-gated request must not be made."""

    def __init__(self, code: str, message: str = "", data: dict[str, Any] | None = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.data = data or {}


class ApiDisabledError(Exception):
    """Raised when the current mode/settings do not allow an API request."""


class ApiRequestError(Exception):
    def __init__(self, message: str, status: int | None = None, reason: str = ""):
        super().__init__(message)
        self.status = status
        self.reason = reason


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def get_api_key(db: Database) -> str:
    key = str(db.get_setting("youtube_api_key", "") or "").strip()
    if not key:
        key = paths.read_env_value("YOUTUBE_API_KEY").strip()
        if key in ("your-youtube-api-key-here", "changeme"):
            key = ""
    return key


def mode(db: Database) -> str:
    return str(db.get_setting("yt_mode", "save") or "save")


def api_allowed(db: Database) -> bool:
    """Google Data API calls are only allowed in full mode."""
    return mode(db) == "full"


def is_exhausted_today(db: Database) -> bool:
    return str(db.get_setting("quota_exhausted_day", "") or "") == today_str()


def mark_exhausted_today(db: Database) -> None:
    db.set_setting("quota_exhausted_day", today_str())


def status(db: Database) -> dict[str, Any]:
    usage = db.today_quota()
    try:
        limit = int(db.get_setting("daily_limit", 8000))
    except (TypeError, ValueError):
        limit = 8000
    if limit < 0:
        limit = 8000
    return {
        "day": usage["day"],
        "units": int(usage["units"]),
        "limit": limit,
        "breakdown": usage["breakdown"],
        "exhausted": is_exhausted_today(db),
        "mode": mode(db),
        "has_key": bool(get_api_key(db)),
    }


def ensure_allowed(db: Database, cost: int, action_label: str = "") -> None:
    """Check mode, key, exhaustion flag and daily safety limit before spending."""
    if not api_allowed(db):
        raise QuotaError("mode", "api_disabled_mode")
    if not get_api_key(db):
        raise QuotaError("key", "missing_api_key")
    if is_exhausted_today(db):
        raise QuotaError("exhausted", "quota_exceeded_text")
    st = status(db)
    if st["units"] + int(cost) > st["limit"]:
        raise QuotaError(
            "limit",
            "quota_blocked_text",
            {"cost": cost, "limit": st["limit"], "used": st["units"], "action": action_label},
        )


def record(db: Database, units: int, label: str) -> None:
    if units > 0:
        db.add_quota(int(units), label or "api")


def comments_allowed(db: Database) -> tuple[bool, str]:
    """Return (allowed, reason_key). Cached comments can still be displayed."""
    if mode(db) != "full":
        return False, "comments_requires_key"
    if not get_api_key(db):
        return False, "comments_requires_key"
    if is_exhausted_today(db):
        return False, "quota_exceeded_today"
    return True, ""


def related_allowed(db: Database) -> tuple[bool, str]:
    if not bool(db.get_setting("related_videos", False)):
        return False, "related_off_hint"
    if mode(db) != "full" or not get_api_key(db):
        return False, "related_requires_key"
    if is_exhausted_today(db):
        return False, "quota_exceeded_today"
    return True, ""


def channel_playlists_allowed(db: Database) -> tuple[bool, str]:
    if not bool(db.get_setting("channel_playlists", False)):
        return False, "channel_playlists_disabled"
    if mode(db) != "full" or not get_api_key(db):
        return False, "related_requires_key"
    if is_exhausted_today(db):
        return False, "quota_exceeded_today"
    return True, ""
