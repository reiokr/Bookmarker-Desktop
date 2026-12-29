"""Unit tests for Bookmarker Desktop core (no Qt, no network)."""
from __future__ import annotations

import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["BOOKMARKER_OFFLINE"] = "1"
os.environ["BOOKMARKER_NO_ENV_KEY"] = "1"

from bookmarker_desktop import desktop_integration, i18n, metadata, paths, quota, theme  # noqa: E402
from bookmarker_desktop.db import Database, DatabaseWriteBuffer, apply_buffered_writes  # noqa: E402
from bookmarker_desktop.importer import (  # noqa: E402
    export_browser_html,
    import_browser_html,
    import_legacy_dump,
    parse_pg_dump,
    pg_unescape,
)
from bookmarker_desktop.urls import (  # noqa: E402
    detect_url,
    extract_urls,
    external_service,
    format_duration,
    parse_chapters,
    parse_duration_param,
    parse_iso_duration,
    parse_timestamp,
)


class TempHomeMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="bmtest_")
        self._old_home = os.environ.get("BOOKMARKER_HOME")
        self._old_offline = os.environ.get("BOOKMARKER_OFFLINE")
        os.environ["BOOKMARKER_HOME"] = self._tmp.name
        os.environ["BOOKMARKER_OFFLINE"] = "1"
        self.db = Database()

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("BOOKMARKER_HOME", None)
        else:
            os.environ["BOOKMARKER_HOME"] = self._old_home
        if self._old_offline is None:
            os.environ.pop("BOOKMARKER_OFFLINE", None)
        else:
            os.environ["BOOKMARKER_OFFLINE"] = self._old_offline
        self._tmp.cleanup()


class UrlTests(unittest.TestCase):
    def test_extract_urls(self):
        text = "Vaata https://www.youtube.com/watch?v=abcDEF12345 ja https://example.com/a?b=1. Ning youtu.be/abcDEF123 !"
        urls = extract_urls(text)
        self.assertEqual(len(urls), 3)
        self.assertEqual(urls[0], "https://www.youtube.com/watch?v=abcDEF12345")
        self.assertEqual(urls[1], "https://example.com/a?b=1")
        self.assertTrue(urls[2].startswith("https://youtu.be/abcDEF123"))
        self.assertEqual(extract_urls(""), [])
        self.assertEqual(extract_urls("ilma lingita tekst"), [])

    def test_detect_youtube_video(self):
        d = detect_url("https://www.youtube.com/watch?v=abcDEF12345&list=PL123&t=1m30s")
        self.assertEqual(d["kind"], "video")
        self.assertEqual(d["video_id"], "abcDEF12345")
        self.assertEqual(d["list_id"], "PL123")
        self.assertEqual(d["start_seconds"], 90)
        self.assertTrue(d["is_youtube"])

    def test_detect_short_and_shorts(self):
        self.assertEqual(detect_url("https://youtu.be/abcDEF123?t=42")["video_id"], "abcDEF123")
        self.assertEqual(detect_url("https://youtu.be/abcDEF123?t=42")["start_seconds"], 42)
        self.assertEqual(detect_url("https://www.youtube.com/shorts/ZZZ12345678")["kind"], "video")
        self.assertEqual(detect_url("https://www.youtube.com/embed/ZZZ12345678")["video_id"], "ZZZ12345678")

    def test_detect_playlist_and_link(self):
        pl = detect_url("https://www.youtube.com/playlist?list=PLabcdef")
        self.assertEqual(pl["kind"], "playlist")
        self.assertEqual(pl["list_id"], "PLabcdef")
        self.assertFalse(pl["video_id"])
        link = detect_url("https://example.com/article/1")
        self.assertEqual(link["kind"], "link")
        media = detect_url("https://example.com/video.mp4")
        self.assertEqual(media["kind"], "media")
        channel = detect_url("https://www.youtube.com/channel/UC1234567890")
        self.assertEqual(channel["kind"], "link")
        self.assertEqual(channel["channel_id"], "UC1234567890")

    def test_detect_rumble_video(self):
        d = detect_url("https://rumble.com/v7j6jqi-my-first-video.html?start=30")
        self.assertEqual(d["kind"], "video")
        self.assertEqual(d["video_id"], "rm:v7j6jqi")
        self.assertTrue(d["is_rumble"])
        self.assertFalse(d["is_youtube"])
        self.assertEqual(d["start_seconds"], 30)
        embed = detect_url("https://rumble.com/embed/v7hzrwm/")
        self.assertEqual(embed["kind"], "video")
        self.assertEqual(embed["video_id"], "rm:v7hzrwm")
        self.assertTrue(embed["is_rumble"])
        # Short video URLs are recognized too.
        short = detect_url("https://rumble.com/v7j6jqi")
        self.assertEqual(short["kind"], "video")
        self.assertEqual(short["video_id"], "rm:v7j6jqi")
        # Channel pages and the browse page stay normal links.
        self.assertEqual(detect_url("https://rumble.com/c/StillWatersMusic")["kind"], "link")
        self.assertEqual(detect_url("https://rumble.com/videos")["kind"], "link")
        self.assertEqual(external_service("https://youtu.be/abcDEF12345"), "youtube")
        self.assertEqual(external_service("https://rumble.com/v7j6jqi"), "rumble")
        self.assertEqual(external_service("", "rm:v7j6jqi"), "rumble")
        self.assertEqual(external_service("https://example.com/page"), "external")

    def test_durations(self):
        self.assertEqual(parse_iso_duration("PT47M5S"), 47 * 60 + 5)
        self.assertEqual(parse_iso_duration("P1DT18H58M12S"), 86400 + 18 * 3600 + 58 * 60 + 12)
        self.assertEqual(parse_iso_duration("PT7M46S"), 466)
        self.assertEqual(parse_iso_duration(""), 0)
        self.assertEqual(format_duration(0), "0:00")
        self.assertEqual(format_duration(59), "0:59")
        self.assertEqual(format_duration(61), "1:01")
        self.assertEqual(format_duration(3661), "1:01:01")
        self.assertEqual(format_duration(3600, long=True), "1h")
        self.assertEqual(format_duration(3660, long=True), "1h 1m")
        self.assertEqual(parse_duration_param("150"), 150)
        self.assertEqual(parse_duration_param("2m30s"), 150)
        self.assertEqual(parse_duration_param("1h2m3s"), 3723)

    def test_timestamps_and_chapters(self):
        self.assertEqual(parse_timestamp("83"), 83)
        self.assertEqual(parse_timestamp("1:23"), 83)
        self.assertEqual(parse_timestamp("1:02:03"), 3723)
        self.assertIsNone(parse_timestamp("abc"))
        self.assertIsNone(parse_timestamp(""))
        desc = "Sissejuhatus\n0:00 Intro\n1:23 - Põhiosa\n12:34: Hea koht\n0:00 Intro\nveidi juttu\n99:99 invalid"
        chapters = parse_chapters(desc)
        self.assertEqual([c["seconds"] for c in chapters], [0, 83, 754])
        self.assertEqual(chapters[0]["label"], "Intro")
        self.assertEqual(chapters[1]["label"], "Põhiosa")
        self.assertEqual(chapters[2]["label"], "Hea koht")
        self.assertEqual(parse_chapters(""), [])


