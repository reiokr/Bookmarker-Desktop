"""Import legacy Django/PostgreSQL backup and browser bookmarks; HTML export."""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from . import paths
from .db import Database, iso_from_any, now_iso
from .urls import detect_url, parse_iso_duration

_COPY_RE = re.compile(
    r"^COPY public\.(?P<table>\w+) \((?P<cols>[^)]*)\) FROM stdin;\n(?P<data>.*?)\n\\\.\n",
    re.M | re.S,
)

_PG_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "\\": "\\",
}


def pg_unescape(value: str) -> str:
    """Decode PostgreSQL COPY text format escapes."""
    if value == r"\N":
        return ""
    out: list[str] = []
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            nxt = value[i + 1]
            if nxt in _PG_ESCAPES:
                out.append(_PG_ESCAPES[nxt])
                i += 2
                continue
            if nxt.isdigit():
                # octal escape up to 3 digits
                j = i + 1
                oct_digits = ""
                while j < n and len(oct_digits) < 3 and value[j] in "01234567":
                    oct_digits += value[j]
                    j += 1
                if oct_digits:
                    out.append(chr(int(oct_digits, 8)))
                    i = j
                    continue
            if nxt == "x" and i + 2 < n:
                m = re.match(r"[0-9a-fA-F]{1,2}", value[i + 2:])
                if m:
                    out.append(chr(int(m.group(0), 16)))
                    i += 2 + len(m.group(0))
                    continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_pg_array(raw: str) -> list[str]:
    """Parse a simple PostgreSQL text[] literal such as {a,"Video Editing",b}."""
    raw = (raw or "").strip()
    if raw.startswith("{") and raw.endswith("}"):
        raw = raw[1:-1]
    if not raw:
        return []
    items: list[str] = []
    buf = ""
    in_quotes = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == '"':
            if in_quotes and i + 1 < len(raw) and raw[i + 1] == '"':
                buf += '"'
                i += 2
                continue
            in_quotes = not in_quotes
        elif ch == "," and not in_quotes:
            items.append(buf.strip())
            buf = ""
        elif ch == "\\" and in_quotes and i + 1 < len(raw):
            buf += raw[i + 1]
            i += 2
            continue
        else:
            buf += ch
        i += 1
    items.append(buf.strip())
    return [x for x in items if x != ""]


_COPY_START_RE = re.compile(r"^COPY public\.(?P<table>\w+) \((?P<cols>[^)]*)\) FROM stdin;$")


