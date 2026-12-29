"""Keyless metadata/thumbnails/stream resolution plus quota-gated YouTube Data API calls."""
from __future__ import annotations

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from . import paths, quota
from .db import Database, ttl_seconds
from .urls import detect_url, format_duration, is_rumble_video_id, parse_rumble

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "BookmarkerDesktop/1.0 (native Qt app)"
)
ANDROID_VR_CLIENT = {
    "clientName": "ANDROID_VR",
    "clientVersion": "1.62.27",
    "deviceMake": "Oculus",
    "deviceModel": "Quest 3",
    "androidSdkVersion": 32,
    "osName": "Android",
    "osVersion": "12",
    "hl": "en",
    "gl": "US",
}
IOS_CLIENT = {
    "clientName": "IOS",
    "clientVersion": "20.10.4",
    "deviceMake": "Apple",
    "deviceModel": "iPhone16,2",
    "osName": "iPhone",
    "osVersion": "18.3.2.22D82",
    "hl": "en",
    "gl": "US",
}
# IOS_PRODUCER is the only public client that serves direct, full-range mp4
# (H.264 + AAC) URLs without a PO token; the regular IOS/ANDROID_VR clients
# sign rqh=1 URLs that stop after the first few MiB.
IOS_PRODUCER_CLIENT = {
    "clientName": "IOS_PRODUCER",
    "clientVersion": "0.147.945",
    "deviceMake": "Apple",
    "deviceModel": "iPhone16,2",
    "userAgent": "com.google.ios.youtubeproducer/0.147.945 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)",
    "osName": "iPhone",
    "osVersion": "18.3.2.22D82",
    "hl": "en",
    "gl": "US",
}
VISIONOS_CLIENT = {
    "clientName": "VISIONOS",
    "clientVersion": "1.02",
    "deviceMake": "Apple",
    "deviceModel": "RealityDevice17,1",
    "userAgent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/26.0 Safari/605.1.15"
    ),
    "osName": "visionOS",
    "osVersion": "26.5.23O471",
    "hl": "en",
    "gl": "US",
}
CLIENT_IDS = {
    "IOS_PRODUCER": "92",
    "VISIONOS": "101",
    "IOS": "5",
    "ANDROID_VR": "28",
    "WEB": "1",
}
INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/"
_visitor_cache: dict[str, str] = {}


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "et,en;q=0.8"})
    return s


def _cache_ttl(db: Database | None) -> int | None:
    if db is None:
        return 7 * 24 * 3600
    return ttl_seconds(str(db.get_setting("cache_ttl", "7d") or "7d"))


def _visitor_data() -> str:
    """Fetch and cache the public visitorData token some Innertube clients need."""
    if "v" in _visitor_cache:
        return _visitor_cache["v"]
    value = ""
    try:
        resp = requests.get(
            "https://www.youtube.com/",
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
            timeout=8,
        )
        m = re.search(r'"visitorData":"([^"]+)"', resp.text or "")
        if m:
            value = m.group(1)
    except Exception:  # noqa: BLE001
        value = ""
    _visitor_cache["v"] = value
    return value