class DbAndImportTests(TempHomeMixin, unittest.TestCase):
    def test_pg_unescape_and_parse(self):
        self.assertEqual(pg_unescape("rida\\nrida\\t2\\\\"), "rida\nrida\t2\\")
        self.assertEqual(pg_unescape(r"\N"), "")
        dump = paths.legacy_dump_path()
        if dump.is_file():
            tables = parse_pg_dump(dump)
            self.assertEqual(len(tables["api_bm"]), 59)
            self.assertEqual(len(tables["api_bml"]), 1)
            self.assertEqual(len(tables["api_customuser"]), 1)

    def test_legacy_import_full(self):
        dump = paths.legacy_dump_path()
        if not dump.is_file():
            self.skipTest("legacy dump not present")
        res = import_legacy_dump(self.db, dump)
        self.assertTrue(res["ok"])
        self.assertEqual(res["added"], 60)
        self.assertEqual(res["skipped"], 0)
        self.assertEqual(self.db.count_bookmarks(), 60)
        cats = self.db.get_categories()
        self.assertIn("HFY", cats)
        self.assertIn("Video Editing", cats)
        self.assertEqual(len(cats), 16)
        self.assertEqual(self.db.get_setting("theme"), "ocean")
        self.assertEqual(self.db.get_setting("language"), "et")
        bm = self.db.get_bookmark_by_url(
            "https://www.youtube.com/watch?v=DemoVid0001"
        )
        self.assertIsNotNone(bm)
        found = self.db.find_by_video_id("DemoVid0001")
        self.assertIsNotNone(found)
        self.assertEqual(found["kind"], "video")
        self.assertEqual(found["category"], "Games")
        self.assertGreater(found["duration"], 0)
        self.assertGreater(found["view_count"], 0)
        self.assertGreater(found["start_at"], 1000)  # saved playback position from legacy data
        # idempotent
        res2 = import_legacy_dump(self.db, dump)
        self.assertEqual(res2["added"], 0)
        self.assertEqual(res2["skipped"], 60)
        self.assertEqual(self.db.count_bookmarks(), 60)

    def test_add_update_delete_and_dedupe(self):
        bid, created = self.db.add_bookmark({"kind": "video", "url": "https://youtu.be/abcDEF123", "title": "T", "video_id": "abcDEF123", "tags": ["a"], "keywords": ["k"]})
        self.assertTrue(created)
        bid2, created2 = self.db.add_bookmark({"kind": "video", "url": "https://youtu.be/abcDEF123", "title": "T2"})
        self.assertFalse(created2)
        self.assertEqual(bid, bid2)
        b = self.db.get_bookmark(bid)
        self.assertEqual(b["tags"], ["a"])
        self.assertEqual(b["keywords"], ["k"])
        self.db.update_bookmark(bid, favorite=1, start_at=12.5, notes="märkus", tags=["x", "y"])
        self.db.update_bookmark(
            bid,
            unavailable_reason="It was removed following a copyright removal request",
            availability_checked_at="2026-12-23T10:00:00+00:00",
        )
        b = self.db.get_bookmark(bid)
        self.assertEqual(b["favorite"], 1)
        self.assertEqual(b["start_at"], 12.5)
        self.assertEqual(b["notes"], "märkus")
        self.assertIn("copyright removal", b["unavailable_reason"])
        self.assertEqual(b["availability_checked_at"], "2026-12-23T10:00:00+00:00")
        self.assertEqual(self.db.get_tags(), ["x", "y"])
        self.db.add_timestamp(bid, 65, "koht")
        self.assertEqual(len(self.db.timestamps(bid)), 1)
        ts_id = self.db.timestamps(bid)[0]["id"]
        self.db.delete_timestamp(ts_id)
        self.assertEqual(self.db.timestamps(bid), [])
        self.db.delete_bookmark(bid)
        self.assertIsNone(self.db.get_bookmark(bid))

    def test_categories_tags_playlist_comments_cache(self):
        self.db.add_category("Uus")
        self.assertIn("Uus", self.db.get_categories())
        bid_cat, _ = self.db.add_bookmark({"url": "https://a.ee", "category": "Uus"})
        self.assertEqual(self.db.rename_category("Uus", "Ümber"), 1)
        self.assertEqual(self.db.get_bookmark(bid_cat)["category"], "Ümber")
        # A category with content cannot be deleted directly; move/empty it first.
        self.assertFalse(self.db.remove_category("Ümber"))
        self.assertEqual(self.db.get_bookmark(bid_cat)["category"], "Ümber")
        self.assertEqual(self.db.rename_category("Ümber", "Ziel"), 1)
        self.assertEqual(self.db.get_bookmark(bid_cat)["category"], "Ziel")
        self.db.update_bookmark(bid_cat, category="")
        self.assertTrue(self.db.remove_category("Ziel"))
        self.assertNotIn("Ziel", self.db.get_categories())
        self.db.add_category("Tühi")
        self.assertTrue(self.db.remove_category("Tühi"))
        self.assertNotIn("Tühi", self.db.get_categories())

        bid1, _ = self.db.add_bookmark({"url": "https://b.ee/1", "video_id": "v1", "list_id": "L1", "list_index": 2})
        bid2, _ = self.db.add_bookmark({"url": "https://b.ee/2", "video_id": "v2", "list_id": "L1", "list_index": 1})
        sib = self.db.playlist_siblings("L1")
        self.assertEqual([s["video_id"] for s in sib], ["v2", "v1"])
        self.db.replace_playlist_items(bid1, [{"video_id": "v2", "title": "Teine", "duration": 30}])
        self.assertEqual(len(self.db.playlist_items(bid1)), 1)

        self.db.save_comments("vid", [
            {"comment_id": "c1", "author": "A", "text": "Tere", "like_count": 5, "reply_count": 1},
            {"comment_id": "c2", "author": "B", "text": "Vastus", "parent_id": "c1", "is_reply": True},
        ])
        self.assertEqual(len(self.db.get_comments("vid")), 1)
        self.assertEqual(len(self.db.get_comments("vid", parent_id="c1", replies=True)), 1)

        self.db.cache_set("k1", {"a": 1}, ttl_sec=3600)
        self.assertEqual(self.db.cache_get("k1"), {"a": 1})
        self.db.cache_set("k2", {"a": 2}, ttl_sec=-5)
        self.assertIsNone(self.db.cache_get("k2"))
        self.db.cache_set("k3", [1, 2], ttl_sec=None)
        self.assertEqual(self.db.cache_get("k3"), [1, 2])
        self.db.clear_cache(remove_thumbs=False)
        self.assertIsNone(self.db.cache_get("k3"))

    def test_backup_roundtrip(self):
        bid, _ = self.db.add_bookmark({"url": "https://c.ee", "title": "C", "tags": ["z"], "notes": "n"})
        self.db.add_timestamp(bid, 42, "siin")
        self.db.set_setting("theme", "violet")
        payload = self.db.export_backup()
        self.assertEqual(len(payload["bookmarks"]), 1)
        self.assertNotIn("youtube_api_key", payload["settings"])
        data = json.loads(json.dumps(payload))
        # fresh db
        tmp2 = tempfile.TemporaryDirectory(prefix="bmbackup_")
        try:
            db2 = Database(Path(tmp2.name) / "b.db")
            res = db2.import_backup(data)
            self.assertEqual(res["added"], 1)
            b2 = db2.get_bookmark_by_url("https://c.ee")
            self.assertEqual(b2["tags"], ["z"])
            self.assertEqual(b2["notes"], "n")
            self.assertEqual(len(db2.timestamps(b2["id"])), 1)
            res2 = db2.import_backup(data)
            self.assertEqual(res2["added"], 0)
            self.assertEqual(res2["skipped"], 1)
            self.assertEqual(db2.get_setting("theme"), "violet")
        finally:
            tmp2.cleanup()

    def test_database_write_buffer_defers_writes_until_apply(self):
        self.db.set_setting("theme", "system")
        buf = DatabaseWriteBuffer(self.db)
        buf.set_setting("theme", "violet")
        self.assertEqual(buf.get_setting("theme"), "violet")
        self.assertEqual(self.db.get_setting("theme"), "system")
        buf.cache_set("buffer-key", {"a": 1}, ttl_sec=3600)
        self.assertEqual(buf.cache_get("buffer-key"), {"a": 1})
        self.assertIsNone(self.db.cache_get("buffer-key"))
        base_units = self.db.today_quota()["units"]
        buf.add_quota(100, "search.list")
        self.assertEqual(buf.today_quota()["units"], base_units + 100)
        self.assertEqual(self.db.today_quota()["units"], base_units)
        buf.save_comments("vid", [{"comment_id": "c1", "author": "A", "text": "Tere"}])
        self.assertEqual(self.db.get_comments("vid"), [])
        apply_buffered_writes(self.db, buf.ops)
        self.assertEqual(self.db.get_setting("theme"), "violet")
        self.assertEqual(self.db.cache_get("buffer-key"), {"a": 1})
        self.assertEqual(self.db.today_quota()["units"], base_units + 100)
        self.assertEqual(len(self.db.get_comments("vid")), 1)

    def test_backup_import_is_atomic(self):
        self.db.set_setting("theme", "ocean")
        bad_payload = {
            "bookmarks": [
                {"url": "https://ok.ee", "title": "OK"},
                {"url": "https://bad.ee", "title": "Bad", "tags": [object()]},
            ],
            "settings": {"theme": "violet"},
        }
        with self.assertRaises(Exception):
            self.db.import_backup(bad_payload)
        self.assertIsNone(self.db.get_bookmark_by_url("https://ok.ee"))
        self.assertEqual(self.db.get_setting("theme"), "ocean")

    def test_browser_html_import_export(self):
        html = Path(self._tmp.name) / "bookmarks.html"
        html.write_text(
            '<!DOCTYPE NETSCAPE-Bookmark-file-1>\n'
            '<DL><p>\n'
            '  <DT><H3>Minu kaust</H3>\n'
            '  <DL><p>\n'
            '    <DT><A HREF="https://www.youtube.com/watch?v=abcDEF12345" ADD_DATE="1700000000">Videolink</A>\n'
            '    <DT><A HREF="https://example.com/artikkel" ADD_DATE="1700000100">Artikkel</A>\n'
            '    <DT><A HREF="javascript:alert(1)">Halvasti</A>\n'
            '  </DL><p>\n'
            '</DL><p>\n',
            encoding="utf-8",
        )
        res = import_browser_html(self.db, html)
        self.assertTrue(res["ok"])
        self.assertEqual(res["added"], 2)
        self.assertEqual(res["skipped"], 0)
        books = {b["url"]: b for b in self.db.list_bookmarks()}
        yt = books["https://www.youtube.com/watch?v=abcDEF12345"]
        self.assertEqual(yt["kind"], "video")
        self.assertEqual(yt["video_id"], "abcDEF12345")
        self.assertEqual(yt["category"], "Minu kaust")
        self.assertEqual(yt["source"], "browser")
        self.assertEqual(books["https://example.com/artikkel"]["kind"], "link")
        # export
        out = Path(self._tmp.name) / "out.html"
        n = export_browser_html(self.db, out)
        self.assertEqual(n, 2)
        text = out.read_text(encoding="utf-8")
        self.assertIn("NETSCAPE-Bookmark-file-1", text)
        self.assertIn("https://example.com/artikkel", text)