def parse_pg_dump(path: str | Path) -> dict[str, list[dict[str, str]]]:
    """Read COPY blocks of the legacy Django PostgreSQL dump (line-based, handles empty tables)."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
    tables: dict[str, list[dict[str, str]]] = {}
    i = 0
    n = len(lines)
    while i < n:
        m = _COPY_START_RE.match(lines[i])
        if not m:
            i += 1
            continue
        table = m.group("table")
        cols = [c.strip() for c in m.group("cols").split(",")]
        rows: list[dict[str, str]] = []
        i += 1
        while i < n and lines[i] != r"\.":
            line = lines[i]
            i += 1
            if line == "" and len(cols) > 1:
                continue
            parts = line.split("\t")
            if len(parts) < len(cols):
                parts += [""] * (len(cols) - len(parts))
            row = {cols[k]: pg_unescape(parts[k]) for k in range(len(cols))}
            rows.append(row)
        i += 1  # skip terminator line
        tables[table] = rows
    return tables


def _json_load(raw: str, fallback: Any) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError):
        return fallback


def _pick_thumb(thumbnails: dict[str, Any]) -> str:
    if not isinstance(thumbnails, dict):
        return ""
    for key in ("high", "maxres", "standard", "medium", "default"):
        item = thumbnails.get(key)
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    for item in thumbnails.values():
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    return ""


def _legacy_bm_row(row: dict[str, str]) -> dict[str, Any]:
    thumbs = _json_load(row.get("thumbnails", ""), {})
    keywords = _json_load(row.get("keywords", ""), [])
    bm_type = row.get("bm_type", "yt")
    kind = "video" if bm_type == "yt" else "link"
    try:
        list_index = int(row.get("list_index") or 0)
    except ValueError:
        list_index = 0
    try:
        list_items_count = int(row.get("list_items_count") or 0)
    except ValueError:
        list_items_count = 0
    try:
        start_at = float(row.get("start_at") or 0)
    except ValueError:
        start_at = 0.0
    try:
        old_id = int(row.get("id") or 0)
    except ValueError:
        old_id = None
    return {
        "kind": kind,
        "url": row.get("url", ""),
        "title": row.get("title", ""),
        "category": row.get("category", ""),
        "description": row.get("description", ""),
        "channel_id": row.get("channel_id", ""),
        "channel_title": row.get("channel_title", ""),
        "video_id": row.get("video_id", ""),
        "list_id": row.get("list_id", ""),
        "list_index": list_index,
        "list_items_count": list_items_count,
        "duration": parse_iso_duration(row.get("length", "")),
        "length_raw": row.get("length", ""),
        "thumbnails": thumbs if isinstance(thumbs, dict) else {},
        "thumb_url": _pick_thumb(thumbs),
        "keywords": keywords if isinstance(keywords, list) else [],
        "tags": [],
        "notes": "",
        "favorite": 0,
        "watched": 0,
        "start_at": start_at,
        "last_viewed_at": "",
        "view_count": int(row.get("view_count") or 0),
        "like_count": int(row.get("like_count") or 0),
        "comment_count": int(row.get("comment_count") or 0),
        "publish_date": iso_from_any(row.get("publish_date", "")),
        "privacy_status": row.get("privacy_status", ""),
        "original_category": row.get("original_category", ""),
        "source": "legacy",
        "old_id": old_id,
        "created_at": iso_from_any(row.get("created_at", "")),
        "updated_at": iso_from_any(row.get("updated_at", "")) or now_iso(),
    }


def _legacy_bml_row(row: dict[str, str]) -> dict[str, Any]:
    images = _json_load(row.get("image_url", ""), [])
    if not isinstance(images, list):
        images = []
    try:
        old_id = int(row.get("id") or 0)
    except ValueError:
        old_id = None
    first_image = str(images[0]) if images else ""
    return {
        "kind": "link",
        "url": row.get("url", ""),
        "title": row.get("title", ""),
        "category": row.get("category", ""),
        "description": row.get("description", ""),
        "thumbnails": {"images": images},
        "thumb_url": first_image,
        "keywords": [],
        "tags": [],
        "notes": "",
        "source": "legacy",
        "old_id": old_id,
        "created_at": iso_from_any(row.get("created_at", "")),
        "updated_at": now_iso(),
        "duration": 0,
    }


_THEME_MAP = {0: "nocturne", 1: "ocean", 2: "violet", 3: "light", 4: "aurora"}


def import_legacy_dump(db: Database, path: str | Path | None = None) -> dict[str, Any]:
    """Import bookmarks, categories and initial preferences from db.backup.pgsql."""
    dump_path = Path(path) if path else paths.legacy_dump_path()
    if not dump_path.is_file():
        return {"ok": False, "error": f"fail puudub: {dump_path}", "added": 0, "skipped": 0, "found": False}
    try:
        tables = parse_pg_dump(dump_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "added": 0, "skipped": 0, "found": False}

    added = 0
    skipped = 0
    for row in tables.get("api_bm", []):
        data = _legacy_bm_row(row)
        if not data.get("url"):
            continue
        _, created = db.add_bookmark(data)
        if created:
            added += 1
        else:
            skipped += 1
    for row in tables.get("api_bml", []):
        data = _legacy_bml_row(row)
        if not data.get("url"):
            continue
        _, created = db.add_bookmark(data)
        if created:
            added += 1
        else:
            skipped += 1

    categories: list[str] = []
    users = tables.get("api_customuser", [])
    if users:
        cats = _parse_pg_array(users[0].get("categories", ""))
        categories = [c for c in cats if c]
        custom = db.get_setting("custom_categories", []) or []
        merged = list(dict.fromkeys(list(custom) + categories))
        db.set_setting("custom_categories", merged)

    first_import = not bool(db.get_setting("legacy_imported", False))
    if first_import and users and tables.get("api_useroptions"):
        opts = tables["api_useroptions"][0]
        try:
            theme_id = int(opts.get("theme", "0"))
        except ValueError:
            theme_id = 0
        db.set_setting("theme", _THEME_MAP.get(theme_id, "nocturne"))
        loc = (opts.get("localization") or "et").lower()
        db.set_setting("language", "en" if loc.startswith("en") else "et")

    db.set_setting("legacy_imported", True)
    return {
        "ok": True,
        "found": True,
        "added": added,
        "skipped": skipped,
        "categories": categories,
    }


class _BookmarkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.dl_stack: list[str] = []
        self.pending_folder: str | None = None
        self._in_h3 = False
        self._h3_text: list[str] = []
        self._in_a = False
        self._a_href = ""
        self._a_text: list[str] = []
        self._a_add_date = ""
        self.records: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attrd = {k.lower(): (v or "") for k, v in attrs}
        if t == "h3":
            self._in_h3 = True
            self._h3_text = []
        elif t == "dl":
            if self.pending_folder is not None:
                self.dl_stack.append(self.pending_folder)
                self.pending_folder = None
            elif not self.dl_stack:
                self.dl_stack.append("")
        elif t == "a":
            href = attrd.get("href", "").strip()
            if href and not href.lower().startswith(("javascript:", "place:", "data:")):
                self._in_a = True
                self._a_href = href
                self._a_text = []
                self._a_add_date = attrd.get("add_date", "")
        elif t == "dd" and self._in_a:
            pass

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "h3" and self._in_h3:
            self._in_h3 = False
            self.pending_folder = "".join(self._h3_text).strip()
        elif t == "dl":
            if self.dl_stack:
                self.dl_stack.pop()
        elif t == "a" and self._in_a:
            self._in_a = False
            folder = ""
            for f in reversed(self.dl_stack):
                if f:
                    folder = f
                    break
            title = "".join(self._a_text).strip()
            created = ""
            if self._a_add_date and self._a_add_date.isdigit():
                try:
                    created = datetime.fromtimestamp(int(self._a_add_date), tz=timezone.utc).isoformat(
                        timespec="seconds"
                    )
                except (OverflowError, OSError, ValueError):
                    created = ""
            self.records.append({
                "url": self._a_href,
                "title": title,
                "folder": folder[:50],
                "created_at": created,
            })

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_text.append(data)
        if self._in_a:
            self._a_text.append(data)


def import_browser_html(db: Database, path: str | Path) -> dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": str(exc), "added": 0, "skipped": 0}
    parser = _BookmarkHTMLParser()
    parser.feed(text)
    added = 0
    skipped = 0
    for rec in parser.records:
        desc = detect_url(rec["url"])
        if desc["kind"] not in ("video", "playlist", "link", "media") or desc["url"].lower().startswith("javascript:"):
            continue
        data = {
            "kind": "link" if desc["kind"] == "media" else desc["kind"],
            "url": desc["url"],
            "title": rec["title"] or desc["url"],
            "category": rec["folder"] or "",
            "video_id": desc["video_id"],
            "list_id": desc["list_id"],
            "start_at": desc["start_seconds"],
            "created_at": rec["created_at"] or now_iso(),
            "source": "browser",
        }
        _, created = db.add_bookmark(data)
        if created:
            added += 1
        else:
            skipped += 1
    return {"ok": True, "added": added, "skipped": skipped}


def export_browser_html(db: Database, path: str | Path) -> int:
    """Write a Netscape bookmark HTML file grouped by category."""
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for b in db.list_bookmarks():
        by_cat.setdefault(b.get("category") or "Bookmarks", []).append(b)
    lines = [
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
        '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
        "<TITLE>Bookmarks</TITLE>",
        "<H1>Bookmarks</H1>",
        "<DL><p>",
    ]
    for cat in sorted(by_cat, key=lambda s: s.lower()):
        lines.append(f"    <DT><H3>{html.escape(cat)}</H3>")
        lines.append("    <DL><p>")
        for b in by_cat[cat]:
            title = html.escape(b.get("title") or b["url"])
            url = html.escape(b["url"], quote=True)
            add_date = ""
            try:
                dt = datetime.fromisoformat(str(b.get("created_at", "")).replace("Z", "+00:00"))
                add_date = f' ADD_DATE="{int(dt.timestamp())}"'
            except (ValueError, OSError):
                add_date = ""
            lines.append(f'        <DT><A HREF="{url}"{add_date}>{title}</A>')
        lines.append("    </DL><p>")
    lines.append("</DL><p>")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sum(len(v) for v in by_cat.values())