def _innertube(endpoint: str, payload: dict[str, Any], client: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
    body = dict(payload)
    ctx_client = dict(client)
    if ctx_client.get("clientName") == "VISIONOS" and not ctx_client.get("visitorData"):
        visitor = _visitor_data()
        if visitor:
            ctx_client["visitorData"] = visitor
    body.setdefault("context", {"client": ctx_client})
    ua = ctx_client.get("userAgent") or (
        f"{ctx_client.get('clientName', 'ANDROID_VR')}/{ctx_client.get('clientVersion', '1.0')}"
    )
    headers = {
        "User-Agent": ua,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Origin": "https://www.youtube.com",
    }
    cid = CLIENT_IDS.get(str(ctx_client.get("clientName") or ""))
    if cid:
        headers["X-YouTube-Client-Name"] = cid
    if ctx_client.get("clientVersion"):
        headers["X-YouTube-Client-Version"] = str(ctx_client["clientVersion"])
    if ctx_client.get("visitorData"):
        headers["X-Goog-Visitor-Id"] = str(ctx_client["visitorData"])
    resp = requests.post(
        INNERTUBE_URL + endpoint + "?prettyPrint=false",
        json=body,
        headers=headers,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def _pick_thumbnail_from_list(thumbnails: list[dict[str, Any]] | None) -> str:
    if not thumbnails:
        return ""
    best = ""
    best_w = 0
    for t in thumbnails:
        try:
            w = int(t.get("width") or 0)
        except (TypeError, ValueError):
            w = 0
        url = str(t.get("url") or "")
        if url and w >= best_w:
            best = url
            best_w = w
    return best or str(thumbnails[-1].get("url") or "")


def _pick_thumbnail_from_dict(thumbs: dict[str, Any]) -> str:
    for key in ("maxres", "high", "standard", "medium", "default"):
        item = thumbs.get(key)
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    return ""


def _player_from_innertube(video_id: str, client: dict[str, Any]) -> dict[str, Any] | None:
    try:
        data = _innertube(
            "player",
            {"videoId": video_id, "contentCheckOk": True, "racyCheckOk": True},
            client,
        )
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    status = str((data.get("playabilityStatus") or {}).get("status") or "")
    if status and status not in ("OK", "LIVE_STREAM_OFFLINE"):
        return None
    details = data.get("videoDetails") or {}
    if not details:
        return None
    micro = (data.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    thumbs = details.get("thumbnail", {}).get("thumbnails") or []
    thumb_url = _pick_thumbnail_from_list(thumbs)
    if not thumb_url:
        thumb_url = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    try:
        duration = int(details.get("lengthSeconds") or 0)
    except (TypeError, ValueError):
        duration = 0
    try:
        view_count = int(details.get("viewCount") or 0)
    except (TypeError, ValueError):
        view_count = 0
    info = {
        "video_id": video_id,
        "title": str(details.get("title") or ""),
        "channel_title": str(details.get("author") or ""),
        "channel_id": str(details.get("channelId") or ""),
        "description": str(details.get("shortDescription") or ""),
        "duration": duration,
        "view_count": view_count,
        "keywords": [str(k) for k in (details.get("keywords") or [])],
        "thumb_url": thumb_url,
        "publish_date": str(micro.get("publishDate") or micro.get("uploadDate") or ""),
        "privacy_status": "public" if not micro.get("isUnlisted") else "unlisted",
        "streams": data.get("streamingData") or {},
    }
    return info


def _oembed_video(video_id: str) -> dict[str, Any] | None:
    try:
        r = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        d = r.json()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(d, dict) or not d.get("title"):
        return None
    return {
        "video_id": video_id,
        "title": str(d.get("title") or ""),
        "channel_title": str(d.get("author_name") or ""),
        "channel_id": "",
        "description": "",
        "duration": 0,
        "view_count": 0,
        "keywords": [],
        "thumb_url": str(d.get("thumbnail_url") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"),
        "publish_date": "",
        "privacy_status": "public",
    }


def resolve_video_info(video_id: str, db: Database | None = None, use_cache: bool = True) -> dict[str, Any] | None:
    """Keyless video metadata via YouTube's public Innertube endpoint (0 API quota)."""
    if not video_id:
        return None
    cache_key = f"videoinfo:{video_id}"
    if db is not None and use_cache:
        cached = db.cache_get(cache_key)
        if isinstance(cached, dict) and cached.get("title"):
            cached["_cached"] = True
            return cached
    if paths.offline_mode():
        return None
    info = _player_from_innertube(video_id, IOS_PRODUCER_CLIENT)
    if info is None:
        # Retry with other public clients before falling back to oEmbed
        info = _player_from_innertube(video_id, IOS_CLIENT)
    if info is None:
        info = _player_from_innertube(video_id, ANDROID_VR_CLIENT)
    if info is None:
        info = _oembed_video(video_id)
    if info is None:
        return None
    info.pop("streams", None)
    if db is not None:
        db.cache_set(cache_key, info, _cache_ttl(db))
    return info


def _video_codec_rank(mime: str) -> int:
    m = mime.lower()
    if m.startswith("video/mp4"):
        if "avc1" in m or "avc3" in m:
            return 3
        if "av01" in m:
            return 2
        return 1
    if m.startswith("video/webm") and ("vp9" in m or "vp09" in m or "vp8" in m):
        return 1
    return 0


def _audio_codec_rank(mime: str) -> int:
    m = mime.lower()
    if m.startswith("audio/mp4"):
        return 3 if "mp4a" in m else 2
    if m.startswith("audio/webm") and "opus" in m:
        return 1
    return 0


def _pick_progressive_format(data: dict[str, Any]) -> dict[str, Any] | None:
    """Choose a muxed mp4 (video+audio) format from streamingData."""
    sd = data.get("streamingData") or {}
    formats = list(sd.get("formats") or []) + list(sd.get("adaptiveFormats") or [])
    candidates: list[dict[str, Any]] = []
    for f in formats:
        url = str(f.get("url") or "")
        if not url.startswith("https://"):
            continue
        mime = str(f.get("mimeType") or "")
        # Skip HLS/DASH manifests and video-only adaptive streams
        if "mp4" not in mime and "webm" not in mime:
            continue
        if not (mime.startswith("video/mp4") or mime.startswith("video/webm")):
            continue
        codecs = mime.lower()
        if "mp4a" not in codecs and not f.get("audioQuality"):
            continue
        if "mp4a" not in codecs and "opus" not in codecs:
            continue
        candidates.append(f)
    if not candidates:
        return None

    def score(f: dict[str, Any]) -> tuple[int, int]:
        try:
            h = int(f.get("height") or 0)
        except (TypeError, ValueError):
            h = 0
        mime = str(f.get("mimeType") or "")
        # Prefer H.264/mp4, and resolution closest to 720p without exceeding 1080p
        if h > 1080:
            h_penalty = -h
        else:
            h_penalty = -abs(h - 720)
        return (_video_codec_rank(mime), h_penalty)

    candidates.sort(key=score, reverse=True)
    return candidates[0]


def _pick_adaptive_streams(data: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Pick separate video-only and audio-only streams (YouTube's adaptive formats)."""
    sd = data.get("streamingData") or {}
    adaptive = list(sd.get("adaptiveFormats") or [])
    videos: list[dict[str, Any]] = []
    audios: list[dict[str, Any]] = []
    for f in adaptive:
        url = str(f.get("url") or "")
        if not url.startswith("https://"):
            continue
        mime = str(f.get("mimeType") or "")
        if mime.startswith("video/"):
            if _video_codec_rank(mime) > 0:
                videos.append(f)
        elif mime.startswith("audio/"):
            if _audio_codec_rank(mime) > 0:
                audios.append(f)
    if not videos or not audios:
        return None, None

    def video_score(f: dict[str, Any]) -> tuple[int, int, int]:
        try:
            h = int(f.get("height") or 0)
        except (TypeError, ValueError):
            h = 0
        mime = str(f.get("mimeType") or "")
        if h > 1080:
            h_penalty = -h
        else:
            h_penalty = -abs(h - 720)
        try:
            bitrate = int(f.get("bitrate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        # Prefer H.264/mp4, around 720p, then a gentler bitrate at the same size
        return (_video_codec_rank(mime), h_penalty, -bitrate)

    def audio_score(f: dict[str, Any]) -> tuple[int, int, int, int]:
        mime = str(f.get("mimeType") or "")
        track = f.get("audioTrack")
        track = track if isinstance(track, dict) else {}
        original = 0 if track.get("isAutoDubbed") else 1
        default = 1 if track.get("audioIsDefault") else 0
        try:
            bitrate = int(f.get("bitrate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        # Original/default audio first (never auto-dubbed), then AAC/MP4, then bitrate
        return (original, default, _audio_codec_rank(mime), min(bitrate, 160_000))

    videos.sort(key=video_score, reverse=True)
    audios.sort(key=audio_score, reverse=True)
    return videos[0], audios[0]


PLAYBACK_CLIENTS = (IOS_PRODUCER_CLIENT, VISIONOS_CLIENT, IOS_CLIENT, ANDROID_VR_CLIENT)


def _googlevideo_host(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except Exception:  # noqa: BLE001
        return False
    return host.endswith(".googlevideo.com") or host == "googlevideo.com"


def _probe_stream_url(url: str, content_length: int = 0, timeout: float = 6.0) -> str:
    """Check whether googlevideo serves the whole stream, not just its first bytes.

    YouTube signs adaptive URLs with ``rqh=1`` and only lets a client read the
    first few MiB of some clients' URLs; those streams stop mid-playback or
    leave a black screen. A bounded Range request at the very end of the file
    separates a complete stream ("full") from a truncated one ("partial"); an
    empty string means the URL is not usable at all.
    """
    if not url:
        return ""

    def fetch(range_header: str) -> bool:
        try:
            resp = requests.get(url, headers={"Range": range_header}, timeout=timeout, stream=True)
        except Exception:  # noqa: BLE001
            return False
        try:
            if resp.status_code not in (200, 206):
                return False
            return bool(next(resp.iter_content(64), b""))
        except Exception:  # noqa: BLE001
            return False
        finally:
            resp.close()

    try:
        length = int(content_length or 0)
    except (TypeError, ValueError):
        length = 0
    if length > 1024:
        end = length - 1
        if fetch(f"bytes={max(0, end - 1023)}-{end}"):
            return "full"
    if fetch("bytes=0-1023"):
        return "partial"
    return ""


def _playability_error(data: dict[str, Any]) -> dict[str, Any] | None:
    """Extract YouTube's own availability/error message from a player response."""
    ps = data.get("playabilityStatus") if isinstance(data, dict) else None
    if not isinstance(ps, dict):
        return None
    status = str(ps.get("status") or "ERROR")
    reason = str(ps.get("reason") or "").strip()
    subreason = ""
    err_screen = ps.get("errorScreen")
    renderer = err_screen.get("playerErrorMessageRenderer") if isinstance(err_screen, dict) else None
    if isinstance(renderer, dict):
        r = _runs_text(renderer.get("reason")).strip()
        s = _runs_text(renderer.get("subreason")).strip()
        if r:
            reason = r
        if s:
            subreason = s
    if not subreason:
        sub = ps.get("subreason")
        if sub:
            subreason = _runs_text(sub).strip()
    messages: list[str] = []
    raw_messages = ps.get("messages")
    if isinstance(raw_messages, list):
        for item in raw_messages:
            text = _runs_text(item).strip()
            if text and text not in messages:
                messages.append(text)
    parts: list[str] = []
    for part in [reason, subreason, *messages]:
        if part and part not in parts:
            parts.append(part)
    text = "\n".join(parts)
    if status == "OK" and not text:
        return None
    return {
        "status": status,
        "reason": reason,
        "subreason": subreason,
        "messages": messages,
        "text": text,
    }


def _stream_error_rank(err: dict[str, Any]) -> tuple[int, int, int]:
    return (
        2 if err.get("subreason") else 0,
        1 if (err.get("reason") or err.get("messages")) else 0,
        len(str(err.get("text") or "")),
    )


def resolve_stream_result(video_id: str) -> dict[str, Any]:
    """Resolve direct googlevideo URLs for QtMultimedia playback.

    Returns ``{"ok": True, "stream": {...}}`` on success or
    ``{"ok": False, "error": {...}}`` with YouTube's playability message when
    the video is removed, private, blocked or otherwise unavailable. Offline
    or pure network failures have ``error=None``.

    YouTube serves either a muxed progressive stream (older/simple videos) or
    separate video-only and audio-only adaptive streams. Both are handled here.
    IOS_PRODUCER is tried first because it returns H.264/AAC URLs that serve
    every byte range (so seeking and long videos work); the other clients
    are fallbacks. A stream whose tail cannot be fetched is only returned if
    no client offers a complete stream. This is keyless (no Google Data API
    quota). Stream URLs expire after a few hours, so they are resolved fresh
    on every play and never cached.
    """
    if not video_id:
        return {"ok": False, "error": None}
    if paths.offline_mode():
        return {"ok": False, "error": None}
    partial: dict[str, Any] | None = None
    errors: list[dict[str, Any]] = []
    for client in PLAYBACK_CLIENTS:
        try:
            data = _innertube(
                "player",
                {"videoId": video_id, "contentCheckOk": True, "racyCheckOk": True},
                client,
            )
        except Exception:  # noqa: BLE001
            continue
        status = str((data.get("playabilityStatus") or {}).get("status") or "")
        if status and status != "OK":
            info = _playability_error(data)
            if info is not None and info not in errors:
                errors.append(info)
            continue
        err = _playability_error(data)
        if err is not None:
            if err not in errors:
                errors.append(err)
            continue
        title = str((data.get("videoDetails") or {}).get("title") or "")
        fmt = _pick_progressive_format(data)
        video_fmt = fmt
        audio_fmt = None
        if video_fmt is None:
            video_fmt, audio_fmt = _pick_adaptive_streams(data)
        if not video_fmt:
            continue
        url = str(video_fmt.get("url") or "")
        if not url.startswith("https://") or not _googlevideo_host(url):
            continue
        result: dict[str, Any] = {
            "url": url,
            "mime": str(video_fmt.get("mimeType") or ""),
            "itag": video_fmt.get("itag"),
            "height": int(video_fmt.get("height") or 0),
            "client": client.get("clientName", ""),
            "title": title,
        }
        audio_len = 0
        if audio_fmt is not None:
            audio_url = str(audio_fmt.get("url") or "")
            if audio_url.startswith("https://") and _googlevideo_host(audio_url):
                result["audio_url"] = audio_url
                result["audio_mime"] = str(audio_fmt.get("mimeType") or "")
                result["audio_itag"] = audio_fmt.get("itag")
                try:
                    audio_len = int(audio_fmt.get("contentLength") or 0)
                except (TypeError, ValueError):
                    audio_len = 0
        video_len = 0
        try:
            video_len = int(video_fmt.get("contentLength") or 0)
        except (TypeError, ValueError):
            video_len = 0
        result["content_length"] = video_len
        if audio_fmt is not None and result.get("audio_url"):
            result["audio_content_length"] = audio_len
        video_check = _probe_stream_url(result["url"], video_len)
        audio_check = "full"
        if result.get("audio_url"):
            audio_check = _probe_stream_url(result["audio_url"], audio_len)
            if audio_check == "":
                continue
        if video_check == "full" and audio_check == "full":
            return {"ok": True, "stream": result}
        if video_check and partial is None:
            partial = result
    if partial is not None:
        return {"ok": True, "stream": partial}
    if errors:
        best = max(errors, key=_stream_error_rank)
        return {"ok": False, "error": best}
    return {"ok": False, "error": None}


def resolve_stream(video_id: str) -> dict[str, Any] | None:
    """Backwards-compatible wrapper returning only a playable stream dict."""
    res = resolve_stream_result(video_id)
    if res.get("ok"):
        return res.get("stream")
    return None


# ---------------- Rumble (keyless page/embed config) ----------------

def _extract_js_object_at(text: str, start: int) -> dict[str, Any] | None:
    """Decode a balanced JSON object starting at ``text[start] == '{'``."""
    if start < 0 or start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start:i + 1])
                    except (ValueError, TypeError):
                        return None
                    return value if isinstance(value, dict) else None
    return None


def _extract_js_field_object(text: str, key: str) -> dict[str, Any] | None:
    match = re.search(r'"' + re.escape(key) + r'"\s*:\s*\{', text)
    if not match:
        return None
    brace = text.find("{", match.start())
    return _extract_js_object_at(text, brace)


def _js_string_field(text: str, key: str) -> str:
    match = re.search(r'"' + re.escape(key) + r'"\s*:\s*"((?:\\.|[^"\\])*)"', text)
    if not match:
        return ""
    raw = match.group(1)
    try:
        return str(json.loads('"' + raw + '"'))
    except (ValueError, TypeError):
        return html.unescape(raw)


def _extract_rumble_config(embed_html: str, embed_id: str) -> dict[str, Any]:
    """Extract stream URLs and basic metadata from a Rumble embed page."""
    marker = f'p.f["{embed_id}"]='
    idx = embed_html.find(marker)
    if idx < 0:
        # Older/alternate pages may use single quotes or different spacing.
        match = re.search(r'p\.f\[["\']' + re.escape(embed_id) + r'["\']\]\s*=\s*\{', embed_html)
        if not match:
            return {}
        start = embed_html.find("{", match.start())
        whole = _extract_js_object_at(embed_html, start) or {}
        snippet = embed_html[start:]
        u = whole.get("u") or _extract_js_field_object(snippet, "u") or {}
        ua = whole.get("ua") or _extract_js_field_object(snippet, "ua") or {}
    else:
        snippet = embed_html[idx + len(marker):]
        u = _extract_js_field_object(snippet, "u") or {}
        ua = _extract_js_field_object(snippet, "ua") or {}
    cut = snippet.find(";if(!p.k)")
    if cut > 0:
        snippet = snippet[:cut]
    if not isinstance(u, dict):
        u = {}
    if not isinstance(ua, dict):
        ua = {}
    duration = 0
    dm = re.search(r'"duration"\s*:\s*(\d+(?:\.\d+)?)', snippet)
    if dm:
        try:
            duration = int(float(dm.group(1)))
        except (ValueError, TypeError):
            duration = 0
    live = 0
    lm = re.search(r'"live"\s*:\s*(\d+)', snippet)
    if lm:
        try:
            live = int(lm.group(1))
        except (ValueError, TypeError):
            live = 0
    thumb = _js_string_field(snippet, "i")
    if not thumb:
        tm = re.search(r'"t"\s*:\s*\[\s*\{\s*"i"\s*:\s*"((?:\\.|[^"\\])*)"', snippet)
        if tm:
            try:
                thumb = str(json.loads('"' + tm.group(1) + '"'))
            except (ValueError, TypeError):
                thumb = html.unescape(tm.group(1))
    author = ""
    am = re.search(r'"author"\s*:\s*\{\s*"name"\s*:\s*"((?:\\.|[^"\\])*)"', snippet)
    if am:
        try:
            author = str(json.loads('"' + am.group(1) + '"'))
        except (ValueError, TypeError):
            author = html.unescape(am.group(1))
    return {
        "u": u,
        "ua": ua,
        "title": html.unescape(_js_string_field(snippet, "title")),
        "duration": duration,
        "live": live,
        "author": html.unescape(author),
        "publish_date": _js_string_field(snippet, "pubDate"),
        "thumb_url": thumb,
    }


def _rumble_page_title(page_html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", page_html or "", re.I | re.S)
    if not match:
        return ""
    return html.unescape(re.sub(r"\s+", " ", match.group(1)).strip())


def _fetch_rumble_data(url: str, timeout: float = 14.0) -> dict[str, Any]:
    """Fetch a Rumble video page/embed and its player config (keyless)."""
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "et,en;q=0.8"}
    parsed = parse_rumble(url)
    if not parsed.get("is_rumble"):
        return {"status": "network", "page_html": "", "embed_id": "", "config": {}, "title": ""}
    try:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    except Exception:  # noqa: BLE001
        return {"status": "network", "page_html": "", "embed_id": "", "config": {}, "title": ""}
    page_html = resp.text or ""
    status = int(getattr(resp, "status_code", 0) or 0)
    title = _rumble_page_title(page_html)
    if status != 200:
        err_status = str(status) if status in (404, 410, 451) else "network"
        return {
            "status": err_status, "page_html": page_html, "embed_id": "",
            "config": {}, "title": title,
        }
    embed_id = str(parsed.get("embed_id") or "")
    if not embed_id:
        match = re.search(
            r"https?://(?:www\.)?rumble\.com/embed/(v[A-Za-z0-9]+)/?", page_html
        )
        if not match:
            match = re.search(r"rumble\.com/embed/(v[A-Za-z0-9]+)/?", page_html)
        if match:
            embed_id = match.group(1)
    embed_html = ""
    if embed_id:
        if parsed.get("embed_id"):
            embed_html = page_html
        else:
            try:
                embed_resp = requests.get(
                    f"https://rumble.com/embed/{embed_id}/",
                    headers={**headers, "Referer": url},
                    timeout=timeout,
                    allow_redirects=True,
                )
                if int(getattr(embed_resp, "status_code", 0) or 0) == 200:
                    embed_html = embed_resp.text or ""
            except Exception:  # noqa: BLE001
                embed_html = ""
    config = _extract_rumble_config(embed_html, embed_id) if embed_html and embed_id else {}
    return {
        "status": "200",
        "page_html": page_html,
        "embed_id": embed_id,
        "config": config,
        "title": title,
    }


def _rumble_mp4_candidates(config: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []

    def add(obj: Any, fallback_height: int = 0) -> None:
        if not isinstance(obj, dict):
            return
        url = str(obj.get("url") or "")
        if not url.startswith(("http://", "https://")):
            return
        meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {}
        try:
            height = int(meta.get("h") or fallback_height or 0)
        except (TypeError, ValueError):
            height = int(fallback_height or 0)
        try:
            size = int(meta.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        try:
            bitrate = int(meta.get("bitrate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        candidates.append({
            "url": url,
            "mime": "video/mp4",
            "height": height,
            "content_length": size,
            "bitrate": bitrate,
        })

    u = config.get("u") if isinstance(config.get("u"), dict) else {}
    ua = config.get("ua") if isinstance(config.get("ua"), dict) else {}
    add(u.get("mp4"))
    for key in ("mp4", "webm"):
        group = ua.get(key)
        if isinstance(group, dict):
            if "url" in group:
                add(group)
            else:
                for res_key, item in group.items():
                    try:
                        height = int(res_key)
                    except (TypeError, ValueError):
                        height = 0
                    add(item, height)
        if key == "mp4":
            add(u.get("webm"))
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in candidates:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        unique.append(item)
    return unique


def _pick_rumble_mp4(config: dict[str, Any]) -> dict[str, Any] | None:
    candidates = _rumble_mp4_candidates(config)
    if not candidates:
        return None

    def score(item: dict[str, Any]) -> tuple[int, int]:
        height = int(item.get("height") or 0)
        if height > 1080:
            h_penalty = -height
        else:
            h_penalty = -abs(height - 720)
        return (h_penalty, int(item.get("bitrate") or 0))

    candidates.sort(key=score, reverse=True)
    best = dict(candidates[0])
    best.pop("bitrate", None)
    return best


def _rumble_hls_url(config: dict[str, Any]) -> str:
    u = config.get("u") if isinstance(config.get("u"), dict) else {}
    ua = config.get("ua") if isinstance(config.get("ua"), dict) else {}
    u_hls = u.get("hls")
    if isinstance(u_hls, dict):
        url = str(u_hls.get("url") or "")
        if url.startswith(("http://", "https://")):
            return url
    if isinstance(u_hls, str) and u_hls.startswith(("http://", "https://")):
        return u_hls
    ua_hls = ua.get("hls")
    if isinstance(ua_hls, dict):
        if "url" in ua_hls and str(ua_hls.get("url") or "").startswith(("http://", "https://")):
            return str(ua_hls["url"])
        for key in ("auto", "720", "1080", "480", "360"):
            item = ua_hls.get(key)
            if isinstance(item, dict) and str(item.get("url") or "").startswith(("http://", "https://")):
                return str(item["url"])
        for item in ua_hls.values():
            if isinstance(item, dict) and str(item.get("url") or "").startswith(("http://", "https://")):
                return str(item["url"])
    return ""


def resolve_rumble_stream_result(url: str) -> dict[str, Any]:
    """Resolve a playable Rumble stream (progressive mp4 or HLS)."""
    if not url or paths.offline_mode():
        return {"ok": False, "error": None}
    data = _fetch_rumble_data(url)
    status = str(data.get("status") or "")
    if status in ("404", "410", "451"):
        return {
            "ok": False,
            "error": {"status": status, "text": data.get("title") or f"HTTP {status}"},
        }
    if status != "200":
        return {"ok": False, "error": None}
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    if not config:
        return {"ok": False, "error": None}
    title = str(config.get("title") or data.get("title") or "")
    mp4 = _pick_rumble_mp4(config)
    if mp4 is not None:
        mp4["title"] = title
        return {"ok": True, "stream": mp4}
    hls_url = _rumble_hls_url(config)
    if hls_url:
        try:
            cfg_h = int(config.get("h") or 0)
        except (TypeError, ValueError):
            cfg_h = 0
        return {
            "ok": True,
            "stream": {
                "url": hls_url,
                "mime": "application/vnd.apple.mpegurl",
                "hls": True,
                "height": cfg_h,
                "title": title,
                "content_length": 0,
            },
        }
    u = config.get("u") if isinstance(config.get("u"), dict) else {}
    timeline = u.get("timeline")
    if isinstance(timeline, dict) and str(timeline.get("url") or "").startswith(("http://", "https://")):
        meta = timeline.get("meta") if isinstance(timeline.get("meta"), dict) else {}
        stream = {
            "url": str(timeline["url"]),
            "mime": "video/mp4",
            "height": int(meta.get("h") or 0),
            "title": title,
            "content_length": int(meta.get("size") or 0),
        }
        audio = u.get("audio")
        if isinstance(audio, dict) and str(audio.get("url") or "").startswith(("http://", "https://")):
            ameta = audio.get("meta") if isinstance(audio.get("meta"), dict) else {}
            stream["audio_url"] = str(audio["url"])
            stream["audio_mime"] = "audio/aac"
            stream["audio_content_length"] = int(ameta.get("size") or 0)
        return {"ok": True, "stream": stream}
    return {"ok": False, "error": None}


def fetch_rumble_metadata(url: str, db: Database | None = None, use_cache: bool = True) -> dict[str, Any] | None:
    """Fetch title/description/thumbnail/duration/author for a Rumble video."""
    if not url or paths.offline_mode():
        return None
    cache_key = f"rumblemeta:{url}"
    if db is not None and use_cache:
        cached = db.cache_get(cache_key)
        if isinstance(cached, dict) and cached.get("title"):
            cached["_cached"] = True
            return cached
    data = _fetch_rumble_data(url)
    if str(data.get("status") or "") != "200":
        return None
    page_html = str(data.get("page_html") or "")
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    info: dict[str, Any] = {
        "title": "",
        "description": "",
        "thumb_url": "",
        "channel_title": "",
        "duration": 0,
        "publish_date": "",
    }
    try:
        soup = BeautifulSoup(page_html, "html.parser")
        og_title = soup.find("meta", attrs={"property": "og:title"}) or soup.find(
            "meta", attrs={"name": "twitter:title"}
        )
        title = (og_title.get("content") if og_title else "") or (
            soup.title.string if soup.title and soup.title.string else ""
        )
        desc_meta = (
            soup.find("meta", attrs={"property": "og:description"})
            or soup.find("meta", attrs={"name": "description"})
            or soup.find("meta", attrs={"name": "twitter:description"})
        )
        img_meta = (
            soup.find("meta", attrs={"property": "og:image"})
            or soup.find("meta", attrs={"name": "twitter:image"})
        )
        clean_title = html.unescape(str(title or "").strip())
        if clean_title.lower().endswith(" - rumble"):
            clean_title = clean_title[:-len(" - rumble")].rstrip()
        info["title"] = clean_title[:255]
        info["description"] = html.unescape(
            str((desc_meta.get("content") if desc_meta else "") or "").strip()
        )
        info["thumb_url"] = str((img_meta.get("content") if img_meta else "") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    if not info["title"]:
        info["title"] = str(config.get("title") or data.get("title") or "")[:255]
    if not info["thumb_url"]:
        info["thumb_url"] = str(config.get("thumb_url") or "")
    if config.get("author"):
        info["channel_title"] = str(config.get("author") or "")
    try:
        info["duration"] = int(config.get("duration") or 0)
    except (TypeError, ValueError):
        info["duration"] = 0
    if config.get("publish_date"):
        info["publish_date"] = str(config.get("publish_date") or "")
    if not info["title"]:
        return None
    if db is not None:
        db.cache_set(cache_key, info, _cache_ttl(db))
    return info


CAPTION_CLIENTS = (VISIONOS_CLIENT, ANDROID_VR_CLIENT, IOS_CLIENT, IOS_PRODUCER_CLIENT)


def parse_timedtext_xml(text: str) -> list[tuple[int, int, str]]:
    """Parse YouTube timedtext XML into (start_ms, end_ms, text) cues."""
    if not text or not text.strip():
        return []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    raw: list[tuple[int, int, str]] = []
    for p in root.iter("p"):
        t_raw = p.attrib.get("t")
        if t_raw is None:
            continue
        try:
            start = int(round(float(t_raw)))
        except (TypeError, ValueError):
            continue
        try:
            duration = int(round(float(p.attrib.get("d") or 0)))
        except (TypeError, ValueError):
            duration = 0
        body = html.unescape(re.sub(r"\s+", " ", "".join(p.itertext()))).strip()
        if body:
            raw.append((start, duration, body))
    if not raw:
        for el in root.iter("text"):
            s_raw = el.attrib.get("start")
            if s_raw is None:
                continue
            try:
                start = int(round(float(s_raw) * 1000))
            except (TypeError, ValueError):
                continue
            try:
                duration = int(round(float(el.attrib.get("dur") or 0) * 1000))
            except (TypeError, ValueError):
                duration = 0
            body = html.unescape(re.sub(r"\s+", " ", "".join(el.itertext()))).strip()
            if body:
                raw.append((start, duration, body))
    raw.sort(key=lambda item: item[0])
    cues: list[tuple[int, int, str]] = []
    for index, (start, duration, body) in enumerate(raw):
        if duration <= 0:
            if index + 1 < len(raw):
                duration = max(300, raw[index + 1][0] - start)
            else:
                duration = 3000
        cues.append((start, start + duration, body))
    return cues


def _caption_lang_matches(code: str, preferred: str) -> bool:
    code_l = (code or "").lower()
    pref_l = (preferred or "").lower()
    if not pref_l:
        return False
    return code_l == pref_l or code_l.startswith(pref_l + "-") or code_l.split("-")[0] == pref_l


def fetch_youtube_caption_catalog(video_id: str) -> dict[str, Any] | None:
    """Return available caption tracks and auto-translate target languages."""
    if not video_id or paths.offline_mode():
        return None
    for client in CAPTION_CLIENTS:
        try:
            data = _innertube(
                "player",
                {"videoId": video_id, "contentCheckOk": True, "racyCheckOk": True},
                client,
                timeout=10.0,
            )
        except Exception:  # noqa: BLE001
            continue
        status = str((data.get("playabilityStatus") or {}).get("status") or "")
        if status and status != "OK":
            continue
        renderer = (data.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}
        if not isinstance(renderer, dict):
            continue
        tracks: list[dict[str, str]] = []
        for item in renderer.get("captionTracks") or []:
            if not isinstance(item, dict):
                continue
            base = str(item.get("baseUrl") or "")
            if not base:
                continue
            lang = str(item.get("languageCode") or "")
            tracks.append({
                "language": lang,
                "kind": str(item.get("kind") or ""),
                "name": _runs_text(item.get("name")) or lang,
                "base_url": base,
            })
        if not tracks:
            continue
        translations: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in renderer.get("translationLanguages") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("languageCode") or "")
            if not code or code in seen:
                continue
            seen.add(code)
            translations.append({
                "language": code,
                "name": _runs_text(item.get("languageName")) or code,
            })
        return {"tracks": tracks, "translations": translations}
    return None


def fetch_caption_track_cues(track: dict[str, str]) -> list[tuple[int, int, str]]:
    """Download and parse cues for one caption track from the catalog."""
    base = str(track.get("base_url") or "")
    if not base or paths.offline_mode():
        return []
    try:
        resp = requests.get(
            base,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "et,en;q=0.8"},
            timeout=20,
        )
        if resp.status_code != 200:
            return []
        return parse_timedtext_xml(resp.text)
    except Exception:  # noqa: BLE001
        return []


def _caption_track_score(track: dict[str, str], cues: list[tuple[int, int, str]]) -> tuple[int, int, int]:
    if not cues:
        return (-1, -1, -1)
    span = max(c[1] for c in cues) - min(c[0] for c in cues)
    # 30-second buckets so tiny timing differences don't override track type.
    return (int(span // 30000), 0 if track.get("kind") == "asr" else 1, len(cues))


def pick_caption_source_track(tracks: list[dict[str, str]], preferred_lang: str = "") -> dict[str, str] | None:
    """Pick a track for translation: preferred language, preferring full ASR."""
    if not tracks:
        return None
    prefs = [preferred_lang, "et", "en"]
    for pref in prefs:
        matches = [t for t in tracks if _caption_lang_matches(t.get("language", ""), pref)]
        if not matches:
            continue
        matches.sort(key=lambda t: 0 if t.get("kind") == "asr" else 1)
        return matches[0]
    asr = [t for t in tracks if t.get("kind") == "asr"]
    return (asr or tracks)[0]


def fetch_youtube_captions(video_id: str, preferred_lang: str = "") -> dict[str, Any] | None:
    """Fetch the best available YouTube caption track for a video.

    Returns ``{"language", "label", "kind", "track", "tracks",
    "translations", "cues"}`` where ``cues`` is a list of
    ``(start_ms, end_ms, text)`` tuples, or ``None`` when the video has no
    captions / the request failed. Keyless, no API quota.
    """
    catalog = fetch_youtube_caption_catalog(video_id)
    if not catalog:
        return None
    tracks: list[dict[str, str]] = catalog.get("tracks") or []
    translations: list[dict[str, str]] = catalog.get("translations") or []
    if not tracks:
        return None
    prefs = [preferred_lang, "et", "en"]
    tried_ids: set[int] = set()
    fallback_tracks: list[dict[str, str]] = []

    def try_group(group: list[dict[str, str]]) -> dict[str, Any] | None:
        best_track = None
        best_cues: list[tuple[int, int, str]] = []
        best_score: tuple[int, int, int] | None = None
        for track in group[:4]:
            if id(track) in tried_ids:
                continue
            tried_ids.add(id(track))
            cues = fetch_caption_track_cues(track)
            if not cues:
                continue
            score = _caption_track_score(track, cues)
            if best_score is None or score > best_score:
                best_score = score
                best_track = track
                best_cues = cues
        if best_track is None:
            return None
        return {
            "language": best_track["language"],
            "label": best_track["name"],
            "kind": best_track["kind"],
            "track": best_track,
            "tracks": tracks,
            "translations": translations,
            "cues": best_cues,
        }

    for pref in prefs:
        matches = [t for t in tracks if _caption_lang_matches(t.get("language", ""), pref)]
        if matches:
            result = try_group(matches)
            if result is not None:
                return result
    for track in tracks:
        if id(track) not in tried_ids:
            fallback_tracks.append(track)
    fallback_tracks.sort(key=lambda t: 1 if t.get("kind") == "asr" else 0)
    result = try_group(fallback_tracks)
    return result


def translate_texts(texts: list[str], source_lang: str, target_lang: str) -> list[str]:
    """Translate a batch of short text strings (used for on-demand caption translation)."""
    if not texts:
        return []
    if paths.offline_mode():
        return list(texts)
    src = (source_lang or "en").split("-")[0].lower() or "en"
    dst = (target_lang or "en").lower()
    if src == dst.split("-")[0]:
        return list(texts)
    params = [("client", "gtx"), ("sl", src), ("tl", dst), ("dt", "t")]
    params.extend(("q", str(text)) for text in texts)
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/t",
            params=params,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "et,en;q=0.8"},
            timeout=12,
        )
        if resp.status_code != 200:
            return list(texts)
        data = resp.json()
    except Exception:  # noqa: BLE001
        return list(texts)
    if isinstance(data, str):
        data = [data]
    if isinstance(data, list):
        if len(texts) == 1 and data and isinstance(data[0], list):
            try:
                return [str(data[0][0])]
            except (IndexError, TypeError):
                pass
        if len(data) == len(texts) and all(isinstance(x, str) for x in data):
            return [str(x) for x in data]
        out: list[str] = []
        for item in data:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, list) and item:
                out.append(str(item[0]))
            elif isinstance(item, dict) and "translatedText" in item:
                out.append(str(item["translatedText"]))
        if len(out) == len(texts):
            return out
    return list(texts)


def check_url_availability(url: str) -> dict[str, Any] | None:
    """Check a normal web link/embed page for permanent unavailability.

    Returns ``None`` when the page responds normally, an error dict with the
    page title for 404/410/451, or ``{"status": "network"}`` when the result
    is unknown (offline, timeout, anti-bot status, server error).
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        return {"status": "network", "text": ""}
    if paths.offline_mode():
        return {"status": "offline", "text": ""}
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            timeout=12,
            stream=True,
            allow_redirects=True,
        )
    except Exception:  # noqa: BLE001
        return {"status": "network", "text": ""}
    status = 0
    title = ""
    try:
        status = int(resp.status_code)
        if status in (404, 410, 451):
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total >= 120_000:
                    break
            raw = b"".join(chunks)
            enc = resp.encoding or "utf-8"
            try:
                html = raw.decode(enc, errors="replace")
            except Exception:  # noqa: BLE001
                html = ""
            m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            if m:
                title = re.sub(r"\s+", " ", m.group(1)).strip()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    if status in (404, 410, 451):
        text = title or f"HTTP {status}"
        return {"status": str(status), "reason": title, "text": text}
    if status >= 500 or status in (401, 403, 429):
        return {"status": "network", "text": ""}
    return None


def check_video_playability(video_id: str) -> dict[str, Any] | None:
    """Lightweight availability probe for cards.

    Returns ``None`` when the video is playable, an error dict with YouTube's
    message when it is unavailable, or ``{"status": "network"}`` when the
    result is unknown (offline / network failure). Stops after the first
    definitive response in the common cases to keep background checks cheap.
    """
    if paths.offline_mode():
        return {"status": "offline", "text": ""}
    if not video_id:
        return {"status": "network", "text": ""}
    responded = False
    errors: list[dict[str, Any]] = []
    for client in PLAYBACK_CLIENTS:
        try:
            data = _innertube(
                "player",
                {"videoId": video_id, "contentCheckOk": True, "racyCheckOk": True},
                client,
            )
        except Exception:  # noqa: BLE001
            continue
        responded = True
        ps = data.get("playabilityStatus") or {}
        status = str(ps.get("status") or "")
        if status == "OK":
            return None
        info = _playability_error(data)
        if info and info.get("text"):
            errors.append(info)
            if status == "ERROR":
                return info
    if errors:
        return max(errors, key=_stream_error_rank)
    if not responded:
        return {"status": "network", "text": ""}
    return None


def fetch_web_metadata(url: str, db: Database | None = None, use_cache: bool = True) -> dict[str, Any] | None:
    """Fetch title/description/preview image for a normal web page (keyless)."""
    if not url or not url.lower().startswith(("http://", "https://")):
        return None
    cache_key = f"webmeta:{url}"
    if db is not None and use_cache:
        cached = db.cache_get(cache_key)
        if isinstance(cached, dict) and cached.get("title"):
            cached["_cached"] = True
            return cached
    if paths.offline_mode():
        return None
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            timeout=10,
            stream=True,
            allow_redirects=True,
        )
    except Exception:  # noqa: BLE001
        return None
    try:
        if resp.status_code >= 400:
            return None
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=16384):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total >= 350_000:
                break
        raw = b"".join(chunks)
        enc = resp.encoding
        if not enc or enc.lower() == "iso-8859-1":
            enc = resp.apparent_encoding or "utf-8"
        text = raw.decode(enc, errors="replace")
    except Exception:  # noqa: BLE001
        return None
    finally:
        resp.close()
    info: dict[str, Any] = {"title": "", "description": "", "image_url": "", "thumb_url": ""}
    try:
        soup = BeautifulSoup(text, "html.parser")
        og_title = soup.find("meta", attrs={"property": "og:title"}) or soup.find(
            "meta", attrs={"name": "twitter:title"}
        )
        title = (og_title.get("content") if og_title else "") or (soup.title.string if soup.title and soup.title.string else "")
        desc_meta = (
            soup.find("meta", attrs={"property": "og:description"})
            or soup.find("meta", attrs={"name": "description"})
            or soup.find("meta", attrs={"name": "twitter:description"})
        )
        img_meta = (
            soup.find("meta", attrs={"property": "og:image"})
            or soup.find("meta", attrs={"name": "twitter:image"})
        )
        info["title"] = str(title or "").strip()[:255]
        info["description"] = str((desc_meta.get("content") if desc_meta else "") or "").strip()
        info["image_url"] = str((img_meta.get("content") if img_meta else "") or "").strip()
        info["thumb_url"] = info["image_url"]
    except Exception:  # noqa: BLE001
        pass
    if not info["title"]:
        info["title"] = url
    if db is not None:
        db.cache_set(cache_key, info, _cache_ttl(db))
    return info


def _find_key(obj: Any, key: str) -> Any:
    """Depth-first search for the first dict value under `key`."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_key(v, key)
            if found is not None:
                return found
    return None


def _collect_renderers(obj: Any, key: str, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], dict):
            out.append(obj[key])
        for v in obj.values():
            _collect_renderers(v, key, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_renderers(v, key, out)


def _runs_text(node: Any) -> str:
    if isinstance(node, dict):
        if "simpleText" in node:
            return str(node.get("simpleText") or "")
        if "runs" in node and isinstance(node["runs"], list):
            return "".join(str(r.get("text") or "") for r in node["runs"])
    if isinstance(node, str):
        return node
    return ""


def _browse_playlist(list_id: str) -> dict[str, Any] | None:
    """Keyless playlist page via Innertube browse (returns up to ~20-50 items, 0 quota)."""
    try:
        data = _innertube("browse", {"browseId": f"VL{list_id}"}, ANDROID_VR_CLIENT)
    except Exception:  # noqa: BLE001
        return None
    header = _find_key(data, "playlistHeaderRenderer") or {}
    title = _runs_text(header.get("title")) if isinstance(header, dict) else ""
    total_text = _runs_text(header.get("numVideosText")) if isinstance(header, dict) else ""
    m = re.search(r"\d+", total_text or "")
    total = int(m.group(0)) if m else 0
    desc = _runs_text(header.get("descriptionText")) if isinstance(header, dict) else ""
    renderers: list[dict[str, Any]] = []
    _collect_renderers(data.get("contents", {}), "playlistVideoRenderer", renderers)
    items: list[dict[str, Any]] = []
    for idx, r in enumerate(renderers):
        vid = str(r.get("videoId") or "")
        if not vid:
            continue
        title_text = _runs_text(r.get("title"))
        try:
            duration = int(r.get("lengthSeconds") or 0)
        except (TypeError, ValueError):
            duration = 0
        if not duration:
            lt = _runs_text(r.get("lengthText"))
            if lt:
                parts = [int(p) for p in lt.split(":") if p.isdigit()]
                for p in parts:
                    duration = duration * 60 + p
        thumb = _pick_thumbnail_from_list((r.get("thumbnail") or {}).get("thumbnails") or [])
        if not thumb:
            thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        channel = _runs_text(r.get("shortBylineText"))
        items.append({
            "position": idx,
            "video_id": vid,
            "title": title_text or vid,
            "duration": duration,
            "thumb_url": thumb,
            "channel_title": channel,
        })
    if not title and not items:
        return None
    thumb = items[0]["thumb_url"] if items else ""
    return {
        "list_id": list_id,
        "title": title,
        "description": desc,
        "total": total or len(items),
        "items": items,
        "thumb_url": thumb,
    }


def fetch_playlist_basic(list_id: str, db: Database | None = None, use_cache: bool = True) -> dict[str, Any] | None:
    if not list_id:
        return None
    cache_key = f"playlist_basic:{list_id}"
    if db is not None and use_cache:
        cached = db.cache_get(cache_key)
        if isinstance(cached, dict) and cached.get("title"):
            cached["_cached"] = True
            return cached
    if paths.offline_mode():
        return None
    info = _browse_playlist(list_id)
    if info is None:
        # Fallback to the public playlist page metadata
        meta = fetch_web_metadata(f"https://www.youtube.com/playlist?list={list_id}", db=None, use_cache=False)
        if meta and meta.get("title"):
            info = {
                "list_id": list_id,
                "title": meta["title"],
                "description": meta.get("description", ""),
                "total": 0,
                "items": [],
                "thumb_url": meta.get("image_url", ""),
            }
    if info is None:
        return None
    if db is not None:
        db.cache_set(cache_key, info, _cache_ttl(db))
    return info


def load_playlist_items(list_id: str, db: Database, max_pages: int = 1) -> dict[str, Any]:
    """Load playlist items honoring the page limit, keyless first, API if enabled."""
    if not bool(db.get_setting("playlist_load", True)):
        raise quota.ApiDisabledError("playlist_load_disabled")
    max_pages = max(1, min(int(max_pages or 1), 50))
    info = fetch_playlist_basic(list_id, db)
    if info and info.get("items"):
        items = info["items"]
        total = int(info.get("total") or len(items))
        shown = min(len(items), 50 * max_pages)
        return {
            "title": info.get("title", ""),
            "items": items[:shown],
            "total": total,
            "pages_loaded": max_pages,
            "source": "keyless",
        }
    # Optional API path (only full mode + key)
    key = quota.get_api_key(db)
    if quota.api_allowed(db) and key:
        return fetch_playlist_items_api(list_id, db, max_pages=max_pages)
    raise quota.ApiRequestError("Esitusloendit ei õnnestunud laadida (võrk või piirang).")


# ---------------- Optional quota-gated YouTube Data API calls ----------------

def _api_get(endpoint: str, params: dict[str, Any], db: Database, cost: int, label: str) -> dict[str, Any]:
    quota.ensure_allowed(db, cost, label)
    key = quota.get_api_key(db)
    q = dict(params)
    q["key"] = key
    try:
        resp = requests.get(
            f"https://www.googleapis.com/youtube/v3/{endpoint}",
            params=q,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=15,
        )
    except requests.RequestException as exc:
        raise quota.ApiRequestError(f"Võrk: {exc}") from exc
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        err = data.get("error") if isinstance(data, dict) else {}
        reason = ""
        if isinstance(err, dict):
            errs = err.get("errors") or []
            if errs and isinstance(errs[0], dict):
                reason = str(errs[0].get("reason") or "")
            message = str(err.get("message") or resp.text[:200])
        else:
            message = resp.text[:200]
        if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
            quota.mark_exhausted_today(db)
            quota.record(db, cost, label)
            raise quota.QuotaError("exhausted", "quota_exceeded_text")
        if resp.status_code in (400, 403, 404):
            # Request reached Google; API quota is charged for list calls
            quota.record(db, cost, label)
        raise quota.ApiRequestError(message, status=resp.status_code, reason=reason)
    quota.record(db, cost, label)
    return data


def _parse_thumb_from_snippet(snippet: dict[str, Any]) -> str:
    thumbs = snippet.get("thumbnails") if isinstance(snippet, dict) else {}
    if not isinstance(thumbs, dict):
        return ""
    for k in ("high", "medium", "default"):
        t = thumbs.get(k)
        if isinstance(t, dict) and t.get("url"):
            return str(t["url"])
    return ""


def fetch_comments_api(video_id: str, db: Database, page_token: str = "") -> dict[str, Any]:
    params: dict[str, Any] = {
        "part": "snippet",
        "videoId": video_id,
        "maxResults": 50,
        "order": "relevance",
        "textFormat": "plainText",
    }
    if page_token:
        params["pageToken"] = page_token
    data = _api_get("commentThreads", params, db, quota.COST_COMMENT_THREADS, "commentThreads.list")
    rows: list[dict[str, Any]] = []
    for item in data.get("items") or []:
        top = ((item.get("snippet") or {}).get("topLevelComment") or {})
        sn = top.get("snippet") or {}
        cid = str(top.get("id") or "")
        if not cid:
            continue
        rows.append({
            "comment_id": cid,
            "author": str(sn.get("authorDisplayName") or ""),
            "text": str(sn.get("textDisplay") or sn.get("textOriginal") or ""),
            "like_count": int(sn.get("likeCount") or 0),
            "published_at": str(sn.get("publishedAt") or ""),
            "parent_id": "",
            "is_reply": False,
            "reply_count": int((item.get("snippet") or {}).get("totalReplyCount") or 0),
        })
    db.save_comments(video_id, rows)
    next_token = str(data.get("nextPageToken") or "")
    if page_token and next_token:
        db.cache_set(f"comments_next:{video_id}", next_token, _cache_ttl(db))
    elif not page_token:
        db.cache_set(f"comments_next:{video_id}", next_token, _cache_ttl(db))
    return {
        "items": rows,
        "next_page_token": next_token,
        "total_results": int(data.get("pageInfo", {}).get("totalResults") or 0),
    }


def fetch_replies_api(video_id: str, parent_id: str, db: Database, page_token: str = "") -> dict[str, Any]:
    params: dict[str, Any] = {
        "part": "snippet",
        "parentId": parent_id,
        "maxResults": 50,
        "textFormat": "plainText",
    }
    if page_token:
        params["pageToken"] = page_token
    data = _api_get("comments", params, db, quota.COST_COMMENTS_LIST, "comments.list")
    rows: list[dict[str, Any]] = []
    for item in data.get("items") or []:
        sn = item.get("snippet") or {}
        cid = str(item.get("id") or "")
        if not cid:
            continue
        rows.append({
            "comment_id": cid,
            "author": str(sn.get("authorDisplayName") or ""),
            "text": str(sn.get("textDisplay") or sn.get("textOriginal") or ""),
            "like_count": int(sn.get("likeCount") or 0),
            "published_at": str(sn.get("publishedAt") or ""),
            "parent_id": parent_id,
            "is_reply": True,
            "reply_count": 0,
        })
    db.save_comments(video_id, rows)
    return {
        "items": rows,
        "next_page_token": str(data.get("nextPageToken") or ""),
    }


def fetch_playlist_items_api(list_id: str, db: Database, max_pages: int = 1) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    token = ""
    pages = 0
    total = 0
    title = ""
    while pages < max_pages:
        params: dict[str, Any] = {
            "part": "snippet,contentDetails",
            "playlistId": list_id,
            "maxResults": 50,
        }
        if token:
            params["pageToken"] = token
        data = _api_get("playlistItems", params, db, quota.COST_PLAYLIST_ITEMS, "playlistItems.list")
        pages += 1
        total = int((data.get("pageInfo") or {}).get("totalResults") or total)
        for entry in data.get("items") or []:
            sn = entry.get("snippet") or {}
            cd = entry.get("contentDetails") or {}
            vid = str(cd.get("videoId") or sn.get("resourceId", {}).get("videoId") or "")
            if not vid:
                continue
            if not title and sn.get("playlistId") == list_id:
                title = ""  # title comes from playlist endpoint if needed
            items.append({
                "position": int(sn.get("position") or len(items)),
                "video_id": vid,
                "title": str(sn.get("title") or vid),
                "duration": 0,
                "thumb_url": _parse_thumb_from_snippet(sn),
                "channel_title": str(sn.get("videoOwnerChannelTitle") or ""),
            })
        token = str(data.get("nextPageToken") or "")
        if not token:
            break
    return {
        "title": title,
        "items": items,
        "total": total or len(items),
        "pages_loaded": pages,
        "source": "api",
    }


def search_related_api(video_id: str, db: Database, title: str = "") -> dict[str, Any]:
    params: dict[str, Any] = {
        "part": "snippet",
        "type": "video",
        "maxResults": 12,
        "q": title or video_id,
    }
    data = _api_get("search", params, db, quota.COST_SEARCH_LIST, "search.list")
    items: list[dict[str, Any]] = []
    for entry in data.get("items") or []:
        vid = str((entry.get("id") or {}).get("videoId") or "")
        sn = entry.get("snippet") or {}
        if not vid:
            continue
        items.append({
            "video_id": vid,
            "title": str(sn.get("title") or vid),
            "channel_title": str(sn.get("channelTitle") or ""),
            "description": str(sn.get("description") or ""),
            "thumb_url": _parse_thumb_from_snippet(sn),
            "publish_date": str(sn.get("publishedAt") or ""),
        })
    result = {"items": items}
    db.cache_set(f"related:{video_id}", result, _cache_ttl(db))
    return result


def fetch_channel_playlists_api(channel_id: str, db: Database) -> dict[str, Any]:
    params = {
        "part": "snippet,contentDetails",
        "channelId": channel_id,
        "maxResults": 25,
    }
    data = _api_get("playlists", params, db, quota.COST_PLAYLISTS_LIST, "playlists.list")
    items: list[dict[str, Any]] = []
    for entry in data.get("items") or []:
        sn = entry.get("snippet") or {}
        pl = str(entry.get("id") or "")
        if not pl:
            continue
        items.append({
            "list_id": pl,
            "title": str(sn.get("title") or pl),
            "description": str(sn.get("description") or ""),
            "thumb_url": _parse_thumb_from_snippet(sn),
            "item_count": int((entry.get("contentDetails") or {}).get("itemCount") or 0),
        })
    result = {"items": items}
    db.cache_set(f"channel_playlists:{channel_id}", result, _cache_ttl(db))
    return result


def refresh_video_stats_api(video_id: str, db: Database) -> dict[str, Any]:
    params = {"part": "snippet,statistics", "id": video_id}
    data = _api_get("videos", params, db, quota.COST_VIDEOS_LIST, "videos.list")
    items = data.get("items") or []
    if not items:
        return {}
    entry = items[0]
    sn = entry.get("snippet") or {}
    st = entry.get("statistics") or {}
    updates: dict[str, Any] = {}
    if st:
        try:
            updates["view_count"] = int(st.get("viewCount") or 0)
        except (TypeError, ValueError):
            pass
        try:
            updates["like_count"] = int(st.get("likeCount") or 0)
        except (TypeError, ValueError):
            pass
        try:
            updates["comment_count"] = int(st.get("commentCount") or 0)
        except (TypeError, ValueError):
            pass
    if sn.get("title"):
        updates["title"] = str(sn["title"])
    if sn.get("description") is not None:
        updates["description"] = str(sn.get("description") or "")
    thumb = _parse_thumb_from_snippet(sn)
    if thumb:
        updates["thumb_url"] = thumb
    return updates


# ---------------- thumbnails ----------------

def thumbnail_target(bookmark: dict[str, Any]) -> tuple[Path | None, str]:
    """Return (local_path, remote_url) for a bookmark thumbnail."""
    if bookmark.get("thumbnail_path"):
        p = Path(str(bookmark["thumbnail_path"]))
        if p.is_file():
            return p, ""
    vid = str(bookmark.get("video_id") or "")
    if vid and not is_rumble_video_id(vid):
        path = paths.thumbs_dir() / f"yt_{re.sub(r'[^A-Za-z0-9_-]', '_', vid)}.jpg"
        url = str(bookmark.get("thumb_url") or "") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        if path.is_file():
            return path, ""
        return path, url
    url = str(bookmark.get("thumb_url") or "")
    if not url:
        thumbs = bookmark.get("thumbnails") or {}
        if isinstance(thumbs, dict):
            url = _pick_thumbnail_from_dict(thumbs)
    if url:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        path = paths.thumbs_dir() / f"web_{digest}.jpg"
        if path.is_file():
            return path, ""
        return path, url
    return None, ""


def download_thumbnail(url: str, dest: Path) -> bool:
    if not url or not url.lower().startswith(("http://", "https://")):
        return False
    if paths.offline_mode():
        return False
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12, stream=True)
        if resp.status_code != 200:
            return False
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if ctype and not ctype.startswith("image/"):
            return False
        data = bytearray()
        for chunk in resp.iter_content(16384):
            if chunk:
                data.extend(chunk)
            if len(data) > 6 * 1024 * 1024:
                return False
        if len(data) < 100:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(bytes(data))
        tmp.replace(dest)
        return True
    except Exception:  # noqa: BLE001
        return False


def guess_title(desc: dict[str, Any], url: str) -> str:
    vid = str(desc.get("video_id") or "")
    if desc.get("kind") == "video" and vid:
        if is_rumble_video_id(vid):
            return f"Rumble video {vid[3:]}"
        return f"YouTube video {vid}"
    if desc.get("kind") == "playlist" and desc.get("list_id"):
        return f"YouTube playlist {desc['list_id']}"
    host = desc.get("host") or ""
    return host or url


def enrich_bookmark_data(bookmark: dict[str, Any], db: Database, fetch_meta: bool = True) -> dict[str, Any]:
    """Fetch keyless metadata for a bookmark and return update fields."""
    if not fetch_meta:
        return {}
    kind = bookmark.get("kind")
    updates: dict[str, Any] = {}
    url = str(bookmark.get("url") or "")
    if kind == "video" and is_rumble_video_id(str(bookmark.get("video_id") or "")):
        info = fetch_rumble_metadata(url, db)
        if info:
            for key in ("title", "channel_title", "description", "duration", "thumb_url", "publish_date"):
                value = info.get(key)
                if value not in (None, "", 0):
                    updates[key] = value
            thumb = info.get("thumb_url")
            if thumb:
                updates["thumbnails"] = {"images": [thumb]}
            updates["length_raw"] = ""
    elif kind == "video" and bookmark.get("video_id"):
        info = resolve_video_info(str(bookmark["video_id"]), db)
        if info:
            updates.update({
                k: info.get(k) for k in (
                    "title", "channel_title", "channel_id", "description", "duration",
                    "view_count", "keywords", "thumb_url", "publish_date", "privacy_status",
                ) if info.get(k) not in (None, "")
            })
            thumb = info.get("thumb_url")
            if thumb:
                updates["thumbnails"] = {"high": {"url": thumb}}
            updates["length_raw"] = ""
    elif kind == "playlist" and bookmark.get("list_id"):
        info = fetch_playlist_basic(str(bookmark["list_id"]), db)
        if info:
            if info.get("title"):
                updates["title"] = info["title"]
            if info.get("description"):
                updates["description"] = info["description"]
            if info.get("total"):
                updates["list_items_count"] = int(info["total"])
            if info.get("thumb_url"):
                updates["thumb_url"] = info["thumb_url"]
    else:
        info = fetch_web_metadata(str(bookmark.get("url") or ""), db)
        if info:
            if info.get("title"):
                updates["title"] = info["title"]
            if info.get("description"):
                updates["description"] = info["description"]
            if info.get("image_url"):
                updates["thumb_url"] = info["image_url"]
                updates["thumbnails"] = {"images": [info["image_url"]]}
    return updates


def link_check_status(url: str) -> tuple[str, str]:
    """Return (status 'ok'|'broken', detail). Keyless/offline-safe check."""
    if not url:
        return "broken", ""
    if paths.offline_mode():
        return "", "offline"
    desc = detect_url(url)
    if desc["is_youtube"] and desc["kind"] == "video" and desc["video_id"]:
        try:
            r = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={desc['video_id']}", "format": "json"},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            return ("ok" if r.status_code == 200 else "broken"), f"oembed {r.status_code}"
        except Exception:  # noqa: BLE001
            return "", "network"
    try:
        r = requests.head(url, headers={"User-Agent": USER_AGENT}, timeout=10, allow_redirects=True)
        if r.status_code in (405, 403):
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10, stream=True)
            r.close()
        if r.status_code >= 400:
            return "broken", f"http {r.status_code}"
        return "ok", f"http {r.status_code}"
    except Exception:  # noqa: BLE001
        return "", "network"