class QuotaAndMetadataTests(TempHomeMixin, unittest.TestCase):
    def test_quota_gating_and_limits(self):
        # default save mode blocks API
        self.assertFalse(quota.api_allowed(self.db))
        self.assertEqual(quota.get_api_key(self.db), "")
        with self.assertRaises(quota.QuotaError) as ctx:
            quota.ensure_allowed(self.db, 1, "test")
        self.assertEqual(ctx.exception.code, "mode")
        # full mode without key -> key error
        self.db.set_setting("yt_mode", "full")
        with self.assertRaises(quota.QuotaError) as ctx:
            quota.ensure_allowed(self.db, 1, "test")
        self.assertEqual(ctx.exception.code, "key")
        # with key all good until limit
        self.db.set_setting("youtube_api_key", "TESTKEY")
        self.db.set_setting("daily_limit", 50)
        quota.record(self.db, 40, "commentThreads.list")
        quota.ensure_allowed(self.db, 10, "test")
        with self.assertRaises(quota.QuotaError) as ctx:
            quota.ensure_allowed(self.db, 11, "test")
        self.assertEqual(ctx.exception.code, "limit")
        quota.record(self.db, 5, "videos.list")
        st = quota.status(self.db)
        self.assertEqual(st["units"], 45)
        self.assertEqual(st["breakdown"]["commentThreads.list"], 40)
        self.assertEqual(st["breakdown"]["videos.list"], 5)
        quota.mark_exhausted_today(self.db)
        with self.assertRaises(quota.QuotaError) as ctx:
            quota.ensure_allowed(self.db, 1, "test")
        self.assertEqual(ctx.exception.code, "exhausted")

    def test_comment_related_channel_allowed(self):
        ok, reason = quota.comments_allowed(self.db)
        self.assertFalse(ok)
        self.assertEqual(reason, "comments_requires_key")
        self.db.set_setting("yt_mode", "full")
        self.db.set_setting("youtube_api_key", "KEY")
        ok, _ = quota.comments_allowed(self.db)
        self.assertTrue(ok)
        ok, reason = quota.related_allowed(self.db)
        self.assertFalse(ok)
        self.assertEqual(reason, "related_off_hint")
        self.db.set_setting("related_videos", True)
        ok, _ = quota.related_allowed(self.db)
        self.assertTrue(ok)
        ok, reason = quota.channel_playlists_allowed(self.db)
        self.assertFalse(ok)
        self.assertEqual(reason, "channel_playlists_disabled")
        self.db.set_setting("channel_playlists", True)
        ok, _ = quota.channel_playlists_allowed(self.db)
        self.assertTrue(ok)

    def test_pick_progressive_format(self):
        data = {
            "streamingData": {
                "formats": [
                    {"url": "https://x.googlevideo.com/a", "mimeType": 'video/mp4; codecs="avc1.42001E, mp4a.40.2"', "height": 360, "itag": 18},
                ],
                "adaptiveFormats": [
                    {"url": "https://x.googlevideo.com/b", "mimeType": 'video/mp4; codecs="avc1.640028"', "height": 1080, "itag": 137},
                    {"url": "https://x.googlevideo.com/c", "mimeType": 'video/mp4; codecs="avc1.64001F, mp4a.40.2"', "height": 720, "itag": 136},
                    {"url": "javascript:bad", "mimeType": 'video/mp4; codecs="avc1, mp4a"', "height": 1080},
                ],
            }
        }
        fmt = metadata._pick_progressive_format(data)
        self.assertIsNotNone(fmt)
        self.assertEqual(fmt["itag"], 136)
        self.assertIsNone(metadata._pick_progressive_format({"streamingData": {"formats": []}}))

    def test_probe_stream_url_full_partial_and_unusable(self):
        from unittest import mock

        class FakeResp:
            def __init__(self, status=206, chunk=b"x"):
                self.status_code = status
                self._chunk = chunk
                self.closed = False
                self.headers = {}

            def iter_content(self, n):
                if self._chunk:
                    yield self._chunk

            def close(self):
                self.closed = True

        url = "https://rr1---sn-x.googlevideo.com/videoplayback?itag=298&rqh=1&sig=v"
        calls = []

        def fake_get(u, headers=None, timeout=None, stream=False):
            calls.append((u, (headers or {}).get("Range")))
            return FakeResp(206)

        with mock.patch.object(metadata.requests, "get", side_effect=fake_get):
            # contentLength 100000 -> the tail of the file is probed first and works
            self.assertEqual(metadata._probe_stream_url(url, 100000), "full")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], "bytes=98976-99999")

        # tail rejected (truncated rqh=1 URL), head works -> partial
        def fake_partial(u, headers=None, timeout=None, stream=False):
            rng = (headers or {}).get("Range") or ""
            return FakeResp(206 if rng == "bytes=0-1023" else 403)

        with mock.patch.object(metadata.requests, "get", side_effect=fake_partial):
            self.assertEqual(metadata._probe_stream_url(url, 100000), "partial")

        # neither end works -> empty
        def fake_dead(u, headers=None, timeout=None, stream=False):
            return FakeResp(403, b"")

        with mock.patch.object(metadata.requests, "get", side_effect=fake_dead):
            self.assertEqual(metadata._probe_stream_url(url, 100000), "")

    def test_resolve_stream_adaptive_video_plus_original_audio(self):
        from unittest import mock

        base = "https://rr1---sn-x.googlevideo.com/videoplayback?itag=298&rqh=1&sig=v"
        audio_ok = "https://rr1---sn-x.googlevideo.com/videoplayback?itag=140&rqh=1&sig=a"
        data = {
            "playabilityStatus": {"status": "OK"},
            "videoDetails": {"title": "Testvideo"},
            "streamingData": {
                "formats": [],
                "adaptiveFormats": [
                    {"url": base, "mimeType": 'video/mp4; codecs="avc1.640020"', "height": 720, "itag": 298, "bitrate": 3800000, "contentLength": "100000"},
                    {"url": "https://x.googlevideo.com/av1", "mimeType": 'video/mp4; codecs="av01.0.08M.08"', "height": 1080, "itag": 398, "bitrate": 3000000, "contentLength": "90000"},
                    {"url": "https://x.googlevideo.com/webm", "mimeType": 'video/webm; codecs="vp09"', "height": 1080, "itag": 303, "bitrate": 6000000, "contentLength": "90000"},
                    {"url": "https://x.googlevideo.com/ar", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "itag": 140, "bitrate": 132000, "contentLength": "50000", "audioTrack": {"audioIsDefault": False, "isAutoDubbed": True}},
                    {"url": audio_ok, "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "itag": 140, "bitrate": 132000, "contentLength": "50000", "audioTrack": {"audioIsDefault": True, "isAutoDubbed": False}},
                    {"url": "https://x.googlevideo.com/opus", "mimeType": 'audio/webm; codecs="opus"', "itag": 251, "bitrate": 168000, "contentLength": "50000", "audioTrack": {"audioIsDefault": True}},
                ],
            },
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=data
        ) as innertube, mock.patch.object(metadata, "_probe_stream_url", return_value="full"):
            res = metadata.resolve_stream("vid12345678")
        self.assertEqual(innertube.call_count, 1)
        self.assertIsNotNone(res)
        self.assertEqual(res["client"], "IOS_PRODUCER")
        self.assertEqual(res["itag"], 298)
        self.assertEqual(res["audio_itag"], 140)
        self.assertEqual(res["height"], 720)
        self.assertEqual(res["url"], base)
        self.assertEqual(res["audio_url"], audio_ok)
        self.assertEqual(res["content_length"], 100000)
        self.assertEqual(res["audio_content_length"], 50000)
        self.assertNotIn("range=", res["url"])
        self.assertNotIn("range=", res["audio_url"])

    def test_resolve_stream_prefers_complete_stream_over_truncated(self):
        from unittest import mock

        def player_data(tag: str) -> dict:
            return {
                "playabilityStatus": {"status": "OK"},
                "videoDetails": {"title": "Fallback"},
                "streamingData": {
                    "formats": [],
                    "adaptiveFormats": [
                        {"url": f"https://rr1---sn-x.googlevideo.com/v?c={tag}", "mimeType": 'video/mp4; codecs="avc1.640020"', "height": 720, "itag": 298, "contentLength": "100000"},
                        {"url": f"https://rr1---sn-x.googlevideo.com/a?c={tag}", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "itag": 140, "contentLength": "50000"},
                    ],
                },
            }

        def fake_innertube(endpoint, payload, client, timeout=12.0):
            tag = client["clientName"].lower()
            return player_data(tag)

        def fake_probe(url, content_length=0, timeout=6.0):
            return "partial" if "c=ios_producer" in url else "full"

        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", side_effect=fake_innertube
        ) as innertube, mock.patch.object(metadata, "_probe_stream_url", side_effect=fake_probe):
            res = metadata.resolve_stream("vid12345678")
        self.assertIsNotNone(res)
        self.assertEqual(res["client"], "VISIONOS")
        self.assertIn("c=visionos", res["url"])
        self.assertEqual(innertube.call_count, 2)

        # if every client is restricted, the first head-readable stream is still returned
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", side_effect=fake_innertube
        ), mock.patch.object(metadata, "_probe_stream_url", return_value="partial"):
            res2 = metadata.resolve_stream("vid12345678")
        self.assertIsNotNone(res2)
        self.assertEqual(res2["client"], "IOS_PRODUCER")

    def test_resolve_stream_reports_youtube_playability_message(self):
        from unittest import mock

        removed = {
            "playabilityStatus": {
                "status": "ERROR",
                "reason": "Video unavailable",
                "errorScreen": {
                    "playerErrorMessageRenderer": {
                        "reason": {"simpleText": "Video unavailable"},
                        "subreason": {"runs": [{
                            "text": "This video is no longer available due to a copyright claim by MarkScan Enforcement."
                        }]},
                    }
                },
            }
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=removed
        ):
            res = metadata.resolve_stream_result("abcDEF12345")
        self.assertFalse(res["ok"])
        err = res["error"]
        self.assertEqual(err["status"], "ERROR")
        self.assertEqual(err["reason"], "Video unavailable")
        self.assertIn("MarkScan Enforcement", err["subreason"])
        self.assertIn("MarkScan Enforcement", err["text"])
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=removed
        ):
            self.assertIsNone(metadata.resolve_stream("abcDEF12345"))

        private = {
            "playabilityStatus": {
                "status": "LOGIN_REQUIRED",
                "reason": "This video is private",
                "messages": ["Sign in to confirm your age"],
            }
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=private
        ):
            res2 = metadata.resolve_stream_result("abcDEF12345")
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error"]["status"], "LOGIN_REQUIRED")
        self.assertIn("This video is private", res2["error"]["text"])
        self.assertIn("Sign in to confirm your age", res2["error"]["text"])

        # No response from any client (network failure) stays a generic failure.
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", side_effect=RuntimeError("network down")
        ):
            res3 = metadata.resolve_stream_result("abcDEF12345")
        self.assertFalse(res3["ok"])
        self.assertIsNone(res3["error"])

    def test_check_video_playability_reports_reason_and_network(self):
        from unittest import mock

        removed = {
            "playabilityStatus": {
                "status": "ERROR",
                "reason": "It was removed following a copyright removal request by MarkScan Enforcement",
            }
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=removed
        ) as innertube:
            err = metadata.check_video_playability("t9K60Sr214M")
        self.assertEqual(innertube.call_count, 1)
        self.assertIsInstance(err, dict)
        self.assertIn("MarkScan Enforcement", err["text"])

        ok = {"playabilityStatus": {"status": "OK"}}
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=ok
        ):
            self.assertIsNone(metadata.check_video_playability("dQw4w9WgXcQ"))

        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", side_effect=RuntimeError("network down")
        ):
            res = metadata.check_video_playability("dQw4w9WgXcQ")
        self.assertEqual(res["status"], "network")

    def test_check_url_availability(self):
        from unittest import mock

        class FakeResp:
            def __init__(self, status, body=b"", headers=None):
                self.status_code = status
                self._body = body
                self.headers = headers or {"Content-Type": "text/html"}
                self.encoding = "utf-8"

            def iter_content(self, chunk_size=16384):
                yield self._body

            def close(self):
                pass

        html = b"<!doctype html><html><head><title>410 Video not found</title></head></html>"
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", return_value=FakeResp(410, html)
        ):
            res = metadata.check_url_availability("https://rumble.com/v6pzn1c-test.html")
        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "410")
        self.assertIn("Video not found", res["text"])

        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", return_value=FakeResp(200, b"ok")
        ):
            self.assertIsNone(metadata.check_url_availability("https://example.com/"))

        # Anti-bot/server statuses are not treated as permanently removed.
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", return_value=FakeResp(403, b"")
        ):
            res403 = metadata.check_url_availability("https://example.com/blocked")
        self.assertEqual(res403["status"], "network")
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=RuntimeError("down")
        ):
            resnet = metadata.check_url_availability("https://example.com/")
        self.assertEqual(resnet["status"], "network")

    def test_resolve_stream_keeps_muxed_format(self):
        from unittest import mock

        url = "https://x.googlevideo.com/videoplayback?itag=18"
        data = {
            "playabilityStatus": {"status": "OK"},
            "videoDetails": {"title": "Muxed"},
            "streamingData": {
                "formats": [
                    {"url": url, "mimeType": 'video/mp4; codecs="avc1.42001E, mp4a.40.2"', "height": 360, "itag": 18},
                ],
            },
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=data
        ), mock.patch.object(metadata, "_probe_stream_url", return_value="full"):
            res = metadata.resolve_stream("vid12345678")
        self.assertIsNotNone(res)
        self.assertEqual(res["itag"], 18)
        self.assertNotIn("audio_url", res)

    def test_daily_limit_zero_is_preserved(self):
        self.db.set_setting("daily_limit", 0)
        self.assertEqual(quota.status(self.db)["limit"], 0)
        self.db.set_setting("daily_limit", 1234)
        self.assertEqual(quota.status(self.db)["limit"], 1234)

    def test_parse_timedtext_and_fetch_youtube_captions(self):
        from unittest import mock

        xml = (
            '<?xml version="1.0" encoding="utf-8" ?><timedtext format="3"><body>'
            '<p t="320" d="14260">[Music]</p>'
            '<p t="18790" w="1" a="1"></p>'
            '<p t="18800" d="7160"><s ac="0">We&#39;re</s><s t="239" ac="0"> no</s>'
            '<s t="559" ac="0"> strangers</s></p>'
            '</body></timedtext>'
        )
        cues = metadata.parse_timedtext_xml(xml)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0], (320, 14580, "[Music]"))
        self.assertEqual(cues[1][0], 18800)
        self.assertEqual(cues[1][1], 18800 + 7160)
        self.assertEqual(cues[1][2], "We're no strangers")
        # Double-encoded entities from auto-generated tracks (e.g. &amp;#39;).
        dbl = '<transcript><text start="1.5" dur="2.0">He didn&amp;#39;t wake up.</text></transcript>'
        self.assertEqual(metadata.parse_timedtext_xml(dbl), [(1500, 3500, "He didn't wake up.")])
        self.assertEqual(metadata.parse_timedtext_xml("not xml"), [])

        tracks_data = {
            "playabilityStatus": {"status": "OK"},
            "captions": {
                "playerCaptionsTracklistRenderer": {
                    "captionTracks": [
                        {"languageCode": "en", "kind": "asr",
                         "name": {"runs": [{"text": "English (auto-generated)"}]},
                         "baseUrl": "https://www.youtube.com/api/timedtext?track=asr"},
                        {"languageCode": "en", "name": {"simpleText": "English"},
                         "baseUrl": "https://www.youtube.com/api/timedtext?track=en"},
                        {"languageCode": "et", "name": {"runs": [{"text": "Eesti"}]},
                         "baseUrl": "https://www.youtube.com/api/timedtext?track=et"},
                    ]
                }
            },
        }

        class FakeResp:
            status_code = 200
            headers = {"Content-Type": "text/xml"}

            def __init__(self, text):
                self.text = text

            def close(self):
                pass

        def fake_get(url, headers=None, timeout=None, **kwargs):
            if "track=et" in url:
                return FakeResp(
                    '<timedtext format="3"><body><p t="0" d="900">Tere</p></body></timedtext>'
                )
            if "track=en" in url:
                return FakeResp(
                    '<timedtext format="3"><body><p t="100" d="800">Hello</p></body></timedtext>'
                )
            return FakeResp(
                '<timedtext format="3"><body><p t="0" d="500">Auto</p></body></timedtext>'
            )

        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=tracks_data
        ), mock.patch.object(metadata.requests, "get", side_effect=fake_get):
            et = metadata.fetch_youtube_captions("vid12345678", "et")
            en = metadata.fetch_youtube_captions("vid12345678", "en")
        self.assertEqual(et["language"], "et")
        self.assertEqual(et["cues"], [(0, 900, "Tere")])
        # Manual English track wins over the auto-generated one.
        self.assertEqual(en["language"], "en")
        self.assertEqual(en["label"], "English")
        self.assertEqual(en["cues"], [(100, 900, "Hello")])

    def test_caption_catalog_translation_and_translate_texts(self):
        from unittest import mock

        catalog_data = {
            "playabilityStatus": {"status": "OK"},
            "captions": {
                "playerCaptionsTracklistRenderer": {
                    "captionTracks": [
                        {"languageCode": "en", "kind": "asr",
                         "name": {"runs": [{"text": "English (auto-generated)"}]},
                         "baseUrl": "https://www.youtube.com/api/timedtext?track=asr"},
                        {"languageCode": "en", "name": {"simpleText": "English - CC1"},
                         "baseUrl": "https://www.youtube.com/api/timedtext?track=cc1"},
                    ],
                    "translationLanguages": [
                        {"languageCode": "et", "languageName": {"runs": [{"text": "Estonian"}]}},
                        {"languageCode": "ru", "languageName": {"runs": [{"text": "Russian"}]}},
                    ],
                }
            },
        }
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata, "_innertube", return_value=catalog_data
        ):
            cat = metadata.fetch_youtube_caption_catalog("dpvlcC90QJo")
        self.assertEqual(len(cat["tracks"]), 2)
        self.assertEqual(cat["translations"], [
            {"language": "et", "name": "Estonian"},
            {"language": "ru", "name": "Russian"},
        ])
        source = metadata.pick_caption_source_track(cat["tracks"], "et")
        self.assertEqual(source["kind"], "asr")

        class FakeResp:
            status_code = 200

            def json(self):
                return ["Tere", "Maailm"]

        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", return_value=FakeResp()
        ) as get:
            out = metadata.translate_texts(["Hello", "World"], "en", "et")
        self.assertEqual(out, ["Tere", "Maailm"])
        params = get.call_args.kwargs["params"]
        self.assertIn(("tl", "et"), params)
        self.assertEqual([v for k, v in params if k == "q"], ["Hello", "World"])
        # Same source/target language needs no network request.
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=AssertionError("should not request")
        ):
            self.assertEqual(metadata.translate_texts(["Hello"], "en", "en-US"), ["Hello"])

    def test_guess_title(self):
        self.assertEqual(metadata.guess_title({"kind": "video", "video_id": "abc", "host": "youtube.com"}, "u"), "YouTube video abc")
        self.assertEqual(metadata.guess_title({"kind": "link", "host": "example.com"}, "https://example.com/a"), "example.com")

    def test_offline_metadata_returns_none(self):
        self.assertIsNone(metadata.resolve_video_info("abcDEF12345", self.db))
        self.assertIsNone(metadata.resolve_stream("abcDEF12345"))
        self.assertIsNone(metadata.fetch_web_metadata("https://example.com", self.db))
        self.assertFalse(metadata.download_thumbnail("https://example.com/x.jpg", Path(self._tmp.name) / "x.jpg"))


