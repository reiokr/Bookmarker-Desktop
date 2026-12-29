"""Offscreen Qt smoke tests for Bookmarker Desktop."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOOKMARKER_OFFLINE"] = "1"
os.environ["BOOKMARKER_NO_ENV_KEY"] = "1"
os.environ["BOOKMARKER_DISABLE_MPRIS"] = "1"

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from bookmarker_desktop import paths, theme  # noqa: E402
from bookmarker_desktop.app import create_app  # noqa: E402
from bookmarker_desktop.db import Database  # noqa: E402
from bookmarker_desktop.dialogs import AddDialog, EditDialog, SettingsDialog  # noqa: E402
from bookmarker_desktop.importer import import_legacy_dump  # noqa: E402
from bookmarker_desktop.main_window import MainWindow  # noqa: E402
from bookmarker_desktop.player import PlayerDialog, parse_subtitles  # noqa: E402
from bookmarker_desktop.widgets import is_in_progress  # noqa: E402

_APP: QApplication | None = None


def get_app() -> QApplication:
    global _APP
    if _APP is None:
        os.environ.setdefault("BOOKMARKER_OFFLINE", "1")
        _APP = create_app(["bookmarker-desktop-tests"])
    return _APP


def pump(ms: int = 50) -> None:
    app = get_app()
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


class GuiTestCase(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        self._tmp = tempfile.TemporaryDirectory(prefix="bmgui_")
        self._old_home = os.environ.get("BOOKMARKER_HOME")
        self._old_offline = os.environ.get("BOOKMARKER_OFFLINE")
        os.environ["BOOKMARKER_HOME"] = self._tmp.name
        os.environ["BOOKMARKER_OFFLINE"] = "1"
        # Keep GUI tests fast and independent from any personal/demo legacy dump:
        # point legacy import at a nonexistent file and seed a small fixture.
        self._old_dump = os.environ.get("BOOKMARKER_LEGACY_DUMP")
        os.environ["BOOKMARKER_LEGACY_DUMP"] = str(Path(self._tmp.name) / "no-dump.pgsql")
        self.db = Database()
        self._seed_fixture()

    def _seed_fixture(self):
        entries = [
            {
                "kind": "video", "url": "https://www.youtube.com/watch?v=testVid0001",
                "title": "Python Basics", "category": "Python", "video_id": "testVid0001",
                "duration": 600, "channel_title": "Demo Channel", "keywords": ["python", "basics"],
                "list_id": "PLtest0001", "list_index": 0, "list_items_count": 3, "view_count": 100,
            },
            {
                "kind": "video", "url": "https://www.youtube.com/watch?v=testVid0002",
                "title": "Advanced Python Tips", "category": "Python", "video_id": "testVid0002",
                "duration": 900, "start_at": 450,
            },
            {
                "kind": "video", "url": "https://www.youtube.com/watch?v=testVid0003",
                "title": "Django Views", "category": "Django", "video_id": "testVid0003",
                "duration": 1200, "watched": 1,
            },
            {
                "kind": "video", "url": "https://www.youtube.com/watch?v=testVid0004",
                "title": "Game Stream Highlights", "category": "Games", "video_id": "testVid0004",
                "duration": 1800, "list_id": "PLtest0001", "list_index": 1, "list_items_count": 3,
            },
            {
                "kind": "link", "url": "https://css-tricks.com/",
                "title": "CSS Tricks", "category": "CSS", "description": "Web design articles",
            },
            {
                "kind": "link", "url": "https://docs.python.org/3/",
                "title": "Python Docs", "category": "Python", "description": "Official documentation",
            },
        ]
        for entry in entries:
            self.db.add_bookmark(entry)

    def tearDown(self):
        self.app.processEvents()
        if self._old_home is None:
            os.environ.pop("BOOKMARKER_HOME", None)
        else:
            os.environ["BOOKMARKER_HOME"] = self._old_home
        if self._old_offline is None:
            os.environ.pop("BOOKMARKER_OFFLINE", None)
        else:
            os.environ["BOOKMARKER_OFFLINE"] = self._old_offline
        if self._old_dump is None:
            os.environ.pop("BOOKMARKER_LEGACY_DUMP", None)
        else:
            os.environ["BOOKMARKER_LEGACY_DUMP"] = self._old_dump
        self._tmp.cleanup()

    def make_window(self) -> MainWindow:
        w = MainWindow(self.db)
        w.show()
        pump(80)
        self.addCleanup(lambda: (w.close(), pump(20)))
        return w


class MainWindowTests(GuiTestCase):
    def test_window_loads_and_filters(self):
        w = self.make_window()
        n = self.db.count_bookmarks()
        self.assertEqual(n, 6)
        self.assertEqual(w.all_bookmarks and len(w.all_bookmarks), n)
        self.assertEqual(len(w.cards), 6)
        self.assertEqual(len(w.cards), len(w.displayed))
        self.assertIsNotNone(w.selected_id)
        self.assertTrue(w.detail.title_label.text())
        # search across categories
        w.search_input.setText("python")
        w._apply_search()
        pump(30)
        self.assertIn("python", w.header_title.text().lower())
        self.assertGreater(len(w.displayed), 0)
        self.assertLess(len(w.displayed), n)
        w.search_input.clear()
        w._apply_search()
        pump(30)
        self.assertEqual(len(w.displayed), n)
        # smart collections
        progress_n = sum(1 for b in w.all_bookmarks if is_in_progress(b))
        w._select_smart("progress")
        pump(30)
        self.assertEqual(len(w.displayed), progress_n)
        w._select_smart("playlists")
        pump(30)
        self.assertTrue(all(b.get("list_id") or b.get("kind") == "playlist" for b in w.displayed))
        w._select_smart("favorites")
        pump(30)
        self.assertEqual(len(w.displayed), 0)
        self.assertEqual(w.center_stack.currentIndex(), 0)
        self.assertEqual(w.empty_title.text(), "Selle filtriga ei leitud midagi")
        w._on_empty_action()
        pump(30)
        self.assertEqual(w.active_filter, ("smart", "all"))
        self.assertEqual(len(w.displayed), n)
        # category filter
        cats = self.db.get_categories()
        if cats:
            w._on_filter_changed("category", cats[0])
            pump(30)
            self.assertTrue(all(b.get("category") == cats[0] for b in w.displayed))
            w._select_smart("all")
            pump(30)

    def test_sidebar_category_actions_are_discoverable(self):
        self.db.add_category("Kraam")
        w = self.make_window()
        pump(40)
        self.assertIn("Lisa", w.sidebar.add_cat_btn.text())
        self.assertEqual(w.sidebar.add_cat_btn.toolTip(), "Lisa kategooria")
        self.assertGreaterEqual(w.sidebar.add_cat_btn.width(), 50)
        self.assertEqual(w.sidebar.categories_list.toolTip(), w.sidebar.cat_hint.text())
        self.assertIn("Paremklõps", w.sidebar.cat_hint.text())
        self.assertFalse(w.sidebar.cat_hint.isHidden())
        # When there are no categories the hint is hidden.
        for b in list(w.all_bookmarks):
            if b.get("category"):
                self.db.update_bookmark(int(b["id"]), category="")
        self.db.set_setting("custom_categories", [])
        w.refresh()
        pump(20)
        self.assertTrue(w.sidebar.cat_hint.isHidden())

    def test_progress_sort_ignores_finished_items(self):
        category = "ProgressSortTest"
        self.db.add_category(category)
        finished_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://example.com/progress-finished",
            "title": "Lõpuni keritud, vaatamata", "category": category,
            "duration": 10000, "start_at": 9999.9, "watched": 0,
        })
        half_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://example.com/progress-half",
            "title": "Pooleli 99%", "category": category,
            "duration": 10000, "start_at": 9900.0, "watched": 0,
        })
        low_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://example.com/progress-low",
            "title": "Pooleli 98%", "category": category,
            "duration": 10000, "start_at": 9800.0, "watched": 0,
        })
        watched_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://example.com/progress-watched",
            "title": "Vaadatud", "category": category,
            "duration": 10000, "start_at": 9500.0, "watched": 1,
        })
        w = self.make_window()
        w._on_filter_changed("category", category)
        idx = w.sort_combo.findData("progress")
        w.sort_combo.setCurrentIndex(idx)
        pump(40)
        ids = [int(b["id"]) for b in w.displayed]
        self.assertEqual(ids[:2], [half_id, low_id])
        self.assertGreater(ids.index(finished_id), ids.index(low_id))
        self.assertGreater(ids.index(watched_id), ids.index(low_id))

    def test_sidebar_sections_resize_and_persist(self):
        w = self.make_window()
        pump(40)
        self.assertEqual(w.sidebar.section_splitter.count(), 3)
        self.assertGreaterEqual(w.sidebar.section_splitter.handleWidth(), 6)
        w.sidebar.section_splitter.setSizes([150, 320, 220])
        w.sidebar._on_sections_moved(0, 0)
        pump(450)  # debounce timer saves after dragging stops
        saved = self.db.get_setting("sidebar_section_sizes")
        self.assertIsInstance(saved, list)
        self.assertEqual(len(saved), 3)
        self.assertTrue(all(v > 20 for v in saved))
        w.close()
        pump(30)
        w2 = MainWindow(self.db)
        w2.show()
        pump(60)
        self.addCleanup(lambda: (w2.close(), pump(20)))
        restored = w2.sidebar.section_sizes()
        self.assertEqual(len(restored), 3)
        for got, want in zip(restored, saved):
            self.assertLessEqual(abs(got - want), 20)

    def test_category_view_starts_at_top_while_all_uses_last_viewed(self):
        category = "CategoryScrollTest"
        self.db.add_category(category)
        ids: list[int] = []
        for i in range(8):
            bid, _ = self.db.add_bookmark({
                "kind": "video",
                "url": f"https://example.com/cat-scroll-{i}",
                "title": f"Kategooria video {i}",
                "category": category,
                "last_viewed_at": "2026-12-24T18:00:00+00:00" if i == 0 else "",
            })
            ids.append(bid)
        target_last_viewed = ids[0]
        w = self.make_window()
        pump(50)
        # Startup selects the last-viewed bookmark as active.
        self.assertEqual(w.selected_id, target_last_viewed)
        w._on_filter_changed("category", category)
        pump(80)
        # Category view starts at the top, while the active bookmark stays put.
        self.assertEqual(w.selected_id, target_last_viewed)
        self.assertEqual(w.cards_scroll.verticalScrollBar().value(), 0)
        # Switching back to All also starts at the top and keeps the active item.
        w._on_filter_changed("smart", "all")
        pump(120)
        self.assertEqual(w.selected_id, target_last_viewed)
        self.assertEqual(w.cards_scroll.verticalScrollBar().value(), 0)
        self.assertTrue(w.recent_cards[target_last_viewed].selected)
        # Clicking another card explicitly changes the active selection.
        other_id = next(bid for bid in ids if bid != target_last_viewed)
        w.select_bookmark(other_id)
        pump(20)
        self.assertEqual(w.selected_id, other_id)
        # The recent shelf still marks the last-watched item (not selection).
        self.assertTrue(w.recent_cards[target_last_viewed].selected)
        self.assertNotIn(other_id, w.recent_cards)

    def test_player_close_makes_watched_video_active(self):
        category = "PlayerActiveTest"
        self.db.add_category(category)
        ids: list[int] = []
        for i in range(3):
            bid, _ = self.db.add_bookmark({
                "kind": "video",
                "url": f"https://www.youtube.com/watch?v=playact000{i}",
                "title": f"Pleieri video {i}",
                "video_id": f"playact000{i}",
                "category": category,
                "last_viewed_at": "2026-12-24T18:00:00+00:00" if i == 0 else "",
            })
            ids.append(bid)
        first_id, second_id, third_id = ids
        w = self.make_window()
        pump(50)
        self.assertEqual(w.selected_id, first_id)
        w._on_filter_changed("category", category)
        pump(40)
        self.assertEqual(w.cards_scroll.verticalScrollBar().value(), 0)
        # Opening the player on another card makes it active and remembers it.
        w._on_card_double_click(second_id)
        pump(60)
        self.assertIsNotNone(w.player)
        self.assertEqual(w.selected_id, second_id)
        self.assertEqual(self.db.get_setting("last_active_bookmark_id"), second_id)
        # Navigate inside the player and close it: the actually watched item
        # stays active and becomes the globally last-viewed bookmark.
        w.player.open_bookmark(third_id, None)
        pump(60)
        w.player._media_ready = True
        w.player._started = True
        w.player._playback_pos_seconds = lambda: 42.0
        w.player._playback_dur_seconds = lambda: 300.0
        w.player.close()
        pump(80)
        self.assertIsNone(w.player)
        self.assertEqual(w.selected_id, third_id)
        self.assertEqual(w.detail.title_label.text(), "Pleieri video 2")
        self.assertEqual(self.db.get_setting("last_active_bookmark_id"), third_id)
        self.assertTrue(w.recent_cards[third_id].selected)
        # Clicking categories afterwards does not replace the active video.
        w._on_filter_changed("smart", "all")
        pump(40)
        w._on_filter_changed("category", category)
        pump(40)
        self.assertEqual(w.selected_id, third_id)
        self.assertEqual(w.cards_scroll.verticalScrollBar().value(), 0)

    def test_last_active_bookmark_restored_on_restart(self):
        first_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=active11111",
            "title": "Viimati aktiivne", "video_id": "active11111",
        })
        second_id, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=active22222",
            "title": "Uuem esimene", "video_id": "active22222",
        })
        w = self.make_window()
        pump(40)
        self.assertEqual(w.selected_id, second_id)
        w.select_bookmark(first_id)
        pump(20)
        self.assertEqual(self.db.get_setting("last_active_bookmark_id"), first_id)
        w.close()
        pump(30)

        w2 = MainWindow(self.db)
        w2.show()
        pump(80)
        self.addCleanup(lambda: (w2.close(), pump(20)))
        self.assertEqual(w2.selected_id, first_id)
        self.assertEqual(w2.detail.title_label.text(), "Viimati aktiivne")
        self.assertTrue(w2.cards[first_id].selected)
        self.assertFalse(w2.cards[second_id].selected)

    def test_clipboard_dismissal_persists_across_restart_until_recopied(self):
        url = "https://example.com/clip-dismiss-me"
        QGuiApplication.clipboard().setText(url)
        w = self.make_window()
        w._check_clipboard()
        pump(20)
        self.assertTrue(w.clip_bar.isVisible())
        w._on_clip_dismiss()
        pump(20)
        self.assertFalse(w.clip_bar.isVisible())
        self.assertEqual(self.db.get_setting("dismissed_clipboard_url"), url)
        w.close()
        pump(30)

        # A fresh window (app restart) with the same clipboard content stays quiet.
        w2 = MainWindow(self.db)
        w2.show()
        pump(40)
        self.addCleanup(lambda: (w2.close(), pump(20)))
        w2._check_clipboard()
        pump(20)
        self.assertFalse(w2.clip_bar.isVisible())

        # Startup clipboard signals must not clear a persisted dismissal.
        w2._clipboard_ready = False
        w2._clipboard_ignore_until = time.monotonic() + 0.5
        w2._on_clipboard_changed()
        self.assertEqual(self.db.get_setting("dismissed_clipboard_url"), url)
        self.assertFalse(w2.clip_bar.isVisible())
        w2._clipboard_ready = True
        # Repeated dataChanged events for the same clipboard URL (focus changes)
        # must not clear the dismissal either.
        w2._on_clipboard_changed()
        self.assertEqual(self.db.get_setting("dismissed_clipboard_url"), url)
        self.assertFalse(w2.clip_bar.isVisible())

        # Copying the same link again after another clipboard value clears the
        # dismissal and offers it again.
        QGuiApplication.clipboard().clear()
        pump(20)
        QGuiApplication.clipboard().setText(url)
        pump(80)
        w2._check_clipboard()
        pump(20)
        self.assertTrue(w2.clip_bar.isVisible())
        QGuiApplication.clipboard().clear()
        pump(20)

    def test_recently_viewed_shelf(self):
        vid1, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=recent11111",
            "title": "Vanim vaadatud", "video_id": "recent11111",
            "last_viewed_at": "2026-12-20T10:00:00+00:00",
        })
        vid2, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=recent22222",
            "title": "Uuem vaadatud", "video_id": "recent22222",
            "last_viewed_at": "2026-12-22T10:00:00+00:00",
        })
        vid3, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=recent33333",
            "title": "Vaadamata", "video_id": "recent33333",
        })
        w = self.make_window()
        pump(60)
        self.assertTrue(w.recent_shelf.isVisible())
        self.assertEqual(list(w.recent_cards.keys())[:2], [vid2, vid1])
        self.assertNotIn(vid3, w.recent_cards)
        self.assertEqual(w.recent_cards[vid2].title_label.text(), "Uuem vaadatud")
        # The shelf always highlights the last watched item.
        w.select_bookmark(vid1)
        pump(20)
        self.assertEqual(w.selected_id, vid1)
        self.assertTrue(w.recent_cards[vid2].selected)
        self.assertFalse(w.recent_cards[vid1].selected)
        # Shelf is visible in category views too and keeps the global last-viewed mark.
        w._on_filter_changed("category", self.db.get_categories()[0])
        pump(20)
        self.assertTrue(w.recent_shelf.isVisible())
        self.assertTrue(w.recent_cards[vid2].selected)
        self.assertFalse(w.recent_cards[vid1].selected)
        w.search_input.setText("midagi")
        w._apply_search()
        pump(20)
        self.assertFalse(w.recent_shelf.isVisible())
        w.search_input.clear()
        w._apply_search()
        pump(20)
        self.assertTrue(w.recent_shelf.isVisible())
        w._on_filter_changed("smart", "all")
        pump(20)
        self.assertTrue(w.recent_shelf.isVisible())
        # Sidebar/filter changes do not replace the explicitly selected bookmark.
        self.assertEqual(w.selected_id, vid1)
        self.assertTrue(w.recent_cards[vid2].selected)
        self.assertEqual(w.cards_scroll.verticalScrollBar().value(), 0)

    def test_player_uses_new_language_after_language_change(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=langTEST1234",
            "title": "Keele test",
            "video_id": "langTEST1234",
        })
        w = self.make_window()
        w.reload_for_language("et")
        pump(30)
        w.play_bookmark(bid, None)
        pump(50)
        first = w.player
        self.assertIsNotNone(first)
        self.assertEqual(first.tabs.tabText(0), "Peatükid")
        # Changing language while a player exists discards the stale player.
        w.reload_for_language("en")
        pump(50)
        self.assertIsNone(w.player)
        w.play_bookmark(bid, None)
        pump(50)
        second = w.player
        self.assertIsNotNone(second)
        self.assertEqual(second.tabs.tabText(0), "Chapters")
        # Closing the player also releases it, so the next open uses current language.
        second.close()
        pump(30)
        self.assertIsNone(w.player)

    def test_playlist_load_has_single_loading_state(self):
        from PySide6.QtWidgets import QLabel
        from bookmarker_desktop import metadata, i18n

        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=plLOAD12345",
            "title": "Playlist load",
            "video_id": "plLOAD12345",
            "list_id": "PLload123",
        })
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        p.open_bookmark(bid, None)
        pump(50)
        calls: list[str] = []
        original = metadata.load_playlist_items

        def fake_load(list_id, db, max_pages):
            calls.append(list_id)
            return {
                "title": "List",
                "items": [
                    {"video_id": "v1", "title": "Esimene", "duration": 10, "position": 0},
                    {"video_id": "v2", "title": "Teine", "duration": 20, "position": 1},
                ],
                "total": 2,
                "source": "keyless",
            }

        metadata.load_playlist_items = fake_load
        try:
            p._on_load_playlist()
            p._on_load_playlist()  # ignored while already loading
            end = time.time() + 2.0
            while time.time() < end and p._playlist_loading:
                pump(20)
            pump(30)
            self.assertEqual(len(calls), 1)
            self.assertFalse(p._playlist_loading)
            self.assertEqual(len(p.db.playlist_items(bid)), 2)
            loading_labels = [
                lbl for lbl in p.playlist_tab.findChildren(QLabel)
                if lbl.text() == i18n.tr("playlist_loading")
            ]
            self.assertEqual(loading_labels, [])
            self.assertIsNotNone(p._playlist_load_btn)
            self.assertTrue(p._playlist_load_btn.isEnabled())
            # Saved playlist items are available for prev/next navigation after reopening.
            p.open_bookmark(bid, None)
            pump(30)
            p._collect_nav_items()
            self.assertEqual([it["video_id"] for it in p._nav_items[:2]], ["v1", "v2"])
            self.assertEqual(len(p._nav_items), 3)  # two playlist items + current bookmark
        finally:
            metadata.load_playlist_items = original

    def test_flush_playback_updates_refreshes_detail_panel(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=detailUP123",
            "title": "Detail update",
            "video_id": "detailUP123",
        })
        w = self.make_window()
        w.select_bookmark(bid)
        pump(20)
        self.assertFalse(w.detail.fav_btn.isChecked())
        self.db.update_bookmark(bid, favorite=1)
        w._pending_updates.add(bid)
        w._flush_playback_updates()
        pump(10)
        self.assertTrue(w.detail.fav_btn.isChecked())

    def test_playlist_marker_on_card_list_and_detail(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=plMARKER123",
            "title": "Playlisti video",
            "video_id": "plMARKER123",
            "list_id": "PLtest123",
            "list_index": 2,
            "list_items_count": 12,
            "duration": 120,
        })
        w = self.make_window()
        card = w.cards.get(bid)
        self.assertIsNotNone(card)
        self.assertTrue(any(
            lbl.isVisible() and lbl.objectName() == "BadgePlaylist"
            and "Esitusloend" in lbl.text()
            for lbl in card.badges
        ))
        # List view keeps the same playlist marker.
        w._on_view_toggled()
        pump(80)
        self.assertEqual(w.view_mode, "list")
        card2 = w.cards.get(bid)
        self.assertIsNotNone(card2)
        self.assertGreater(card2.geometry().width(), 200)
        self.assertGreater(card2.geometry().height(), 40)
        self.assertTrue(any(
            lbl.isVisible() and lbl.objectName() == "BadgePlaylist"
            and "Esitusloend" in lbl.text()
            for lbl in card2.badges
        ))
        # Detail panel shows it as well.
        w.select_bookmark(bid)
        pump(20)
        from PySide6.QtWidgets import QLabel
        detail_badges = [
            lbl for lbl in w.detail.content.findChildren(QLabel)
            if lbl.objectName() == "BadgePlaylist" and "Esitusloend" in lbl.text()
        ]
        self.assertEqual(len(detail_badges), 1)

    def test_cards_are_responsive_grid_and_list_is_single_column(self):
        self.db.add_bookmark({"kind": "video", "url": "https://example.com/g1", "title": "Grid 1", "duration": 60})
        self.db.add_bookmark({"kind": "video", "url": "https://example.com/g2", "title": "Grid 2", "duration": 60})
        self.db.add_bookmark({"kind": "video", "url": "https://example.com/g3", "title": "Grid 3", "duration": 60})
        self.db.add_bookmark({"kind": "link", "url": "https://example.com/g4", "title": "Grid 4"})
        w = self.make_window()
        if w.view_mode != "cards":
            w._on_view_toggled()
        pump(120)
        cards = list(w.cards.values())
        self.assertGreaterEqual(len(cards), 4)
        xs = {c.geometry().x() for c in cards}
        self.assertGreaterEqual(len(xs), 2, "cards view should place cards side by side")
        # Grid cards are vertical: thumbnail spans the top, text sits below it.
        card = cards[0]
        self.assertLess(card.thumb_label.geometry().top(), card.title_label.geometry().top())
        self.assertGreater(card.thumb_label.width(), 150)
        # List view puts every card in one column with compact horizontal rows.
        w._on_view_toggled()
        pump(120)
        self.assertEqual(w.view_mode, "list")
        xs_list = {c.geometry().x() for c in w.cards.values()}
        self.assertEqual(len(xs_list), 1)
        card = list(w.cards.values())[0]
        self.assertLess(card.thumb_label.width(), 150)
        self.assertLessEqual(card.thumb_label.geometry().top(), card.title_label.geometry().top())

    def test_select_and_detail_actions(self):
        w = self.make_window()
        b = w.displayed[0]
        bid = int(b["id"])
        w.select_bookmark(bid)
        pump(30)
        self.assertEqual(w.selected_id, bid)
        # favorite toggle
        w._on_toggle_favorite(bid)
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["favorite"], 1)
        w._on_toggle_favorite(bid)
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["favorite"], 0)
        # watched toggle
        w._on_toggle_watched(bid)
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["watched"], 1)
        w._on_toggle_watched(bid)
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["watched"], 0)
        # notes & tags & timestamps via detail handlers
        w._on_notes_changed(bid, "minu märkus")
        self.assertEqual(self.db.get_bookmark(bid)["notes"], "minu märkus")
        w._on_tags_changed(bid, ["töö", "hiljem"])
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["tags"], ["töö", "hiljem"])
        self.assertIn("hiljem", self.db.get_tags())
        w._on_timestamp_added(bid, 65.0, "hea koht")
        ts = self.db.timestamps(bid)
        self.assertEqual(len(ts), 1)
        self.assertEqual(ts[0]["label"], "hea koht")
        w._on_timestamp_deleted(ts[0]["id"])
        self.assertEqual(self.db.timestamps(bid), [])
        # view toggle
        w._on_view_toggled()
        pump(30)
        self.assertEqual(w.view_mode, "list")
        self.assertEqual(len(w.cards), len(w.displayed))
        w._on_view_toggled()
        pump(30)
        self.assertEqual(w.view_mode, "cards")
        # sort change
        idx = w.sort_combo.findData("title")
        w.sort_combo.setCurrentIndex(idx)
        pump(30)
        self.assertEqual(w.sort_key, "title")
        titles = [b["title"].lower() for b in w.displayed]
        self.assertEqual(titles, sorted(titles))

    def test_delete_via_monkeypatch(self):
        w = self.make_window()
        bid = int(w.displayed[0]["id"])
        w.select_bookmark(bid)
        old = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        try:
            w._on_delete(bid)
        finally:
            QMessageBox.question = old
        pump(40)
        self.assertIsNone(self.db.get_bookmark(bid))

    def test_add_urls_offline_and_clipboard(self):
        w = self.make_window()
        n = self.db.count_bookmarks()
        w.add_urls(
            [
                "https://www.youtube.com/watch?v=abcDEF12345&t=30",
                "https://example.com/artikkel",
                "https://example.com/artikkel",
            ],
            "TestCat",
            ["silt1", "silt2"],
            "märkus",
            False,
        )
        pump(60)
        self.assertEqual(self.db.count_bookmarks(), n + 2)
        yt = self.db.find_by_video_id("abcDEF12345")
        self.assertIsNotNone(yt)
        self.assertEqual(yt["kind"], "video")
        self.assertEqual(yt["category"], "TestCat")
        self.assertEqual(yt["tags"], ["silt1", "silt2"])
        self.assertEqual(yt["notes"], "märkus")
        self.assertEqual(yt["start_at"], 30.0)
        link = self.db.get_bookmark_by_url("https://example.com/artikkel")
        self.assertEqual(link["kind"], "link")
        # The same video via youtu.be is still a duplicate, not a second bookmark.
        w.add_urls(["https://youtu.be/abcDEF12345"], "TestCat", [], "", False)
        pump(30)
        self.assertEqual(self.db.count_bookmarks(), n + 2)
        # clipboard suggestion bar opens the full add dialog for the chosen URL
        QGuiApplication.clipboard().setText("https://example.com/uus-link")
        w._check_clipboard()
        pump(20)
        self.assertTrue(w.clip_bar.isVisible())
        opened: list[str] = []
        old_open = w.open_add_dialog
        w.open_add_dialog = lambda prefill="": opened.append(prefill)
        try:
            w._on_clip_add()
        finally:
            w.open_add_dialog = old_open
        self.assertEqual(opened, ["https://example.com/uus-link"])
        self.assertFalse(w.clip_bar.isVisible())
        self.assertIsNone(self.db.get_bookmark_by_url("https://example.com/uus-link"))

    def test_add_urls_with_metadata_fetch_closes_progress(self):
        # Regression: online add runs the metadata queue; a missing import used
        # to abort before the progress dialog could close, leaving it stuck.
        from PySide6.QtWidgets import QProgressDialog
        import bookmarker_desktop.main_window as mw

        w = self.make_window()
        original = mw.metadata.enrich_bookmark_data
        calls: list[int] = []
        mw.metadata.enrich_bookmark_data = lambda b, db, fetch_meta=True: (
            calls.append(int(b["id"])) or {"title": "Täiendatud pealkiri"}
        )
        class _OnlinePaths:
            @staticmethod
            def offline_mode() -> bool:
                return False

        old_paths = mw.paths
        mw.paths = _OnlinePaths()
        try:
            w.add_urls(["https://example.com/meta-test"], "TestCat", [], "", True)
            end = time.time() + 2.0
            while time.time() < end and w._progress is not None:
                pump(20)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(w._progress)
            dialogs = w.findChildren(QProgressDialog)
            self.assertTrue(all(not d.isVisible() for d in dialogs))
            b = self.db.get_bookmark_by_url("https://example.com/meta-test")
            self.assertEqual(b["title"], "Täiendatud pealkiri")
        finally:
            mw.paths = old_paths
            mw.metadata.enrich_bookmark_data = original

    def test_sidebar_category_add_rename_remove_via_db_and_refresh(self):
        w = self.make_window()
        self.db.add_category("Kraam")
        w.refresh()
        pump(20)
        self.assertIn("Kraam", self.db.get_categories())
        bid, _ = self.db.add_bookmark({"url": "https://näidis.ee/x", "title": "X", "category": "Kraam"})
        w.refresh(bid)
        pump(20)
        self.assertIn("Kraam", w.header_title.text() if w.active_filter[0] == "category" else "Kraam")
        self.db.rename_category("Kraam", "Kraam2")
        self.assertEqual(self.db.get_bookmark(bid)["category"], "Kraam2")
        # Deleting a non-empty category is refused by the database layer.
        self.assertFalse(self.db.remove_category("Kraam2"))
        self.assertEqual(self.db.get_bookmark(bid)["category"], "Kraam2")
        self.db.update_bookmark(bid, category="")
        self.assertTrue(self.db.remove_category("Kraam2"))
        self.assertEqual(self.db.get_bookmark(bid)["category"], "")
        self.assertNotIn("Kraam2", self.db.get_categories())

    def test_delete_category_blocks_nonempty_and_moves_videos(self):
        self.db.add_category("Allikas")
        self.db.add_category("Siht")
        bid, _ = self.db.add_bookmark({
            "url": "https://example.com/cat-move", "title": "Liigutatav",
            "category": "Allikas",
        })
        w = self.make_window()
        w._prompt_nonempty_category = lambda name, count: False
        w._on_delete_category("Allikas")
        pump(20)
        self.assertEqual(self.db.get_bookmark(bid)["category"], "Allikas")
        self.assertIn("Allikas", self.db.get_categories())

        w._prompt_nonempty_category = lambda name, count: True
        w._choose_category_target = lambda name: "Siht"
        w._on_delete_category("Allikas")
        pump(30)
        self.assertEqual(self.db.get_bookmark(bid)["category"], "Siht")
        self.assertNotIn("Allikas", self.db.get_categories())
        self.assertIn("Siht", self.db.get_categories())

        # Empty categories delete normally after confirmation.
        self.db.add_category("Tühi")
        w.refresh(bid)
        pump(20)
        old_q = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        try:
            w._on_delete_category("Tühi")
        finally:
            QMessageBox.question = old_q
        pump(20)
        self.assertNotIn("Tühi", self.db.get_categories())


class DialogsTests(GuiTestCase):
    def test_add_dialog_parses_input(self):
        dlg = AddDialog(self.db, "https://youtu.be/abcDEF123\nhttps://example.com/x", None)
        dlg.tags_edit.setText("üks, kaks, #kolm")
        dlg.notes_edit.setText("märkus")
        dlg._on_accept()
        self.assertEqual(dlg.result(), dlg.DialogCode.Accepted)
        self.assertEqual(len(dlg.urls), 2)
        self.assertEqual(dlg.tags, ["üks", "kaks", "kolm"])
        self.assertEqual(dlg.notes, "märkus")
        self.assertTrue(dlg.fetch_metadata is not None)

    def test_add_dialog_category_picker_offers_existing_and_new_categories(self):
        self.db.add_category("Python")
        self.db.add_bookmark({"url": "https://example.com/g", "title": "G", "category": "Games"})
        dlg = AddDialog(self.db, "https://example.com/new", None)
        combo = dlg.category_combo
        items = [combo.itemText(i) for i in range(combo.count())]
        self.assertIn("Python", items)
        self.assertIn("Games", items)
        combo.setCurrentIndex(items.index("Python"))
        dlg._on_accept()
        self.assertEqual(dlg.category, "Python")
        # Free-form new categories still work through the editable line edit.
        dlg2 = AddDialog(self.db, "https://example.com/new2", None)
        dlg2.category_combo.setCurrentText("Uus kategooria")
        dlg2._on_accept()
        self.assertEqual(dlg2.category, "Uus kategooria")
        # Substring completion helps find long category lists.
        self.assertEqual(combo.completer().filterMode(), Qt.MatchFlag.MatchContains)

    def test_edit_dialog_saves_fields(self):
        bid, _ = self.db.add_bookmark({"url": "https://e.ee", "title": "Vana", "kind": "link"})
        b = self.db.get_bookmark(bid)
        dlg = EditDialog(b, self.db.get_categories(), None)
        dlg.title_edit.setText("Uus pealkiri")
        dlg.category_combo.setCurrentText("Kategooria")
        dlg.tags_edit.setText("a, b")
        dlg._on_save()
        self.assertEqual(dlg.updates["title"], "Uus pealkiri")
        self.assertEqual(dlg.updates["category"], "Kategooria")
        self.assertEqual(dlg.updates["tags"], ["a", "b"])

    def test_settings_dialog_modes_and_save(self):
        dlg = SettingsDialog(self.db, None, 1)
        pump(20)
        # save mode is default; presets applied when switching to full
        dlg.mode_radios["full"].setChecked(True)
        pump(10)
        self.assertEqual(dlg.comments_combo.currentData(), "click")
        self.assertFalse(dlg.related_cb.isChecked())
        self.assertFalse(dlg.auto_playlist_cb.isChecked())
        dlg.mode_radios["save"].setChecked(True)
        pump(10)
        self.assertEqual(dlg.comments_combo.currentData(), "off")
        self.assertFalse(dlg.related_cb.isChecked())
        self.assertTrue(dlg.playlist_load_cb.isChecked())
        self.assertEqual(dlg.playlist_pages_spin.value(), 1)
        # customize and save
        dlg.related_cb.setChecked(True)
        dlg.daily_limit_spin.setValue(5000)
        dlg.ttl_combo.setCurrentIndex(dlg.ttl_combo.findData("24h"))
        dlg.api_key_edit.setText("AIzaTEST")
        dlg.lang_combo.setCurrentIndex(dlg.lang_combo.findData("en"))
        dlg.theme_combo.setCurrentIndex(dlg.theme_combo.findData("violet"))
        dlg.comments_pages_cb.setChecked(False)
        dlg._on_accept()
        self.assertTrue(dlg.settings_saved)
        s = self.db.get_settings()
        self.assertEqual(s["related_videos"], True)
        self.assertEqual(s["daily_limit"], 5000)
        self.assertEqual(s["cache_ttl"], "24h")
        self.assertEqual(s["youtube_api_key"], "AIzaTEST")
        self.assertEqual(s["language"], "en")
        self.assertEqual(s["theme"], "violet")
        self.assertEqual(s["comments_pages_on_demand"], False)
        # quota view updates
        dlg2 = SettingsDialog(self.db, None, 1)
        dlg2._update_quota_view()
        self.assertIn("5000", dlg2.quota_label.text())
        dlg2.close()

    def test_settings_data_stats_and_theme_preview(self):
        w = self.make_window()
        dlg = SettingsDialog(self.db, w, 2)
        pump(20)
        self.assertIn("järjehoidjat", dlg.stats_label.text())
        dlg._update_data_stats()
        dlg.close()
        # language reload
        w.reload_for_language("en")
        pump(50)
        self.assertEqual(w.header_title.text(), "All bookmarks")
        self.assertIn("Search", w.search_input.placeholderText())
        w.reload_for_language("et")
        pump(50)
        self.assertEqual(w.header_title.text(), "Kõik järjehoidjad")
        # reloading must not accumulate duplicate menus or keyboard shortcuts
        self.assertEqual(len(w._shortcuts), 10)
        self.assertEqual(len(w.menuBar().actions()), 3)


class PlayerTests(GuiTestCase):
    def test_subtitle_parser(self):
        p = Path(self._tmp.name) / "sub.srt"
        p.write_text(
            "1\n00:00:01,000 --> 00:00:03,500\nTere maailm\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\n<i>Rida kaks</i>\nteine rida\n",
            encoding="utf-8",
        )
        cues = parse_subtitles(p)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0], (1000, 3500, "Tere maailm"))
        self.assertEqual(cues[1], (4000, 6000, "Rida kaks\nteine rida"))
        v = Path(self._tmp.name) / "sub.vtt"
        v.write_text("WEBVTT\n\n00:01.000 --> 00:02.000\nVTT rida\n", encoding="utf-8")
        cues2 = parse_subtitles(v)
        self.assertEqual(cues2, [(1000, 2000, "VTT rida")])
        bad = Path(self._tmp.name) / "bad.srt"
        bad.write_text("ei ole subtiitrid", encoding="utf-8")
        self.assertEqual(parse_subtitles(bad), [])

    def test_player_offline_failure_and_progress_save(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video", "url": "https://www.youtube.com/watch?v=abcDEF12345",
            "title": "Testvideo", "video_id": "abcDEF12345", "duration": 213,
            "start_at": 42.0,
        })
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.open_bookmark(bid, None)
        self.assertEqual(p.current["title"], "Testvideo")
        self.assertEqual(p._pending_start, 42.0)
        # offline resolve fails gracefully
        end = time.time() + 2.0
        while time.time() < end and not p.loading_label.text():
            pump(30)
        pump(120)
        self.assertIn("ei õnnestunud", p.loading_label.text())
        # resume sentinel: explicit chapter time wins
        p.open_bookmark(bid, 0.0)
        self.assertEqual(p._pending_start, 0.0)
        p.open_bookmark(bid, -1.0)
        self.assertEqual(p._pending_start, 42.0)
        p.close()
        # personal timestamp add via db, reflected in bookmark
        self.db.add_timestamp(bid, 12, "algus")
        self.assertEqual(self.db.timestamps(bid)[0]["seconds"], 12)
        # watched bookmark does not resume
        self.db.update_bookmark(bid, watched=1)
        p2 = PlayerDialog(self.db)
        self.addCleanup(p2.close)
        p2.open_bookmark(bid, None)
        self.assertEqual(p2._pending_start, 0.0)
        p2.close()

    def test_player_mouse_click_and_wheel_volume(self):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest

        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(40)
        calls: list[int] = []
        original = p._on_play_pause
        p._on_play_pause = lambda: calls.append(1)
        QTest.mouseClick(p.video, Qt.MouseButton.LeftButton)
        pump(20)
        self.assertEqual(len(calls), 1)
        p._on_play_pause = original

        p.volume_slider.setValue(50)
        pump(20)
        wheel_up = QWheelEvent(
            QPointF(20, 20), QPointF(20, 20), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(p.video, wheel_up)
        pump(20)
        self.assertEqual(p.volume_slider.value(), 55)
        self.assertIn("55%", p.volume_osd.text())
        self.assertTrue(p._volume_osd_timer.isActive())

        wheel_down = QWheelEvent(
            QPointF(20, 20), QPointF(20, 20), QPoint(0, 0), QPoint(0, -240),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(p.video, wheel_down)
        pump(20)
        self.assertEqual(p.volume_slider.value(), 45)
        self.assertIn("45%", p.volume_osd.text())

        p.volume_slider.setValue(99)
        QApplication.sendEvent(p.video, wheel_up)
        self.assertEqual(p.volume_slider.value(), 100)
        p.volume_slider.setValue(2)
        QApplication.sendEvent(p.video, wheel_down)
        self.assertEqual(p.volume_slider.value(), 0)

        from PySide6.QtMultimedia import QMediaPlayer
        p._media_ready = True
        p._on_playback_state(QMediaPlayer.PlaybackState.PausedState)
        pump(20)
        self.assertTrue(p.pause_indicator.isVisible())
        self.assertIn("Pausil", p.pause_indicator.text())
        # The indicator overlay must be stacked above the video widget, not hidden behind it.
        self.assertIs(p.surface.children()[-1], p._surface_overlay)
        p._on_playback_state(QMediaPlayer.PlaybackState.PlayingState)
        pump(20)
        self.assertFalse(p.pause_indicator.isVisible())

    def test_multiline_subtitles_fit_without_clipping(self):
        bid, _ = self.db.add_bookmark({
            "kind": "media",
            "url": "file:///tmp/opencode/testplay.mp4",
            "title": "Subtiitrite mahutavus",
        })
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(40)
        p.current = self.db.get_bookmark(bid)
        p._generation += 1
        p._subs = [(0, 5000, "Line one of subtitle\nLine two of subtitle\n"
                           "Line three of subtitle\nLine four of subtitle")]
        p._subs_starts = [0]
        p._subs_key = "test"
        p._subs_enabled = True
        p._update_subtitle(100)
        pump(20)
        label = p.subtitle_label
        self.assertTrue(label.isVisible())
        self.assertEqual(label.text(), p._subs[0][2])
        self.assertGreaterEqual(label.height(), 80)
        self.assertGreater(label.width(), 400)
        # Text wraps inside the available width instead of being clipped.
        long_text = (
            "This is a very long subtitle line that keeps going and going to test how "
            "the player wraps and displays multi-line captions on the video surface "
            "without clipping any text at the top or bottom of the black box."
        )
        p._subs = [(0, 5000, long_text)]
        p._subs_starts = [0]
        p._update_subtitle(100)
        pump(20)
        self.assertEqual(label.text(), long_text)
        self.assertGreaterEqual(label.height(), 50)
        p._update_subtitle(6000)
        pump(10)
        self.assertFalse(label.isVisible())

    def test_player_autotranslate_existing_cues(self):
        from bookmarker_desktop import metadata

        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(30)
        p.current = {"id": 1, "video_id": "autoTR12345", "url": "https://www.youtube.com/watch?v=autoTR12345"}
        p._generation += 1
        p._subs_version += 1
        p._subs = [(0, 1000, "Hello"), (1000, 2000, "World"), (2000, 3000, "Again")]
        p._subs_starts = [0, 1000, 2000]
        p._subs_key = "autoTR12345"
        p._subs_enabled = True
        p._subs_source_lang = "en"
        p._subs_translate_to = "et"
        p._translated_cues = {}
        p._translation_busy = False
        calls: list[list[str]] = []
        mapping = {"Hello": "Tere", "World": "Maailm", "Again": "Jälle"}

        def fake_translate(texts, src, dst):
            calls.append(list(texts))
            return [mapping[t] for t in texts]

        original = metadata.translate_texts
        metadata.translate_texts = fake_translate
        try:
            p._update_subtitle(100)
            end = time.time() + 2.0
            while time.time() < end and not p._translated_cues:
                pump(20)
            pump(30)
            self.assertIn(0, p._translated_cues)
            self.assertEqual(p._translated_cues[0], "Tere")
            self.assertEqual(p.subtitle_label.text(), "Tere")
            self.assertEqual(len(calls), 1)
        finally:
            metadata.translate_texts = original

    def test_player_cc_toggles_youtube_subtitles(self):
        from unittest import mock
        import bookmarker_desktop.player as player_mod
        from PySide6.QtTest import QTest
        from bookmarker_desktop import metadata

        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=ccVID12345",
            "title": "CC test",
            "video_id": "ccVID12345",
        })
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        p.open_bookmark(bid, None)
        pump(40)
        self.assertFalse(p.subs_btn.isChecked())
        self.assertFalse(p._subs_enabled)
        calls: list[tuple[str, str]] = []
        original = metadata.fetch_youtube_captions

        def fake_fetch(video_id: str, lang: str = ""):
            calls.append((video_id, lang))
            return {
                "language": "en",
                "label": "English",
                "kind": "",
                "cues": [(0, 1000, "Hello"), (1000, 2000, "World")],
            }

        metadata.fetch_youtube_captions = fake_fetch
        try:
            with mock.patch.object(player_mod.paths, "offline_mode", return_value=False):
                QTest.mouseClick(p.subs_btn, Qt.MouseButton.LeftButton)
                end = time.time() + 2.0
                while time.time() < end and not p._subs_enabled:
                    pump(20)
                self.assertTrue(p.subs_btn.isChecked())
                self.assertTrue(p._subs_enabled)
                self.assertTrue(p.subs_btn.isEnabled())
                self.assertEqual(calls[0][0], "ccVID12345")
                p._update_subtitle(500)
                self.assertEqual(p.subtitle_label.text(), "Hello")
                self.assertTrue(p.subtitle_label.isVisible())

                QTest.mouseClick(p.subs_btn, Qt.MouseButton.LeftButton)
                pump(20)
                self.assertFalse(p.subs_btn.isChecked())
                self.assertFalse(p._subs_enabled)
                self.assertFalse(p.subtitle_label.isVisible())

                # Turning CC on again reuses the already fetched cues.
                QTest.mouseClick(p.subs_btn, Qt.MouseButton.LeftButton)
                pump(20)
                self.assertTrue(p.subs_btn.isChecked())
                self.assertTrue(p._subs_enabled)
                self.assertEqual(len(calls), 1)
        finally:
            metadata.fetch_youtube_captions = original

    def test_player_remembers_window_size_across_restart(self):
        p = PlayerDialog(self.db)
        p.show()
        p.resize(1010, 660)
        pump(30)
        actual_w, actual_h = p.width(), p.height()
        p.close()
        pump(30)
        self.assertEqual(
            self.db.get_setting("player_size"),
            [actual_w, actual_h],
        )
        p2 = PlayerDialog(self.db)
        self.addCleanup(p2.close)
        self.assertEqual((p2.width(), p2.height()), (actual_w, actual_h))

    def test_player_fullscreen_restores_maximized_window(self):
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(30)
        calls: list[str] = []
        p.isMaximized = lambda: True
        p.isFullScreen = lambda: False
        p.showFullScreen = lambda: calls.append("fullscreen")
        p.showMaximized = lambda: calls.append("maximized")
        p.showNormal = lambda: calls.append("normal")
        p._toggle_video_fullscreen()
        self.assertTrue(p._pre_fullscreen_maximized)
        self.assertIn("fullscreen", calls)
        p._toggle_video_fullscreen()
        self.assertEqual(calls[-1], "maximized")
        self.assertTrue(p._video_fullscreen is False)
        # Same restoration for F11 controls-fullscreen mode.
        calls.clear()
        p._toggle_fullscreen()
        p._toggle_fullscreen()
        self.assertEqual(calls[-1], "maximized")
        self.assertFalse(p._fullscreen)

    def test_player_video_only_fullscreen_shortcut(self):
        from PySide6.QtTest import QTest

        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(40)
        self.assertTrue(p.play_btn.isVisible())
        QTest.keyClick(p.video, Qt.Key.Key_F)
        pump(80)
        self.assertTrue(p._video_fullscreen)
        self.assertFalse(p.tabs.isVisible())
        self.assertFalse(p.header_label.isVisible())
        self.assertFalse(p.play_btn.isVisible())
        self.assertFalse(p.seek_slider.isVisible())
        margins = p.layout().contentsMargins()
        self.assertEqual((margins.left(), margins.top(), margins.right(), margins.bottom()), (0, 0, 0, 0))
        self.assertLessEqual(abs(p.surface.width() - p.width()), 2)
        QTest.keyClick(p.video, Qt.Key.Key_Escape)
        pump(80)
        self.assertFalse(p._video_fullscreen)
        self.assertFalse(p._fullscreen)
        self.assertTrue(p.tabs.isVisible())
        self.assertTrue(p.header_label.isVisible())
        self.assertTrue(p.play_btn.isVisible())
        self.assertTrue(p.seek_slider.isVisible())

    def test_player_arrow_keys_seek_from_focused_child(self):
        from PySide6.QtTest import QTest

        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.show()
        pump(40)
        calls: list[float] = []
        p._playback_pos_seconds = lambda: 100.0
        p.seek_to = lambda seconds: calls.append(float(seconds))
        p.video.setFocus()
        QTest.keyClick(p.video, Qt.Key.Key_Right)
        pump(10)
        self.assertEqual(calls, [110.0])
        # Works even when a control button has keyboard focus.
        p.play_btn.setFocus()
        QTest.keyClick(p.play_btn, Qt.Key.Key_Left)
        pump(10)
        self.assertEqual(calls, [110.0, 95.0])

    def test_player_rewind_to_start_clears_saved_position(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=rewind12345",
            "title": "Rewind",
            "video_id": "rewind12345",
            "duration": 600,
            "start_at": 245.0,
            "watched": 1,
        })
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.current = self.db.get_bookmark(bid)
        p._media_ready = True
        p._started = True
        p._playback_pos_seconds = lambda: 0.0
        p._playback_dur_seconds = lambda: 600.0
        p.save_progress()
        b = self.db.get_bookmark(bid)
        self.assertEqual(b["start_at"], 0.0)
        self.assertEqual(b["watched"], 0)
        self.assertTrue(b["last_viewed_at"])

        # Dragging the seek slider back to the start also clears the old point.
        self.db.update_bookmark(bid, start_at=180.0)
        p.current = self.db.get_bookmark(bid)
        p.seek_slider.setRange(0, 600000)
        p.seek_slider.setValue(0)
        p._on_seek_released()
        self.assertEqual(self.db.get_bookmark(bid)["start_at"], 0.0)

        # Stop resets playback to the beginning and clears resume progress.
        self.db.update_bookmark(bid, start_at=90.0)
        p.current = self.db.get_bookmark(bid)
        p._on_stop()
        self.assertEqual(self.db.get_bookmark(bid)["start_at"], 0.0)

    def test_player_shows_youtube_unavailable_message(self):
        from bookmarker_desktop import metadata

        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=goneVIDEO12",
            "title": "Eemaldatud video",
            "video_id": "goneVIDEO12",
        })
        message = (
            "Video unavailable\n"
            "This video is no longer available due to a copyright claim by MarkScan Enforcement."
        )
        original = metadata.resolve_stream_result
        metadata.resolve_stream_result = lambda _vid: {
            "ok": False,
            "error": {
                "status": "ERROR",
                "reason": "Video unavailable",
                "subreason": "This video is no longer available due to a copyright claim by MarkScan Enforcement.",
                "messages": [],
                "text": message,
            },
        }
        try:
            p = PlayerDialog(self.db)
            self.addCleanup(p.close)
            p.open_bookmark(bid, None)
            end = time.time() + 2.0
            while time.time() < end and "MarkScan" not in p.loading_label.text():
                pump(20)
            text = p.loading_label.text()
            self.assertIn("MarkScan Enforcement", text)
            self.assertIn("Video unavailable", text)
            self.assertNotIn("Kontrolli võrguühendust", text)
            self.assertTrue(p.loading_label.isVisible())
            saved = self.db.get_bookmark(bid)
            self.assertIn("MarkScan Enforcement", saved["unavailable_reason"])
        finally:
            metadata.resolve_stream_result = original

    def test_card_shows_unavailable_message_instead_of_missing_image(self):
        message = "It was removed following a copyright removal request by MarkScan Enforcement"
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=goneCARD123",
            "title": "Eemaldatud kaart",
            "video_id": "goneCARD123",
            "unavailable_reason": message,
        })
        w = self.make_window()
        card = w.cards.get(bid)
        self.assertIsNotNone(card)
        self.assertEqual(card.thumb_label.text(), message)
        self.assertTrue(card.thumb_label.wordWrap())
        self.assertTrue(any(lbl.isVisible() and lbl.text() == "Pole saadaval" for lbl in card.badges))
        # Detail panel also marks the bookmark as unavailable.
        w.select_bookmark(bid)
        pump(30)
        badges_text = [
            lbl.text() for lbl in w.detail.content.findChildren(type(card.badges[0]))
            if lbl.objectName() == "BadgeDanger"
        ]
        self.assertIn("Pole saadaval", badges_text)
        # List view uses a compact label with the full text as tooltip.
        w._on_view_toggled()
        pump(80)
        card2 = w.cards.get(bid)
        self.assertIsNotNone(card2)
        self.assertEqual(card2.thumb_label.text(), "Pole saadaval")
        self.assertEqual(card2.thumb_label.toolTip(), message)

    def test_availability_probe_updates_card(self):
        from bookmarker_desktop import metadata
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=probeVID123",
            "title": "Probe",
            "video_id": "probeVID123",
        })
        w = self.make_window()
        original = metadata.check_video_playability
        metadata.check_video_playability = lambda _vid: {
            "status": "ERROR",
            "reason": "Video unavailable",
            "text": "Video unavailable\nRemoved by copyright request",
        }
        try:
            w._availability_queue = [(bid, "video", "probeVID123")]
            w._availability_busy = True
            w._probe_next_availability()
            end = time.time() + 2.0
            while time.time() < end and "Removed by copyright" not in (w.cards[bid].thumb_label.text() or ""):
                pump(20)
            self.assertIn("Removed by copyright", w.cards[bid].thumb_label.text())
            saved = self.db.get_bookmark(bid)
            self.assertIn("Removed by copyright", saved["unavailable_reason"])
            self.assertTrue(saved["availability_checked_at"])
            self.assertFalse(w._availability_busy)
        finally:
            metadata.check_video_playability = original

    def test_player_proxy_stream_lifecycle(self):
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        self.assertIsNone(p._proxy)
        local = p._proxyize("http://127.0.0.1:1/stream", 2048, "video/mp4")
        self.assertTrue(local.startswith("http://127.0.0.1:"))
        self.assertIn("/s/", local)
        self.assertEqual(p._proxy_urls, [local])
        self.assertIsNotNone(p._proxy)
        p._release_proxy_streams()
        self.assertEqual(p._proxy_urls, [])
        hls_local = p._proxyize_hls("https://rumble.com/hls-vod/test/playlist.m3u8")
        self.assertIn("/hls/", hls_local)
        self.assertEqual(len(p._proxy_urls), 1)
        p._release_proxy_streams()
        self.assertEqual(p._proxy_urls, [])
        self.assertEqual(p._proxy.hls_sessions, {})
        # Local files / non-http sources are passed through untouched.
        self.assertEqual(p._proxyize("/tmp/local.mp4"), "/tmp/local.mp4")
        p.close()
        pump(30)
        self.assertIsNone(p._proxy)

    def test_play_bookmark_routes_links_externally(self):
        w = self.make_window()
        bid, _ = self.db.add_bookmark({"kind": "link", "url": "https://example.com/page", "title": "Leht"})
        w.refresh(bid)
        pump(20)
        # avoid launching external browser in tests: monkeypatch QDesktopServices.openUrl
        from bookmarker_desktop import main_window as mw
        called = []
        old = mw.QDesktopServices.openUrl
        mw.QDesktopServices.openUrl = staticmethod(lambda url: called.append(url.toString()) or True)
        try:
            w.play_bookmark(bid, None)
        finally:
            mw.QDesktopServices.openUrl = old
        self.assertEqual(called, ["https://example.com/page"])
        self.assertIsNone(w.player)

    def test_favorite_watched_and_add_buttons_use_svg_icons(self):
        bid, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=iconTest1234",
            "title": "Ikoonide test",
            "video_id": "iconTest1234",
            "favorite": 0,
            "watched": 0,
        })
        w = self.make_window()
        w.select_bookmark(bid)
        pump(30)
        fav = w.detail.fav_btn
        watched = w.detail.watched_btn
        self.assertEqual(fav.text().strip(), "Lemmikud")
        self.assertEqual(watched.text().strip(), "Vaadatud")
        self.assertEqual(fav.icon().cacheKey(), theme.toggle_icon("favorite", False).cacheKey())
        self.assertEqual(watched.icon().cacheKey(), theme.toggle_icon("watched", False).cacheKey())
        fav.click()
        pump(40)
        self.assertEqual(self.db.get_bookmark(bid)["favorite"], 1)
        self.assertEqual(fav.icon().cacheKey(), theme.toggle_icon("favorite", True).cacheKey())
        watched.click()
        pump(40)
        self.assertEqual(self.db.get_bookmark(bid)["watched"], 1)
        self.assertEqual(watched.icon().cacheKey(), theme.toggle_icon("watched", True).cacheKey())
        # Add buttons use the crisp plus SVG icon.
        self.assertEqual(w.add_btn_top.text().strip(), "Lisa")
        self.assertEqual(w.sidebar.add_cat_btn.text().strip(), "Lisa")
        self.assertEqual(w.detail.ts_add_btn.text().strip(), "Lisa")
        self.assertFalse(w.add_btn_top.icon().isNull())
        self.assertFalse(w.sidebar.add_cat_btn.icon().isNull())
        self.assertFalse(w.detail.ts_add_btn.icon().isNull())
        self.assertEqual(w.add_btn_top.icon().cacheKey(), theme.plus_icon("on_accent").cacheKey())
        self.assertEqual(
            w.sidebar.add_cat_btn.icon().cacheKey(),
            theme.plus_icon("accent_hover", "on_accent").cacheKey(),
        )
        self.assertEqual(w.detail.ts_add_btn.icon().cacheKey(), theme.plus_icon("text").cacheKey())

    def test_view_toggle_uses_svg_icons(self):
        w = self.make_window()
        btn = w.view_btn
        self.assertEqual(btn.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.assertEqual(btn.text().strip(), "Kaardid")
        self.assertFalse(btn.icon().isNull())
        self.assertEqual(btn.icon().cacheKey(), theme.view_icon("cards").cacheKey())
        cards_key = btn.icon().cacheKey()
        w._on_view_toggled()
        pump(30)
        self.assertEqual(w.view_mode, "list")
        self.assertEqual(btn.text().strip(), "Nimekiri")
        self.assertFalse(btn.icon().isNull())
        self.assertEqual(btn.icon().cacheKey(), theme.view_icon("list").cacheKey())
        self.assertNotEqual(btn.icon().cacheKey(), cards_key)

    def test_open_buttons_show_service_logo_and_short_label(self):
        yt_id, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://www.youtube.com/watch?v=logoTest123",
            "title": "YT logo",
            "video_id": "logoTest123",
        })
        rb_id, _ = self.db.add_bookmark({
            "kind": "video",
            "url": "https://rumble.com/v7j6jqi-logo-test.html",
            "title": "Rumble logo",
            "video_id": "rm:v7j6jqi",
        })
        link_id, _ = self.db.add_bookmark({
            "kind": "link",
            "url": "https://example.com/logo-test",
            "title": "Link logo",
        })
        w = self.make_window()
        expected = {
            yt_id: "youtube",
            rb_id: "rumble",
            link_id: "external",
        }
        for bid, service in expected.items():
            w.select_bookmark(bid)
            pump(20)
            btn = w.detail.external_btn
            self.assertEqual(btn.text().strip(), "Ava")
            self.assertTrue(btn.text().startswith(" "))
            self.assertFalse(btn.icon().isNull())
            self.assertEqual(btn.icon().cacheKey(), theme.service_icon(service).cacheKey())
        p = PlayerDialog(self.db)
        self.addCleanup(p.close)
        p.current = self.db.get_bookmark(yt_id)
        p._update_header_meta()
        self.assertEqual(p.external_btn.text().strip(), "Ava")
        self.assertEqual(p.external_btn.icon().cacheKey(), theme.service_icon("youtube").cacheKey())
        p.current = self.db.get_bookmark(rb_id)
        p._update_header_meta()
        self.assertEqual(p.external_btn.text().strip(), "Ava")
        self.assertEqual(p.external_btn.icon().cacheKey(), theme.service_icon("rumble").cacheKey())

    def test_rumble_url_adds_as_video_and_plays_in_app(self):
        from unittest import mock
        from bookmarker_desktop import metadata as md

        w = self.make_window()
        url = "https://rumble.com/v7j6jqi-test-rumble-video.html"
        w.add_urls([url], fetch_meta=False)
        pump(50)
        b = self.db.get_bookmark_by_url(url)
        self.assertIsNotNone(b)
        self.assertEqual(b["kind"], "video")
        self.assertEqual(b["video_id"], "rm:v7j6jqi")
        self.assertIn("Rumble video", b["title"])
        calls: list[str] = []

        def fake_resolve(target: str):
            calls.append(target)
            return {
                "ok": True,
                "stream": {
                    "url": "https://cdn.example/rumble.mp4",
                    "mime": "video/mp4",
                    "content_length": 0,
                    "height": 720,
                },
            }

        started: list[dict] = []
        with mock.patch.object(md, "resolve_rumble_stream_result", side_effect=fake_resolve), \
                mock.patch.object(md, "resolve_stream_result", side_effect=AssertionError("YouTube resolver used")), \
                mock.patch.object(PlayerDialog, "_start_source", side_effect=lambda src: started.append(src)):
            w.play_bookmark(int(b["id"]), None)
            pump(120)
            self.assertIsNotNone(w.player)
            self.assertEqual(calls, [url])
            self.assertEqual(started[0]["url"], "https://cdn.example/rumble.mp4")
            # Rumble has no YouTube captions menu; CC opens a local subtitle file.
            self.assertFalse(w.player.subs_menu_btn.isVisible())
            w.player.close()
            pump(50)
        self.assertIsNone(w.player)

    def test_theme_apply_all_variants(self):
        app = get_app()
        for key in ("system", "nocturne", "ocean", "violet", "light", "aurora"):
            resolved = theme.apply_theme(app, key)
            self.assertIn(resolved, set(theme.PALETTES))
        self.assertFalse(theme.make_app_icon().isNull())


if __name__ == "__main__":
    unittest.main()
