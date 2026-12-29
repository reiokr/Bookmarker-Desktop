"""Local SQLite storage for the native desktop app."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from . import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'link',
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    channel_title TEXT NOT NULL DEFAULT '',
    video_id TEXT NOT NULL DEFAULT '',
    list_id TEXT NOT NULL DEFAULT '',
    list_index INTEGER NOT NULL DEFAULT 0,
    list_items_count INTEGER NOT NULL DEFAULT 0,
    duration INTEGER NOT NULL DEFAULT 0,
    length_raw TEXT NOT NULL DEFAULT '',
    thumbnails TEXT NOT NULL DEFAULT '{}',
    thumb_url TEXT NOT NULL DEFAULT '',
    thumbnail_path TEXT NOT NULL DEFAULT '',
    keywords TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    favorite INTEGER NOT NULL DEFAULT 0,
    watched INTEGER NOT NULL DEFAULT 0,
    start_at REAL NOT NULL DEFAULT 0,
    last_viewed_at TEXT NOT NULL DEFAULT '',
    view_count INTEGER NOT NULL DEFAULT 0,
    like_count INTEGER NOT NULL DEFAULT 0,
    comment_count INTEGER NOT NULL DEFAULT 0,
    publish_date TEXT NOT NULL DEFAULT '',
    privacy_status TEXT NOT NULL DEFAULT '',
    original_category TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    link_status TEXT NOT NULL DEFAULT '',
    link_checked_at TEXT NOT NULL DEFAULT '',
    unavailable_reason TEXT NOT NULL DEFAULT '',
    availability_checked_at TEXT NOT NULL DEFAULT '',
    old_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bookmarks_url ON bookmarks(url);
CREATE INDEX IF NOT EXISTS idx_bookmarks_video_id ON bookmarks(video_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_list_id ON bookmarks(list_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_category ON bookmarks(category);

CREATE TABLE IF NOT EXISTS timestamps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
    seconds REAL NOT NULL DEFAULT 0,
    label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    video_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    duration INTEGER NOT NULL DEFAULT 0,
    thumb_url TEXT NOT NULL DEFAULT '',
    channel_title TEXT NOT NULL DEFAULT '',
    UNIQUE(bookmark_id, video_id)
);

CREATE TABLE IF NOT EXISTS comments (
    video_id TEXT NOT NULL,
    comment_id TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    like_count INTEGER NOT NULL DEFAULT 0,
    published_at TEXT NOT NULL DEFAULT '',
    parent_id TEXT NOT NULL DEFAULT '',
    is_reply INTEGER NOT NULL DEFAULT 0,
    reply_count INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (video_id, comment_id)
);

CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    expires_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_usage (
    day TEXT PRIMARY KEY,
    units INTEGER NOT NULL DEFAULT 0,
    breakdown TEXT NOT NULL DEFAULT '{}'
);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "system",
    "language": "et",
    "yt_mode": "save",                 # save | keyless | full
    "comments_mode": "off",            # off | click | auto
    "comments_pages_on_demand": True,
    "auto_playlist_search": False,
    "playlist_load": True,
    "playlist_max_pages": 1,
    "channel_playlists": False,
    "related_videos": False,
    "auto_stats_refresh": False,
    "cache_ttl": "7d",                 # 24h | 7d | manual
    "daily_limit": 8000,
    "youtube_api_key": "",
    "autoplay_on_open": True,
    "remember_volume": True,
    "volume": 0.8,
    "speed": 1.0,
    "clipboard_suggest": True,
    "view_mode": "cards",
    "sort": "recent",
    "custom_categories": [],
    "legacy_imported": False,
    "quota_exhausted_day": "",
}

JSON_FIELDS = ("thumbnails", "keywords", "tags")
BOOKMARK_COLUMNS = [
    "kind", "url", "title", "category", "description", "channel_id", "channel_title",
    "video_id", "list_id", "list_index", "list_items_count", "duration", "length_raw",
    "thumbnails", "thumb_url", "thumbnail_path", "keywords", "tags", "notes",
    "favorite", "watched", "start_at", "last_viewed_at", "view_count", "like_count",
    "comment_count", "publish_date", "privacy_status", "original_category", "source",
    "link_status", "link_checked_at", "unavailable_reason", "availability_checked_at",
    "old_id", "created_at", "updated_at",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso_dt(value: str) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def iso_from_any(value: str) -> str:
    dt = parse_iso_dt(value)
    if dt is None:
        return value or ""
    return dt.isoformat(timespec="seconds")


def ttl_seconds(ttl_key: str) -> int | None:
    if ttl_key == "24h":
        return 24 * 3600
    if ttl_key == "7d":
        return 7 * 24 * 3600
    return None  # manual


class Database:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def init(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(bookmarks)")}
            for col, ddl in (
                ("unavailable_reason", "TEXT NOT NULL DEFAULT ''"),
                ("availability_checked_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col not in cols:
                    conn.execute(f"ALTER TABLE bookmarks ADD COLUMN {col} {ddl}")
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            conn.commit()

    # ---------- helpers ----------
    def _hydrate(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        for f in JSON_FIELDS:
            raw = d.get(f)
            try:
                d[f] = json.loads(raw) if isinstance(raw, str) and raw else ({} if f == "thumbnails" else [])
            except (ValueError, TypeError):
                d[f] = {} if f == "thumbnails" else []
        if d.get("thumbnails") is None:
            d["thumbnails"] = {}
        if d.get("keywords") is None:
            d["keywords"] = []
        if d.get("tags") is None:
            d["tags"] = []
        return d

    def _prepare_value(self, field: str, value: Any) -> Any:
        if field in JSON_FIELDS:
            return json.dumps(value if value is not None else ([] if field != "thumbnails" else {}), ensure_ascii=False)
        if field in ("favorite", "watched"):
            return 1 if value else 0
        if value is None:
            return ""
        return value

    # ---------- settings ----------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            conn.commit()

    def set_settings(self, values: dict[str, Any]) -> None:
        with closing(self._connect()) as conn:
            conn.executemany(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()],
            )
            conn.commit()

    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with closing(self._connect()) as conn:
            for row in conn.execute("SELECT key, value FROM settings"):
                try:
                    result[row["key"]] = json.loads(row["value"])
                except (ValueError, TypeError):
                    result[row["key"]] = row["value"]
        return result

    # ---------- bookmarks ----------
    def add_bookmark(self, data: dict[str, Any]) -> tuple[int, bool]:
        url = (data.get("url") or "").strip()
        if not url:
            raise ValueError("url is required")
        existing = self.get_bookmark_by_url(url)
        if existing:
            return int(existing["id"]), False
        now = now_iso()
        values: dict[str, Any] = {col: (None if col in ("old_id",) else "") for col in BOOKMARK_COLUMNS}
        values["kind"] = data.get("kind") or "link"
        values["url"] = url
        values["title"] = data.get("title") or ""
        values["category"] = data.get("category") or ""
        values["description"] = data.get("description") or ""
        values["created_at"] = iso_from_any(data.get("created_at") or now)
        values["updated_at"] = now
        values["source"] = data.get("source") or "manual"
        for f in JSON_FIELDS:
            if f in data and data[f] is not None:
                values[f] = data[f]
        for key in (
            "channel_id", "channel_title", "video_id", "list_id", "list_index",
            "list_items_count", "duration", "length_raw", "thumb_url", "thumbnail_path",
            "notes", "favorite", "watched", "start_at", "last_viewed_at", "view_count",
            "like_count", "comment_count", "publish_date", "privacy_status",
            "original_category", "link_status", "link_checked_at",
            "unavailable_reason", "availability_checked_at", "old_id",
        ):
            if key in data and data[key] is not None:
                values[key] = data[key]
        if not values.get("title"):
            values["title"] = url
        cols = list(values.keys())
        params = [self._prepare_value(c, values[c]) for c in cols]
        placeholders = ", ".join("?" for _ in cols)
        with closing(self._connect()) as conn:
            cur = conn.execute(
                f"INSERT INTO bookmarks ({', '.join(cols)}) VALUES ({placeholders})", params
            )
            conn.commit()
            return int(cur.lastrowid), True

    def get_bookmark(self, bookmark_id: int) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM bookmarks WHERE id=?", (int(bookmark_id),)).fetchone()
        return self._hydrate(row)

    def get_bookmark_by_url(self, url: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM bookmarks WHERE url=?", (url.strip(),)).fetchone()
        return self._hydrate(row)

    def find_by_video_id(self, video_id: str) -> dict[str, Any] | None:
        if not video_id:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM bookmarks WHERE video_id=? ORDER BY created_at LIMIT 1", (video_id,)
            ).fetchone()
        return self._hydrate(row)

    def list_bookmarks(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM bookmarks ORDER BY created_at DESC, id DESC").fetchall()
        return [self._hydrate(r) for r in rows if r is not None]

    def all_bookmarks(self) -> list[dict[str, Any]]:
        return self.list_bookmarks()

    def update_bookmark(self, bookmark_id: int, **fields: Any) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in BOOKMARK_COLUMNS and k not in ("id", "created_at")}
        if not clean:
            return self.get_bookmark(bookmark_id)
        clean["updated_at"] = now_iso()
        sets = ", ".join(f"{k}=?" for k in clean)
        params = [self._prepare_value(k, v) for k, v in clean.items()]
        params.append(int(bookmark_id))
        with closing(self._connect()) as conn:
            conn.execute(f"UPDATE bookmarks SET {sets} WHERE id=?", params)
            conn.commit()
        return self.get_bookmark(bookmark_id)

    def delete_bookmark(self, bookmark_id: int) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM bookmarks WHERE id=?", (int(bookmark_id),))
            conn.commit()

    def count_bookmarks(self) -> int:
        with closing(self._connect()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0])

    # ---------- categories / tags ----------
    def get_categories(self) -> list[str]:
        custom = self.get_setting("custom_categories", []) or []
        cats = {str(c).strip() for c in custom if str(c).strip()}
        with closing(self._connect()) as conn:
            for row in conn.execute("SELECT DISTINCT category FROM bookmarks WHERE category != ''"):
                cats.add(str(row["category"]).strip())
        return sorted(cats, key=lambda s: s.lower())

    def add_category(self, name: str) -> bool:
        name = name.strip()
        if not name:
            return False
        custom = self.get_setting("custom_categories", []) or []
        if name not in custom:
            custom.append(name)
            self.set_setting("custom_categories", custom)
        return True

    def rename_category(self, old: str, new: str) -> int:
        new = new.strip()
        if not new or new == old:
            return 0
        with closing(self._connect()) as conn:
            cur = conn.execute("UPDATE bookmarks SET category=? WHERE category=?", (new, old))
            moved = int(cur.rowcount)
            conn.commit()
        custom = [c for c in (self.get_setting("custom_categories", []) or []) if c != old]
        if new not in custom:
            custom.append(new)
        self.set_setting("custom_categories", custom)
        return moved

    def remove_category(self, name: str) -> bool:
        """Delete an empty category; non-empty categories must be moved/emptied first."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM bookmarks WHERE category=?", (name,)
            ).fetchone()
            if row is not None and int(row["c"]) > 0:
                return False
        custom = [c for c in (self.get_setting("custom_categories", []) or []) if c != name]
        self.set_setting("custom_categories", custom)
        return True

    def get_tags(self) -> list[str]:
        tags: set[str] = set()
        with closing(self._connect()) as conn:
            for row in conn.execute("SELECT tags FROM bookmarks"):
                try:
                    for t in json.loads(row["tags"] or "[]"):
                        t = str(t).strip()
                        if t:
                            tags.add(t)
                except (ValueError, TypeError):
                    pass
        return sorted(tags, key=lambda s: s.lower())

    # ---------- timestamps ----------
    def timestamps(self, bookmark_id: int) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM timestamps WHERE bookmark_id=? ORDER BY seconds, id", (int(bookmark_id),)
            ).fetchall()
        return [dict(r) for r in rows]

    def add_timestamp(self, bookmark_id: int, seconds: float, label: str) -> int:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO timestamps(bookmark_id, seconds, label, created_at) VALUES (?, ?, ?, ?)",
                (int(bookmark_id), float(seconds), label.strip(), now_iso()),
            )
            conn.commit()
            return int(cur.lastrowid)

    def delete_timestamp(self, timestamp_id: int) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM timestamps WHERE id=?", (int(timestamp_id),))
            conn.commit()

    # ---------- playlist items ----------
    def playlist_items(self, bookmark_id: int) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM playlist_items WHERE bookmark_id=? ORDER BY position, id", (int(bookmark_id),)
            ).fetchall()
        return [dict(r) for r in rows]

    def replace_playlist_items(self, bookmark_id: int, items: Iterable[dict[str, Any]], list_id: str = "") -> None:
        items = list(items)
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM playlist_items WHERE bookmark_id=?", (int(bookmark_id),))
            for i, item in enumerate(items):
                conn.execute(
                    "INSERT OR IGNORE INTO playlist_items"
                    "(bookmark_id, position, video_id, title, duration, thumb_url, channel_title) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        int(bookmark_id),
                        int(item.get("position", i)),
                        str(item.get("video_id", "")),
                        str(item.get("title", "")),
                        int(item.get("duration", 0) or 0),
                        str(item.get("thumb_url", "")),
                        str(item.get("channel_title", "")),
                    ),
                )
            if items:
                conn.execute(
                    "UPDATE bookmarks SET list_items_count=?, updated_at=? WHERE id=?",
                    (len(items), now_iso(), int(bookmark_id)),
                )
            conn.commit()

    def playlist_siblings(self, list_id: str, exclude_id: int | None = None) -> list[dict[str, Any]]:
        if not list_id:
            return []
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM bookmarks WHERE list_id=? ORDER BY list_index, id", (list_id,)
            ).fetchall()
        result = [self._hydrate(r) for r in rows if r is not None]
        if exclude_id is not None:
            result = [b for b in result if b and int(b["id"]) != int(exclude_id)]
        return result

    # ---------- comments ----------
    def save_comments(self, video_id: str, comments: Iterable[dict[str, Any]]) -> None:
        now = now_iso()
        with closing(self._connect()) as conn:
            for c in comments:
                conn.execute(
                    "INSERT INTO comments(video_id, comment_id, author, text, like_count, published_at, "
                    "parent_id, is_reply, reply_count, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(video_id, comment_id) DO UPDATE SET "
                    "author=excluded.author, text=excluded.text, like_count=excluded.like_count, "
                    "published_at=excluded.published_at, parent_id=excluded.parent_id, "
                    "is_reply=excluded.is_reply, reply_count=excluded.reply_count, fetched_at=excluded.fetched_at",
                    (
                        video_id,
                        str(c.get("comment_id", "")),
                        str(c.get("author", "")),
                        str(c.get("text", "")),
                        int(c.get("like_count", 0) or 0),
                        str(c.get("published_at", "")),
                        str(c.get("parent_id", "")),
                        1 if c.get("is_reply") else 0,
                        int(c.get("reply_count", 0) or 0),
                        now,
                    ),
                )
            conn.commit()

    def get_comments(self, video_id: str, parent_id: str = "", replies: bool = False) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if replies:
                rows = conn.execute(
                    "SELECT * FROM comments WHERE video_id=? AND is_reply=1 AND parent_id=? "
                    "ORDER BY published_at, comment_id",
                    (video_id, parent_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM comments WHERE video_id=? AND is_reply=0 ORDER BY like_count DESC, comment_id",
                    (video_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ---------- cache ----------
    def cache_set(self, key: str, value: Any, ttl_sec: int | None = None) -> None:
        now = datetime.now(timezone.utc)
        expires = ""
        if ttl_sec is not None:
            expires = (now + timedelta(seconds=ttl_sec)).isoformat(timespec="seconds")
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO cache(key, value, fetched_at, expires_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, fetched_at=excluded.fetched_at, "
                "expires_at=excluded.expires_at",
                (key, json.dumps(value, ensure_ascii=False), now.isoformat(timespec="seconds"), expires),
            )
            conn.commit()

    def cache_get(self, key: str) -> Any:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM cache WHERE key=?", (key,)).fetchone()
            if row is None:
                return None
            exp = row["expires_at"]
            if exp:
                try:
                    if datetime.fromisoformat(exp) <= datetime.now(timezone.utc):
                        # Expired entries are ignored here and cleaned up later
                        # so worker-thread cache reads stay read-only.
                        return None
                except ValueError:
                    pass
            try:
                return json.loads(row["value"])
            except (ValueError, TypeError):
                return None

    def cache_delete_prefix(self, prefix: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM cache WHERE key LIKE ?", (prefix + "%",))
            conn.commit()

    def clear_cache(self, remove_thumbs: bool = False) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM cache")
            conn.execute("DELETE FROM comments")
            conn.commit()
        if remove_thumbs:
            for p in paths.thumbs_dir().glob("*"):
                try:
                    if p.is_file():
                        p.unlink()
                except OSError:
                    pass
            with closing(self._connect()) as conn:
                conn.execute("UPDATE bookmarks SET thumbnail_path=''")
                conn.commit()

    # ---------- quota ----------
    def add_quota(self, units: int, label: str, day: str | None = None) -> None:
        day = day or datetime.now().strftime("%Y-%m-%d")
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT units, breakdown FROM quota_usage WHERE day=?", (day,)).fetchone()
            if row:
                total = int(row["units"]) + int(units)
                try:
                    bd = json.loads(row["breakdown"])
                except (ValueError, TypeError):
                    bd = {}
            else:
                total = int(units)
                bd = {}
            bd[label] = int(bd.get(label, 0)) + int(units)
            conn.execute(
                "INSERT INTO quota_usage(day, units, breakdown) VALUES (?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET units=excluded.units, breakdown=excluded.breakdown",
                (day, total, json.dumps(bd, ensure_ascii=False)),
            )
            conn.commit()

    def today_quota(self) -> dict[str, Any]:
        day = datetime.now().strftime("%Y-%m-%d")
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM quota_usage WHERE day=?", (day,)).fetchone()
        if not row:
            return {"day": day, "units": 0, "breakdown": {}}
        try:
            bd = json.loads(row["breakdown"])
        except (ValueError, TypeError):
            bd = {}
        return {"day": day, "units": int(row["units"]), "breakdown": bd}

    def reset_quota_today(self) -> None:
        day = datetime.now().strftime("%Y-%m-%d")
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM quota_usage WHERE day=?", (day,))
            conn.commit()

    # ---------- backup ----------
    def _bookmark_conn(self, conn: sqlite3.Connection, bookmark_id: int) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM bookmarks WHERE id=?", (int(bookmark_id),)).fetchone()
        return self._hydrate(row)

    def _insert_bookmark_conn(self, conn: sqlite3.Connection, data: dict[str, Any]) -> tuple[int, bool]:
        url = (data.get("url") or "").strip()
        if not url:
            raise ValueError("url is required")
        row = conn.execute("SELECT id FROM bookmarks WHERE url=?", (url,)).fetchone()
        if row is not None:
            return int(row["id"]), False
        now = now_iso()
        values: dict[str, Any] = {col: (None if col in ("old_id",) else "") for col in BOOKMARK_COLUMNS}
        values["kind"] = data.get("kind") or "link"
        values["url"] = url
        values["title"] = data.get("title") or ""
        values["category"] = data.get("category") or ""
        values["description"] = data.get("description") or ""
        values["created_at"] = iso_from_any(data.get("created_at") or now)
        values["updated_at"] = now
        values["source"] = data.get("source") or "manual"
        for f in JSON_FIELDS:
            if f in data and data[f] is not None:
                values[f] = data[f]
        for key in (
            "channel_id", "channel_title", "video_id", "list_id", "list_index",
            "list_items_count", "duration", "length_raw", "thumb_url", "thumbnail_path",
            "notes", "favorite", "watched", "start_at", "last_viewed_at", "view_count",
            "like_count", "comment_count", "publish_date", "privacy_status",
            "original_category", "link_status", "link_checked_at",
            "unavailable_reason", "availability_checked_at", "old_id",
        ):
            if key in data and data[key] is not None:
                values[key] = data[key]
        if not values.get("title"):
            values["title"] = url
        cols = list(values.keys())
        params = [self._prepare_value(c, values[c]) for c in cols]
        placeholders = ", ".join("?" for _ in cols)
        cur = conn.execute(
            f"INSERT INTO bookmarks ({', '.join(cols)}) VALUES ({placeholders})", params
        )
        return int(cur.lastrowid), True

    def _update_bookmark_conn(self, conn: sqlite3.Connection, bookmark_id: int,
                              **fields: Any) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in BOOKMARK_COLUMNS and k not in ("id", "created_at")}
        if clean:
            clean["updated_at"] = now_iso()
            sets = ", ".join(f"{k}=?" for k in clean)
            params = [self._prepare_value(k, v) for k, v in clean.items()]
            params.append(int(bookmark_id))
            conn.execute(f"UPDATE bookmarks SET {sets} WHERE id=?", params)
        return self._bookmark_conn(conn, bookmark_id)

    def _timestamps_conn(self, conn: sqlite3.Connection, bookmark_id: int) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM timestamps WHERE bookmark_id=? ORDER BY seconds, id", (int(bookmark_id),)
        ).fetchall()
        return [dict(r) for r in rows]

    def _add_timestamp_conn(self, conn: sqlite3.Connection, bookmark_id: int,
                            seconds: float, label: str) -> int:
        cur = conn.execute(
            "INSERT INTO timestamps(bookmark_id, seconds, label, created_at) VALUES (?, ?, ?, ?)",
            (int(bookmark_id), float(seconds), label.strip(), now_iso()),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _set_settings_conn(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
        conn.executemany(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()],
        )

    def export_backup(self) -> dict[str, Any]:
        settings = self.get_settings()
        export_settings = {
            k: settings.get(k) for k in (
                "theme", "language", "yt_mode", "comments_mode", "comments_pages_on_demand",
                "auto_playlist_search", "playlist_load", "playlist_max_pages", "channel_playlists",
                "related_videos", "auto_stats_refresh", "cache_ttl", "daily_limit",
                "autoplay_on_open", "remember_volume", "clipboard_suggest", "view_mode", "sort",
                "custom_categories",
            )
        }
        items = []
        for b in self.list_bookmarks():
            item = {k: b.get(k) for k in BOOKMARK_COLUMNS if k not in ("id",)}
            item["timestamps"] = [
                {"seconds": t["seconds"], "label": t["label"]} for t in self.timestamps(int(b["id"]))
            ]
            items.append(item)
        return {
            "app": "bookmarker-desktop",
            "version": 1,
            "exported_at": now_iso(),
            "settings": export_settings,
            "bookmarks": items,
        }

    def import_backup(self, payload: dict[str, Any]) -> dict[str, int]:
        if not isinstance(payload, dict):
            raise ValueError("backup must be a JSON object")
        bookmarks = payload.get("bookmarks") or []
        if not isinstance(bookmarks, list):
            raise ValueError("backup bookmarks must be a list")
        added = 0
        skipped = 0
        settings = payload.get("settings") or {}
        allowed = {
            "theme", "language", "yt_mode", "comments_mode", "comments_pages_on_demand",
            "auto_playlist_search", "playlist_load", "playlist_max_pages", "channel_playlists",
            "related_videos", "auto_stats_refresh", "cache_ttl", "daily_limit",
            "autoplay_on_open", "remember_volume", "clipboard_suggest", "view_mode", "sort",
            "custom_categories",
        }
        to_set = {k: v for k, v in settings.items() if k in allowed} if isinstance(settings, dict) else {}
        # Import everything in one SQLite transaction so a malformed payload
        # cannot leave a half-imported library behind.
        with closing(self._connect()) as conn:
            try:
                for item in bookmarks:
                    if not isinstance(item, dict) or not item.get("url"):
                        continue
                    data = {k: v for k, v in item.items() if k in BOOKMARK_COLUMNS and k != "id"}
                    raw_timestamps = item.get("timestamps") or []
                    timestamps = raw_timestamps if isinstance(raw_timestamps, list) else []
                    bid, created = self._insert_bookmark_conn(conn, data)
                    if created:
                        added += 1
                    else:
                        skipped += 1
                        existing = self._bookmark_conn(conn, bid)
                        if existing:
                            incoming_tags = data.get("tags") if isinstance(data.get("tags"), list) else []
                            tags = list(dict.fromkeys(
                                list(existing.get("tags") or []) + list(incoming_tags)
                            ))
                            notes = existing.get("notes") or data.get("notes") or ""
                            self._update_bookmark_conn(conn, bid, tags=tags, notes=notes)
                    existing_ts = {
                        (round(float(t["seconds"]), 2), t["label"])
                        for t in self._timestamps_conn(conn, bid)
                    }
                    for ts in timestamps:
                        if not isinstance(ts, dict):
                            continue
                        try:
                            secs = float(ts.get("seconds", 0))
                        except (TypeError, ValueError):
                            continue
                        label = str(ts.get("label", ""))
                        if (round(secs, 2), label) not in existing_ts:
                            self._add_timestamp_conn(conn, bid, secs, label)
                            existing_ts.add((round(secs, 2), label))
                if to_set:
                    self._set_settings_conn(conn, to_set)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {"added": added, "skipped": skipped}

    # ---------- stats ----------
    def stats(self) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            bookmarks = int(conn.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0])
            timestamps = int(conn.execute("SELECT COUNT(*) FROM timestamps").fetchone()[0])
        thumbs = len([p for p in paths.thumbs_dir().glob("*") if p.is_file()])
        try:
            size_kb = max(1, int(self.path.stat().st_size / 1024)) if self.path.exists() else 0
            wal = self.path.with_suffix(self.path.suffix + "-wal")
            if wal.exists():
                size_kb += int(wal.stat().st_size / 1024)
        except OSError:
            size_kb = 0
        return {
            "bookmarks": bookmarks,
            "categories": len(self.get_categories()),
            "tags": len(self.get_tags()),
            "timestamps": timestamps,
            "thumbnails": thumbs,
            "db_size_kb": size_kb,
        }


class DatabaseWriteBuffer:
    """Proxy passed to worker-thread API helpers.

    Reads are delegated to the real ``Database``; writes are recorded in order
    and applied later on the UI thread via ``apply_buffered_writes``. Small
    in-memory overlays keep subsequent reads inside the same worker call
    consistent with the queued writes.
    """

    def __init__(self, db: Database):
        self._db = db
        self.ops: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self._settings: dict[str, Any] = {}
        self._cache: dict[str, Any] = {}
        self._quota: dict[str, dict[str, Any]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)

    # ---- settings ----
    def get_setting(self, key: str, default: Any = None) -> Any:
        if key in self._settings:
            return self._settings[key]
        return self._db.get_setting(key, default)

    def get_settings(self) -> dict[str, Any]:
        values = self._db.get_settings()
        values.update(self._settings)
        return values

    def set_setting(self, key: str, value: Any) -> None:
        self._settings[key] = value
        self.ops.append(("set_setting", (key, value), {}))

    def set_settings(self, values: dict[str, Any]) -> None:
        self._settings.update(values)
        self.ops.append(("set_settings", (dict(values),), {}))

    # ---- cache ----
    def cache_get(self, key: str) -> Any:
        if key in self._cache:
            return self._cache[key]
        return self._db.cache_get(key)

    def cache_set(self, key: str, value: Any, ttl_sec: int | None = None) -> None:
        if ttl_sec is None or ttl_sec > 0:
            self._cache[key] = value
        else:
            self._cache.pop(key, None)
        self.ops.append(("cache_set", (key, value), {"ttl_sec": ttl_sec}))

    def cache_delete_prefix(self, prefix: str) -> None:
        for key in list(self._cache):
            if key.startswith(prefix):
                self._cache.pop(key, None)
        self.ops.append(("cache_delete_prefix", (prefix,), {}))

    # ---- comments ----
    def save_comments(self, video_id: str, comments: Iterable[dict[str, Any]]) -> None:
        items = [dict(c) for c in comments]
        self.ops.append(("save_comments", (video_id, items), {}))

    # ---- quota ----
    def add_quota(self, units: int, label: str, day: str | None = None) -> None:
        day = day or datetime.now().strftime("%Y-%m-%d")
        units_i = int(units)
        self.ops.append(("add_quota", (units_i, label, day), {}))
        entry = self._quota.setdefault(day, {"units": 0, "breakdown": {}})
        entry["units"] += units_i
        entry["breakdown"][label] = int(entry["breakdown"].get(label, 0)) + units_i

    def today_quota(self) -> dict[str, Any]:
        base = self._db.today_quota()
        extra = self._quota.get(base["day"])
        if extra:
            breakdown = dict(base.get("breakdown") or {})
            for label, units in extra["breakdown"].items():
                breakdown[label] = int(breakdown.get(label, 0)) + int(units)
            base = {
                "day": base["day"],
                "units": int(base["units"]) + int(extra["units"]),
                "breakdown": breakdown,
            }
        return base


def apply_buffered_writes(db: Database, ops: list[tuple[str, tuple[Any, ...], dict[str, Any]]]) -> None:
    """Apply queued worker writes on the caller's (UI) thread, in order."""
    for name, args, kwargs in ops:
        try:
            getattr(db, name)(*args, **kwargs)
        except Exception:  # noqa: BLE001
            # Cache/comment/quota bookkeeping must never break the UI callback.
            continue