class _RangeUpstream(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        self.server.ranges.append(rng)
        data = self.server.payload
        if rng and rng.startswith("bytes="):
            spec = rng[6:].split(",", 1)[0]
            a, _sep, b = spec.partition("-")
            start = int(a)
            end = min(int(b) if b else len(data) - 1, len(data) - 1)
            if start >= len(data):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(data)}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            body = data[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        else:
            start, end = 0, len(data) - 1
            body = data
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.server.last_range = (start, end)


class _RangeUpstreamServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class RumbleTests(TempHomeMixin, unittest.TestCase):
    PAGE = (
        "<html><head><title>Test Rumble - Rumble</title>"
        '<meta property="og:title" content="Test Rumble">'
        '<meta property="og:description" content="Kirjeldus &amp; rohkem">'
        '<meta property="og:image" content="https://cdn.example/thumb.jpg">'
        '</head><body><link rel="alternate" '
        'href="https://rumble.com/embed/v7abcde/"></body></html>'
    )
    EMBED = (
        '<script>p.f["v7abcde"]={"fps":30,"w":1280,"h":720,'
        '"u":{"mp4":{"url":"https:\\/\\/cdn.example\\/480.mp4",'
        '"meta":{"bitrate":900,"size":1234,"w":854,"h":480}},'
        '"hls":{"url":"https:\\/\\/rumble.com\\/hls-vod\\/abc\\/playlist.m3u8"}},'
        '"ua":{"mp4":{"360":{"url":"https:\\/\\/cdn.example\\/360.mp4",'
        '"meta":{"bitrate":600,"size":1000,"w":640,"h":360}},'
        '"720":{"url":"https:\\/\\/cdn.example\\/720.mp4",'
        '"meta":{"bitrate":2000,"size":2000,"w":1280,"h":720}}},'
        '"hls":{"auto":{"url":"https:\\/\\/rumble.com\\/hls-vod\\/abc\\/playlist.m3u8"}}},'
        '"i":"https:\\/\\/cdn.example\\/thumb.jpg","title":"Test Rumble",'
        '"author":{"name":"Author Name"},"duration":42,'
        '"pubDate":"2026-01-02T03:04:05+00:00","live":0};if(!p.k){}</script>'
    )

    def _fake_get(self, embed_html=None, page_status=200):
        from unittest import mock

        class Resp:
            def __init__(self, status, text):
                self.status_code = status
                self.text = text
                self.headers = {}

        calls = []

        def fake_get(url, params=None, headers=None, timeout=None, **kwargs):
            calls.append(url)
            if "/embed/" in url:
                return Resp(200, embed_html if embed_html is not None else self.EMBED)
            return Resp(page_status, self.PAGE if page_status == 200 else "<title>410 Gone</title>")

        return fake_get, calls, mock

    def test_resolve_rumble_picks_720p_mp4(self):
        fake_get, calls, mock = self._fake_get()
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=fake_get
        ):
            res = metadata.resolve_rumble_stream_result(
                "https://rumble.com/v7j6jqi-test-video.html"
            )
        self.assertTrue(res["ok"])
        stream = res["stream"]
        self.assertEqual(stream["url"], "https://cdn.example/720.mp4")
        self.assertEqual(stream["height"], 720)
        self.assertEqual(stream["mime"], "video/mp4")
        self.assertEqual(stream["content_length"], 2000)
        self.assertEqual(stream["title"], "Test Rumble")
        self.assertTrue(any("/embed/v7abcde/" in c for c in calls))

    def test_resolve_rumble_hls_fallback(self):
        embed = (
            '<script>p.f["v7abcde"]={"u":{"hls":{"url":'
            '"https:\\/\\/rumble.com\\/hls-vod\\/abc\\/playlist.m3u8"}},'
            '"ua":{"hls":{"auto":{"url":'
            '"https:\\/\\/rumble.com\\/hls-vod\\/abc\\/playlist.m3u8"}}},'
            '"title":"HLS","h":480};if(!p.k){}</script>'
        )
        fake_get, _calls, mock = self._fake_get(embed_html=embed)
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=fake_get
        ):
            res = metadata.resolve_rumble_stream_result(
                "https://rumble.com/v7j6jqi-test-video.html"
            )
        self.assertTrue(res["ok"])
        stream = res["stream"]
        self.assertTrue(stream["hls"])
        self.assertEqual(stream["url"], "https://rumble.com/hls-vod/abc/playlist.m3u8")

    def test_resolve_rumble_gone(self):
        fake_get, _calls, mock = self._fake_get(page_status=410)
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=fake_get
        ):
            res = metadata.resolve_rumble_stream_result(
                "https://rumble.com/v7j6jqi-test-video.html"
            )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["status"], "410")
        self.assertIn("410 Gone", res["error"]["text"])

    def test_rumble_metadata_and_enrich(self):
        fake_get, _calls, mock = self._fake_get()
        with mock.patch.object(metadata.paths, "offline_mode", return_value=False), mock.patch.object(
            metadata.requests, "get", side_effect=fake_get
        ):
            info = metadata.fetch_rumble_metadata(
                "https://rumble.com/v7j6jqi-test-video.html", self.db, use_cache=False
            )
        self.assertIsNotNone(info)
        self.assertEqual(info["title"], "Test Rumble")
        self.assertEqual(info["description"], "Kirjeldus & rohkem")
        self.assertEqual(info["thumb_url"], "https://cdn.example/thumb.jpg")
        self.assertEqual(info["channel_title"], "Author Name")
        self.assertEqual(info["duration"], 42)
        self.assertEqual(info["publish_date"], "2026-01-02T03:04:05+00:00")

        b = {
            "kind": "video",
            "url": "https://rumble.com/v7j6jqi-test-video.html",
            "video_id": "rm:v7j6jqi",
            "title": "Rumble video v7j6jqi",
        }
        with mock.patch.object(metadata, "fetch_rumble_metadata", return_value=info):
            updates = metadata.enrich_bookmark_data(b, self.db)
        self.assertEqual(updates["title"], "Test Rumble")
        self.assertEqual(updates["duration"], 42)
        self.assertEqual(updates["thumbnails"]["images"][0], "https://cdn.example/thumb.jpg")
        path, url = metadata.thumbnail_target({
            "video_id": "rm:v7j6jqi",
            "thumb_url": "https://cdn.example/thumb.jpg",
        })
        self.assertIsNotNone(path)
        self.assertIn("web_", path.name)
        self.assertEqual(url, "https://cdn.example/thumb.jpg")


