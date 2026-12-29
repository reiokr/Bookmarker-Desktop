"""URL detection, YouTube identifiers, durations and chapter parsing."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", re.I)
_BARE_URL_RE = re.compile(
    r"(?<![\w/.])((?:www\.)?(?:youtube\.com|youtu\.be|rumble\.com|vimeo\.com|github\.com)/[^\s<>\"'\)\]]+)",
    re.I,
)
_DURATION_RE = re.compile(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$")
_TS_RE = re.compile(r"^\s*(?:\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}:\d{2})\s*$")
_CHAPTER_LINE_RE = re.compile(
    r"^\s*(?:[-*•·]\s*)?(?P<ts>\d{1,2}:\d{2}(?::\d{2})?)\s*(?:[-–—:.)\]]\s*)?(?P<label>.*\S)?\s*$"
)

_SMART_PLAYLIST = {"list", "start_radio", "rd"}


def extract_urls(text: str) -> list[str]:
    """Extract http(s) URLs from arbitrary pasted text, preserving order."""
    if not text:
        return []
    matches: list[tuple[int, str]] = []
    for m in _URL_RE.finditer(text):
        u = _clean_url(m.group(0))
        if u:
            matches.append((m.start(), u))
    for m in _BARE_URL_RE.finditer(text):
        u = _clean_url("https://" + m.group(1))
        if u:
            matches.append((m.start(), u))
    matches.sort(key=lambda x: x[0])
    found: list[str] = []
    seen: set[str] = set()
    for _pos, u in matches:
        if u not in seen:
            seen.add(u)
            found.append(u)
    return found


def _clean_url(url: str) -> str:
    url = url.strip().rstrip(".,;:!?)\"'")
    return url


def parse_duration_param(value: str | None) -> int:
    """Parse t= / start= values such as 150, 150s, 2m30s, 1h2m3s."""
    if not value:
        return 0
    value = str(value).strip().lower()
    if value.isdigit():
        return int(value)
    hours = re.search(r"(\d+)h", value)
    mins = re.search(r"(\d+)m", value)
    secs = re.search(r"(\d+)s", value)
    total = 0
    if hours:
        total += int(hours.group(1)) * 3600
    if mins:
        total += int(mins.group(1)) * 60
    if secs:
        total += int(secs.group(1))
    return total


def parse_youtube(url: str) -> dict:
    """Return YouTube details for a URL.

    Keys: is_youtube, kind ('video'|'playlist'|'channel'|None), video_id,
    list_id, channel_id, start_seconds.
    """
    info = {
        "is_youtube": False,
        "kind": None,
        "video_id": "",
        "list_id": "",
        "channel_id": "",
        "start_seconds": 0,
    }
    try:
        p = urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return info
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    is_yt = host in ("youtube.com", "youtu.be", "music.youtube.com", "m.youtube.com")
    if not is_yt:
        return info
    info["is_youtube"] = True
    q = parse_qs(p.query)
    path = p.path or "/"

    vid = ""
    if host == "youtu.be":
        vid = path.strip("/").split("/")[0]
    elif path.startswith("/watch"):
        vid = (q.get("v") or [""])[0]
    elif path.startswith("/shorts/") or path.startswith("/embed/") or path.startswith("/live/") or path.startswith("/v/"):
        parts = [x for x in path.split("/") if x]
        if len(parts) >= 2:
            vid = parts[1]
    if vid and not re.fullmatch(r"[A-Za-z0-9_-]{6,}", vid):
        vid = ""

    list_id = (q.get("list") or [""])[0].strip()
    channel_id = ""
    if path.startswith("/channel/"):
        parts = [x for x in path.split("/") if x]
        if len(parts) >= 2:
            channel_id = parts[1]
    start = 0
    for key in ("t", "start", "time_continue"):
        if key in q:
            start = parse_duration_param(q[key][0])
            if start:
                break
    if not start and p.fragment:
        frag = p.fragment
        if frag.startswith("t="):
            start = parse_duration_param(frag[2:])

    info["video_id"] = vid
    info["list_id"] = list_id
    info["channel_id"] = channel_id
    info["start_seconds"] = start

    if vid:
        info["kind"] = "video"
    elif list_id:
        info["kind"] = "playlist"
    elif path.startswith("/playlist") and list_id:
        info["kind"] = "playlist"
    elif path.startswith("/channel/") or path.startswith("/@") or path.startswith("/c/") or path.startswith("/user/"):
        info["kind"] = "channel"
    elif path.startswith("/playlist"):
        info["kind"] = "playlist"
    return info


RUMBLE_VIDEO_PREFIX = "rm:"


def parse_rumble(url: str) -> dict:
    """Return Rumble video details for a video page or embed URL.

    Keys: is_rumble, kind ('video'|None), video_id ('rm:v...' or ''), embed_id.
    """
    info = {
        "is_rumble": False,
        "kind": None,
        "video_id": "",
        "embed_id": "",
        "start_seconds": 0,
    }
    try:
        p = urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return info
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    if not (host == "rumble.com" or host.endswith(".rumble.com")):
        return info
    info["is_rumble"] = True
    path = p.path or "/"
    token = ""
    embed = re.match(r"^/embed/(v[A-Za-z0-9]+)(?:/.*)?$", path)
    if embed:
        token = embed.group(1)
        info["embed_id"] = token
    else:
        page = re.match(
            r"^/(v(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{4,})(?:-[^/]*)?(?:\.html)?/?$",
            path,
        )
        if page:
            token = page.group(1)
    if token:
        info["kind"] = "video"
        info["video_id"] = RUMBLE_VIDEO_PREFIX + token
    q = parse_qs(p.query)
    for key in ("start", "t"):
        if key in q:
            start = parse_duration_param(q[key][0])
            if start:
                info["start_seconds"] = start
                break
    return info


def is_rumble_url(url: str) -> bool:
    return bool(parse_rumble(url).get("is_rumble"))


def is_rumble_video_id(video_id: str | None) -> bool:
    return str(video_id or "").startswith(RUMBLE_VIDEO_PREFIX)


def external_service(url: str, video_id: str = "") -> str:
    """Return the service key for an 'Open' button icon."""
    if parse_youtube(url or "").get("is_youtube"):
        return "youtube"
    if parse_rumble(url or "").get("is_rumble"):
        return "rumble"
    vid = str(video_id or "")
    if vid.startswith(RUMBLE_VIDEO_PREFIX):
        return "rumble"
    if vid:
        return "youtube"
    return "external"


def detect_url(url: str) -> dict:
    """Classify any URL into a bookmark descriptor."""
    url = (url or "").strip()
    if "://" not in url and url:
        url = "https://" + url
    yt = parse_youtube(url)
    rb = parse_rumble(url)
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        host = ""
    result = {
        "url": url,
        "host": host,
        "kind": "link",
        "video_id": "",
        "list_id": "",
        "channel_id": "",
        "start_seconds": 0,
        "is_youtube": yt["is_youtube"],
        "is_rumble": rb["is_rumble"],
    }
    if yt["is_youtube"]:
        if yt["kind"] == "video":
            result["kind"] = "video"
            result["video_id"] = yt["video_id"]
            result["list_id"] = yt["list_id"]
            result["start_seconds"] = yt["start_seconds"]
        elif yt["kind"] == "playlist":
            result["kind"] = "playlist"
            result["list_id"] = yt["list_id"]
        elif yt["kind"] == "channel":
            result["kind"] = "link"
            result["channel_id"] = yt["channel_id"]
        else:
            result["kind"] = "link"
    elif rb["kind"] == "video":
        result["kind"] = "video"
        result["video_id"] = rb["video_id"]
        result["start_seconds"] = rb["start_seconds"]
    else:
        path = urlparse(url).path.lower() if "://" in url else ""
        if re.search(r"\.(mp4|webm|ogv|ogg|mp3|m4a|flac|wav|mkv)$", path):
            result["kind"] = "media"
    if yt["is_youtube"] and yt["kind"] == "video":
        result["kind"] = "video"
    return result


def parse_iso_duration(value: str | None) -> int:
    """Convert ISO-8601 duration (PT47M5S, P1DT18H58M12S) to seconds."""
    if not value:
        return 0
    s = str(value).strip()
    if s.isdigit():
        return int(s)
    m = _DURATION_RE.match(s)
    if not m:
        return 0
    days = int(m.group(1) or 0)
    hours = int(m.group(2) or 0)
    minutes = int(m.group(3) or 0)
    seconds = float(m.group(4) or 0)
    return int(days * 86400 + hours * 3600 + minutes * 60 + seconds)


def format_duration(seconds: float | int | None, long: bool = False) -> str:
    """Format seconds as 1:02:03 (or 1h 2m with long=True)."""
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    if total < 0:
        total = 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if long:
        if h:
            return f"{h}h {m}m" if m else f"{h}h"
        if m:
            return f"{m}m {s}s" if s else f"{m}m"
        return f"{s}s"
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def parse_timestamp(text: str | None) -> int | None:
    """Parse 'ss', 'mm:ss' or 'hh:mm:ss' into seconds."""
    if not text:
        return None
    t = str(text).strip()
    if not t:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return int(float(t))
    parts = t.split(":")
    if not all(re.fullmatch(r"\d{1,3}", p) for p in parts) or len(parts) > 3:
        return None
    values = [int(p) for p in parts]
    if len(values) == 2 and values[1] >= 60:
        return None
    if len(values) == 3 and (values[1] >= 60 or values[2] >= 60):
        return None
    total = 0
    for val in values:
        total = total * 60 + val
    return total


def parse_chapters(description: str | None) -> list[dict]:
    """Extract chapter/timestamp lines from a video description."""
    if not description:
        return []
    chapters: list[dict] = []
    seen: set[int] = set()
    for raw in str(description).replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        m = _CHAPTER_LINE_RE.match(line)
        if not m:
            continue
        ts_text = m.group("ts")
        secs = parse_timestamp(ts_text)
        if secs is None:
            continue
        label = (m.group("label") or "").strip()
        # Skip bare timestamps and huge nonsense values (> 24h)
        if secs > 86400:
            continue
        if secs in seen:
            continue
        seen.add(secs)
        chapters.append({"seconds": secs, "label": label or format_duration(secs)})
    chapters.sort(key=lambda c: c["seconds"])
    return chapters


def simplify_description(text: str | None, limit: int = 4000) -> str:
    if not text:
        return ""
    t = str(text).replace("\r", "").strip()
    if len(t) > limit:
        t = t[:limit].rstrip() + "…"
    return t