class StreamProxyTests(unittest.TestCase):
    def setUp(self):
        self.payload = bytes(range(256)) * 1200  # 307200 bytes
        self.upstream = _RangeUpstreamServer(("127.0.0.1", 0), _RangeUpstream)
        self.upstream.payload = self.payload
        self.upstream.ranges = []
        self.upthread = threading.Thread(target=self.upstream.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.upthread.start()
        self.up_url = f"http://127.0.0.1:{self.upstream.server_address[1]}/video"
        from bookmarker_desktop.stream_proxy import StreamProxyServer
        self.proxy = StreamProxyServer(chunk_size=64 * 1024, prefetch_chunks=2)
        self.addCleanup(self.proxy.shutdown)
        self.addCleanup(self.upstream.shutdown)
        self.addCleanup(self.upstream.server_close)

    def test_chunked_range_serving_and_seek(self):
        local = self.proxy.add_stream(self.up_url, content_length=len(self.payload), content_type="video/mp4; codecs=avc1")
        r = requests.get(local, headers={"Range": "bytes=0-"}, timeout=15, stream=True)
        self.assertEqual(r.status_code, 206)
        self.assertEqual(r.headers.get("Content-Type"), "video/mp4")
        self.assertEqual(r.headers.get("Accept-Ranges"), "bytes")
        self.assertEqual(r.headers.get("Content-Range"), f"bytes 0-{len(self.payload) - 1}/{len(self.payload)}")
        body = b"".join(r.iter_content(32768))
        r.close()
        self.assertEqual(body, self.payload)
        # Every upstream request must use a bounded Range header (never an
        # open-ended request that googlevideo would throttle to ~16 KB/s).
        self.assertTrue(self.upstream.ranges)
        for rng in self.upstream.ranges:
            self.assertRegex(rng or "", r"^bytes=\d+-\d+$")
        # Seek: a bounded Range request returns exactly that slice.
        r2 = requests.get(local, headers={"Range": "bytes=200000-230000"}, timeout=15)
        self.assertEqual(r2.status_code, 206)
        self.assertEqual(r2.headers.get("Content-Range"), f"bytes 200000-230000/{len(self.payload)}")
        self.assertEqual(r2.content, self.payload[200000:230001])
        r2.close()
        # Unsatisfiable tail range -> 416 with total length.
        r3 = requests.get(local, headers={"Range": f"bytes={len(self.payload) + 10}-"}, timeout=15)
        self.assertEqual(r3.status_code, 416)
        self.assertEqual(r3.headers.get("Content-Range"), f"bytes */{len(self.payload)}")
        r3.close()

    def test_unknown_length_and_cleanup(self):
        local = self.proxy.add_stream(self.up_url, content_length=0)
        r = requests.get(local, headers={"Range": "bytes=1000-5000"}, timeout=15)
        self.assertEqual(r.status_code, 206)
        self.assertEqual(r.headers.get("Content-Range"), f"bytes 1000-5000/{len(self.payload)}")
        self.assertEqual(r.content, self.payload[1000:5001])
        r.close()
        token = local.rsplit("/", 1)[-1]
        path = self.proxy.stores[token].path
        self.assertTrue(os.path.exists(path))
        self.proxy.release_stream(local)
        self.assertNotIn(token, self.proxy.stores)
        self.assertFalse(os.path.exists(path))

    def test_stream_store_reports_bad_upstream(self):
        from bookmarker_desktop.stream_proxy import StreamError, StreamStore
        store = StreamStore("http://127.0.0.1:1/nope", content_length=1000, chunk_size=1024)
        self.addCleanup(store.close)
        with self.assertRaises(StreamError):
            store.read_chunk(0)

    def test_hls_playlist_rewrite_and_segments(self):
        from urllib.parse import urljoin

        class HlsUpstream(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def do_GET(self):  # noqa: N802
                if self.path == "/master.m3u8":
                    body = (
                        "#EXTM3U\n"
                        "#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=640x360\n"
                        "360/index.m3u8\n"
                        "#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\n"
                        "720/index.m3u8\n"
                    ).encode()
                elif self.path == "/720/index.m3u8":
                    body = (
                        "#EXTM3U\n#EXT-X-TARGETDURATION:4\n"
                        "#EXT-X-MEDIA-SEQUENCE:5\n"
                        "#EXTINF:4.0,\nseg0.ts\n#EXTINF:4.0,\nseg1.ts\n"
                        "#EXT-X-ENDLIST\n"
                    ).encode()
                elif self.path == "/720/seg0.ts":
                    body = b"HLS-SEGMENT-0-" + bytes(range(64))
                elif self.path == "/720/seg1.ts":
                    body = b"HLS-SEGMENT-1"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class UpServer(http.server.ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        up = UpServer(("127.0.0.1", 0), HlsUpstream)
        threading.Thread(
            target=up.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()
        self.addCleanup(up.server_close)
        self.addCleanup(up.shutdown)
        master = f"http://127.0.0.1:{up.server_address[1]}/master.m3u8"
        local = self.proxy.add_hls(master)
        self.assertIn("/hls/", local)
        playlist = requests.get(local, timeout=15)
        self.assertEqual(playlist.status_code, 200)
        self.assertIn("application/vnd.apple.mpegurl", playlist.headers.get("Content-Type", ""))
        self.assertIn("#EXT-X-MEDIA-SEQUENCE:5", playlist.text)
        # Segment URLs are rewritten to .ts paths on localhost.
        seg_lines = [
            ln.strip() for ln in playlist.text.splitlines()
            if ln.strip() and not ln.startswith("#")
        ]
        self.assertEqual(len(seg_lines), 2)
        self.assertTrue(seg_lines[0].endswith("/seg/5.ts"))
        self.assertNotIn(".tar", playlist.text)
        seg_url = urljoin(local, seg_lines[0])
        seg = requests.get(seg_url, timeout=15)
        self.assertEqual(seg.status_code, 200)
        self.assertEqual(seg.content, b"HLS-SEGMENT-0-" + bytes(range(64)))
        rng = requests.get(seg_url, headers={"Range": "bytes=0-13"}, timeout=15)
        self.assertEqual(rng.status_code, 206)
        self.assertEqual(rng.content, b"HLS-SEGMENT-0-")
        self.assertEqual(rng.headers.get("Content-Range"), "bytes 0-13/78")
        self.assertTrue(self.proxy.hls_sessions)
        self.proxy.release_stream(local)
        self.assertFalse(self.proxy.hls_sessions)


class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or json.dumps(self._payload)
        self.headers = {}

    def json(self):
        return self._payload


class ApiParseTests(TempHomeMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.db.set_settings({
            "yt_mode": "full",
            "youtube_api_key": "TESTKEY",
            "daily_limit": 50000,
            "cache_ttl": "7d",
        })

    def _mock_get(self, return_value):
        from unittest import mock
        from bookmarker_desktop import metadata as md
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None, **kwargs):
            calls.append((url, dict(params or {})))
            if isinstance(return_value, list):
                return return_value.pop(0)
            return return_value

        patcher = mock.patch.object(md.requests, "get", side_effect=fake_get)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_fetch_comments_and_replies_and_quota(self):
        payload = {
            "nextPageToken": "TOK2",
            "pageInfo": {"totalResults": 12},
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 3,
                        "topLevelComment": {
                            "id": "c1",
                            "snippet": {
                                "authorDisplayName": "Autor",
                                "textDisplay": "Kommentaar",
                                "likeCount": 7,
                                "publishedAt": "2026-01-01T00:00:00Z",
                            },
                        },
                    },
                },
                {
                    "snippet": {
                        "totalReplyCount": 0,
                        "topLevelComment": {
                            "id": "c2",
                            "snippet": {
                                "authorDisplayName": "Teine",
                                "textDisplay": "Veel üks",
                                "likeCount": 1,
                                "publishedAt": "2026-01-02T00:00:00Z",
                            },
                        },
                    },
                },
            ],
        }
        self._mock_get(_FakeResp(200, payload))
        res = metadata.fetch_comments_api("vid1", self.db, "")
        self.assertEqual(res["next_page_token"], "TOK2")
        self.assertEqual(len(res["items"]), 2)
        cached = self.db.get_comments("vid1")
        self.assertEqual(len(cached), 2)
        self.assertEqual(cached[0]["comment_id"], "c1")
        self.assertEqual(cached[0]["reply_count"], 3)
        self.assertEqual(self.db.cache_get("comments_next:vid1"), "TOK2")
        st = quota.status(self.db)
        self.assertEqual(st["units"], 1)
        self.assertEqual(st["breakdown"]["commentThreads.list"], 1)
        # replies
        replies_payload = {
            "nextPageToken": "",
            "items": [
                {"id": "r1", "snippet": {"authorDisplayName": "Vastaja", "textDisplay": "Vastus", "likeCount": 2, "publishedAt": "2026-01-03T00:00:00Z"}},
            ],
        }
        self._mock_get(_FakeResp(200, replies_payload))
        rres = metadata.fetch_replies_api("vid1", "c1", self.db, "")
        self.assertEqual(len(rres["items"]), 1)
        reps = self.db.get_comments("vid1", parent_id="c1", replies=True)
        self.assertEqual(len(reps), 1)
        self.assertEqual(reps[0]["text"], "Vastus")
        self.assertEqual(quota.status(self.db)["units"], 2)

    def test_playlist_related_channel_stats_api(self):
        pl_payload = {
            "pageInfo": {"totalResults": 120},
            "nextPageToken": "NEXT",
            "items": [
                {"snippet": {"position": 0, "title": "Esimene", "videoOwnerChannelTitle": "K", "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/a/hq.jpg"}}, "resourceId": {"videoId": "vida"}}, "contentDetails": {"videoId": "vida"}},
                {"snippet": {"position": 1, "title": "Teine", "videoOwnerChannelTitle": "K"}, "contentDetails": {"videoId": "vidb"}},
            ],
        }
        self._mock_get(_FakeResp(200, pl_payload))
        res = metadata.fetch_playlist_items_api("PL1", self.db, max_pages=1)
        self.assertEqual(res["pages_loaded"], 1)
        self.assertEqual(len(res["items"]), 2)
        self.assertEqual(res["total"], 120)
        self.assertEqual(res["items"][0]["video_id"], "vida")
        self.assertEqual(quota.status(self.db)["breakdown"]["playlistItems.list"], 1)

        rel_payload = {
            "items": [
                {"id": {"videoId": "rel1"}, "snippet": {"title": "Sarnane", "channelTitle": "Kanal", "description": "d", "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/rel1/hq.jpg"}}, "publishedAt": "2026-01-01T00:00:00Z"}},
            ]
        }
        self._mock_get(_FakeResp(200, rel_payload))
        rel = metadata.search_related_api("vid1", self.db, "pealkiri")
        self.assertEqual(len(rel["items"]), 1)
        self.assertEqual(rel["items"][0]["video_id"], "rel1")
        self.assertEqual(self.db.cache_get("related:vid1")["items"][0]["title"], "Sarnane")
        self.assertEqual(quota.status(self.db)["units"], 101)
        self.assertEqual(quota.status(self.db)["breakdown"]["search.list"], 100)

        ch_payload = {"items": [{"id": "PL9", "snippet": {"title": "Kanali pl", "description": "x"}, "contentDetails": {"itemCount": 5}}]}
        self._mock_get(_FakeResp(200, ch_payload))
        ch = metadata.fetch_channel_playlists_api("UC1", self.db)
        self.assertEqual(ch["items"][0]["list_id"], "PL9")
        self.assertEqual(ch["items"][0]["item_count"], 5)

        stats_payload = {
            "items": [{
                "snippet": {"title": "Uus pealkiri", "description": "kirjeldus"},
                "statistics": {"viewCount": "1234", "likeCount": "56", "commentCount": "7"},
            }]
        }
        self._mock_get(_FakeResp(200, stats_payload))
        updates = metadata.refresh_video_stats_api("vid1", self.db)
        self.assertEqual(updates["view_count"], 1234)
        self.assertEqual(updates["like_count"], 56)
        self.assertEqual(updates["comment_count"], 7)
        self.assertEqual(updates["title"], "Uus pealkiri")
        self.assertEqual(quota.status(self.db)["units"], 103)

    def test_quota_exceeded_marks_exhausted(self):
        err_payload = {"error": {"message": "quota exceeded", "errors": [{"reason": "quotaExceeded"}]}}
        self._mock_get(_FakeResp(403, err_payload))
        with self.assertRaises(quota.QuotaError) as ctx:
            metadata.fetch_comments_api("vid1", self.db, "")
        self.assertEqual(ctx.exception.code, "exhausted")
        self.assertTrue(quota.is_exhausted_today(self.db))
        self.assertEqual(quota.status(self.db)["units"], 1)
        # Further calls are blocked before hitting the network
        with self.assertRaises(quota.QuotaError) as ctx2:
            metadata.fetch_comments_api("vid1", self.db, "")
        self.assertEqual(ctx2.exception.code, "exhausted")

    def test_daily_limit_blocks_before_request(self):
        self.db.set_setting("daily_limit", 50)
        quota.record(self.db, 40, "videos.list")
        with self.assertRaises(quota.QuotaError) as ctx:
            metadata.search_related_api("vid1", self.db, "x")  # costs 100
        self.assertEqual(ctx.exception.code, "limit")
        self.assertEqual(quota.status(self.db)["units"], 40)


class I18nThemeTests(unittest.TestCase):
    def test_translations_key_parity_and_usage(self):
        self.assertEqual(set(i18n.ET), set(i18n.EN))
        i18n.set_language("en")
        self.assertEqual(i18n.tr("col_all"), "All")
        self.assertEqual(i18n.tr("count_items", n=5), "5 items")
        i18n.set_language("et")
        self.assertEqual(i18n.tr("col_all"), "Kõik")
        self.assertEqual(i18n.tr("count_items", n=5), "5 kirjet")
        import re
        used: set[str] = set()
        for p in (ROOT / "bookmarker_desktop").glob("*.py"):
            if p.name == "i18n.py":
                continue
            s = p.read_text(encoding="utf-8")
            used.update(re.findall(r'tr\(\s*["\']([a-zA-Z0-9_]+)["\']', s))
        missing = [k for k in sorted(used) if k not in i18n.ET or k not in i18n.EN]
        self.assertEqual(missing, [])
        for key in ("theme_system", "theme_nocturne", "theme_ocean", "theme_violet", "theme_light", "theme_aurora"):
            self.assertIn(key, i18n.ET)
        for key in ("sort_recent", "sort_oldest", "sort_viewed", "sort_title", "sort_duration", "sort_progress"):
            self.assertIn(key, i18n.ET)
        for mode in ("save", "keyless", "full"):
            self.assertIn(f"mode_{mode}", i18n.ET)
            self.assertIn(f"mode_{mode}_desc", i18n.EN)
        for key in ("col_all", "col_progress", "col_favorites", "col_unwatched", "col_watched", "col_playlists", "col_links", "col_recent"):
            self.assertIn(key, i18n.ET)

    def test_themes_defined(self):
        self.assertEqual(set(theme.PALETTES), {"nocturne", "ocean", "violet", "light", "aurora"})
        for key, pal in theme.PALETTES.items():
            for token in ("deep", "bg", "elevated", "surface", "accent", "text", "on_accent", "danger", "success"):
                self.assertIn(token, pal, f"{key} missing {token}")
        qss = theme.build_qss("nocturne")
        self.assertIn("QFrame#Card", qss)
        self.assertIn("QSplitter", qss)
        # Dropdown/stepper arrows are painted from bundled SVGs; without these
        # rules QSS hides the native arrows completely.
        self.assertIn("QComboBox::down-arrow", qss)
        self.assertIn("QSpinBox::up-arrow", qss)
        self.assertTrue((ROOT / "bookmarker_desktop/assets/chevron-down.svg").is_file())
        self.assertTrue((ROOT / "bookmarker_desktop/assets/chevron-up.svg").is_file())
        for name in (
            "youtube.svg", "rumble.svg", "external.svg",
            "view-cards.svg", "view-list.svg",
            "heart-outline.svg", "heart-filled.svg",
            "watched-off.svg", "watched-on.svg", "plus.svg",
        ):
            self.assertTrue((ROOT / "bookmarker_desktop/assets" / name).is_file())
        for service in ("youtube", "rumble", "external"):
            self.assertFalse(theme.service_icon(service).isNull())
        cards_icon = theme.view_icon("cards")
        list_icon = theme.view_icon("list")
        self.assertFalse(cards_icon.isNull())
        self.assertFalse(list_icon.isNull())
        self.assertNotEqual(cards_icon.cacheKey(), list_icon.cacheKey())
        fav_off = theme.toggle_icon("favorite", False)
        fav_on = theme.toggle_icon("favorite", True)
        watched_off = theme.toggle_icon("watched", False)
        watched_on = theme.toggle_icon("watched", True)
        for icon in (fav_off, fav_on, watched_off, watched_on, theme.plus_icon()):
            self.assertFalse(icon.isNull())
        self.assertNotEqual(fav_off.cacheKey(), fav_on.cacheKey())
        self.assertNotEqual(watched_off.cacheKey(), watched_on.cacheKey())


class DesktopIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="bmhome_")
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self._tmp.name
        (Path(self._tmp.name) / "Desktop").mkdir()

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    def test_install_launcher_creates_menu_entry_and_command(self):
        ok, detail = desktop_integration.install_launcher()
        self.assertTrue(ok, detail)
        home = Path(self._tmp.name)
        desktop = home / ".local/share/applications/bookmarker-desktop.desktop"
        self.assertTrue(desktop.is_file())
        text = desktop.read_text(encoding="utf-8")
        self.assertIn(f'Exec="{ROOT / "bookmarker-desktop"}"', text)
        self.assertIn("StartupWMClass=bookmarker-desktop", text)
        self.assertIn("Categories=Utility;", text)
        wrapper = home / ".local/bin/bookmarker-desktop"
        self.assertTrue(wrapper.is_file())
        self.assertTrue(os.access(wrapper, os.X_OK))
        icon = home / ".local/share/icons/hicolor/scalable/apps/bookmarker-desktop.svg"
        self.assertTrue(icon.is_file())
        shortcut = home / "Desktop/Bookmarker.desktop"
        self.assertTrue(shortcut.is_file())
        self.assertTrue(os.access(shortcut, os.X_OK))

    def test_ensure_launcher_installs_only_when_missing(self):
        self.assertTrue(desktop_integration.ensure_launcher())
        self.assertFalse(desktop_integration.ensure_launcher())
        desktop_integration.desktop_entry_path().unlink()
        self.assertTrue(desktop_integration.ensure_launcher())


class OpenAppButtonTests(unittest.TestCase):
    """The project's main.py is what Craft Anything's Open app button runs."""

    def test_main_py_starts_the_desktop_app_and_keeps_running(self):
        self.assertTrue((ROOT / "main.py").is_file())
        with tempfile.TemporaryDirectory(prefix="bmlaunch_") as tmp:
            env = os.environ.copy()
            env.update({
                "BOOKMARKER_HOME": tmp,
                "BOOKMARKER_OFFLINE": "1",
                "BOOKMARKER_NO_ENV_KEY": "1",
                "BOOKMARKER_DISABLE_MPRIS": "1",
                "QT_QPA_PLATFORM": "offscreen",
            })
            # The project's .venv Python may lack PySide6; main.py must still work.
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "main.py")],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                time.sleep(1.2)
                self.assertIsNone(proc.poll(), "Open app entry point exited too early")
            finally:
                proc.terminate()
                try:
                    _, err = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    _, err = proc.communicate()
            self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
