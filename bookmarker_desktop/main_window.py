"""Main three-pane native desktop window."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QEvent, QMimeData, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, __version__, metadata, paths, quota, theme
from .db import Database, now_iso, parse_iso_dt
from .detail_panel import DetailPanel, clear_layout
from .dialogs import AddDialog, EditDialog, SettingsDialog
from .flow_layout import CardGridLayout
from .i18n import get_language, set_language, tr
from .importer import import_browser_html, import_legacy_dump
from .player import PlayerDialog
from .urls import detect_url, extract_urls, format_duration, is_rumble_video_id, parse_chapters
from .widgets import BookmarkCard, RecentCard, Sidebar, ThumbnailCache, is_in_progress, progress_ratio
from .worker import run_async, run_async_buffered

SMART_ORDER = ["all", "progress", "favorites", "unwatched", "watched", "playlists", "links", "recent"]
SORT_OPTIONS = ["recent", "oldest", "viewed", "title", "duration", "progress"]


class MainWindow(QMainWindow):
    def __init__(self, db: Database, parent: QWidget | None = None):
        super().__init__(parent)
        self.db = db
        self.settings = db.get_settings()
        set_language(str(self.settings.get("language") or "et"))
        self.theme_key = str(self.settings.get("theme") or "system")
        self.sort_key = str(self.settings.get("sort") or "recent")
        if self.sort_key not in SORT_OPTIONS:
            self.sort_key = "recent"
        self.view_mode = str(self.settings.get("view_mode") or "cards")
        if self.view_mode not in ("cards", "list"):
            self.view_mode = "cards"
        self.active_filter: tuple[str, str] = ("smart", "all")
        self.search_text = ""
        self.selected_id: int | None = None
        try:
            raw_active = self.db.get_setting("last_active_bookmark_id", None)
            self._last_active_id: int | None = int(raw_active) if raw_active not in (None, "") else None
        except (TypeError, ValueError):
            self._last_active_id = None
        self.all_bookmarks: list[dict[str, Any]] = []
        self.displayed: list[dict[str, Any]] = []
        self.cards: dict[int, BookmarkCard] = {}
        self.recent_cards: dict[int, RecentCard] = {}
        self.player: PlayerDialog | None = None
        self.tray: QSystemTrayIcon | None = None
        self._closing = False
        self._dismissed_clip = str(self.db.get_setting("dismissed_clipboard_url", "") or "")
        self._shortcuts: list = []
        self._progress: QProgressDialog | None = None
        self._pending_updates: set[int] = set()
        self._playback_timer = QTimer(self)
        self._playback_timer.setSingleShot(True)
        self._playback_timer.setInterval(700)
        self._playback_timer.timeout.connect(self._flush_playback_updates)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._apply_search)
        self._availability_timer = QTimer(self)
        self._availability_timer.setSingleShot(True)
        self._availability_timer.setInterval(900)
        self._availability_timer.timeout.connect(self._start_availability_checks)
        self._availability_busy = False
        self._availability_queue: list[tuple[int, str, str]] = []
        self._pending_sidebar_sizes: list[int] | None = None
        self._sidebar_sizes_timer = QTimer(self)
        self._sidebar_sizes_timer.setSingleShot(True)
        self._sidebar_sizes_timer.setInterval(350)
        self._sidebar_sizes_timer.timeout.connect(self._save_sidebar_sizes_now)

        self.thumbs = ThumbnailCache(db, self)
        self.setWindowIcon(theme.make_app_icon())
        self.setWindowTitle(APP_NAME)
        self.resize(1380, 860)
        self.setMinimumSize(1020, 640)
        self.setAcceptDrops(True)
        self._build_ui()
        self._setup_shortcuts()
        self._setup_tray()
        startup_target = self._last_viewed_id(self.db.list_bookmarks())
        if startup_target is None:
            startup_target = self._last_active_id
        self.refresh(startup_target)
        QTimer.singleShot(80, self._scroll_to_selected)
        QTimer.singleShot(900, self._check_clipboard)
        self._schedule_availability_checks(1200)
        # Qt emits an initial clipboard dataChanged during startup on some
        # platforms (Wayland/X11). Ignore those first signals so a persisted
        # dismissal is not cleared just because the app started.
        self._clipboard_ready = False
        self._clipboard_ignore_until = time.monotonic() + 0.8
        try:
            QGuiApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)
        except Exception:  # noqa: BLE001
            pass

    # ---------------- UI construction ----------------
    def _build_ui(self) -> None:
        theme.apply_theme(QApplication.instance(), self.theme_key)
        self._build_menus()

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top bar
        topbar = QFrame(central)
        topbar.setObjectName("TopBar")
        top_lay = QHBoxLayout(topbar)
        top_lay.setContentsMargins(14, 8, 14, 8)
        top_lay.setSpacing(10)
        brand_icon = QLabel(topbar)
        brand_icon.setPixmap(theme.make_app_icon(128).pixmap(24, 24))
        top_lay.addWidget(brand_icon)
        brand = QLabel(tr("app_title"), topbar)
        brand.setObjectName("AppTitle")
        top_lay.addWidget(brand)
        top_lay.addSpacing(8)
        self.search_input = QLineEdit(topbar)
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(tr("search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setText(self.search_text)
        self.search_input.textChanged.connect(self._on_search_text)
        self.search_input.installEventFilter(self)
        top_lay.addWidget(self.search_input, 1)

        self.sort_combo = QComboBox(topbar)
        for key in SORT_OPTIONS:
            self.sort_combo.addItem(tr(f"sort_{key}"), key)
        fm = self.sort_combo.fontMetrics()
        widest = max(
            (fm.horizontalAdvance(self.sort_combo.itemText(i)) for i in range(self.sort_combo.count())),
            default=0,
        )
        self.sort_combo.setFixedWidth(max(220, widest + 66))
        idx = self.sort_combo.findData(self.sort_key)
        self.sort_combo.setCurrentIndex(max(0, idx))
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        top_lay.addWidget(self.sort_combo)

        self.view_btn = QToolButton(topbar)
        self.view_btn.setObjectName("ViewButton")
        self.view_btn.setCheckable(True)
        self.view_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.view_btn.setIconSize(QSize(18, 18))
        self.view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_view_button()
        self.view_btn.clicked.connect(self._on_view_toggled)
        top_lay.addWidget(self.view_btn)

        self.add_btn_top = QPushButton(" " + tr("btn_add"), topbar)
        self.add_btn_top.setProperty("accent", "true")
        self.add_btn_top.setIconSize(QSize(16, 16))
        self.add_btn_top.setIcon(theme.plus_icon("on_accent"))
        self.add_btn_top.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn_top.clicked.connect(self.open_add_dialog)
        top_lay.addWidget(self.add_btn_top)

        self.settings_btn = QToolButton(topbar)
        self.settings_btn.setObjectName("SettingsButton")
        self.settings_btn.setText("⚙")
        self.settings_btn.setToolTip(tr("btn_settings"))
        self.settings_btn.setFixedSize(36, 36)
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.clicked.connect(lambda: self.open_settings(0))
        top_lay.addWidget(self.settings_btn)
        root.addWidget(topbar)

        # Splitter with three panes
        self.splitter = QSplitter(Qt.Orientation.Horizontal, central)
        root.addWidget(self.splitter, 1)

        self.sidebar = Sidebar(self.splitter)
        self.sidebar.filter_changed.connect(self._on_filter_changed)
        self.sidebar.add_category_requested.connect(self._on_add_category)
        self.sidebar.rename_category_requested.connect(self._on_rename_category)
        self.sidebar.delete_category_requested.connect(self._on_delete_category)
        self.sidebar.section_sizes_changed.connect(self._on_sidebar_sizes_changed)
        saved_sidebar_sizes = self.db.get_setting("sidebar_section_sizes", None)
        if isinstance(saved_sidebar_sizes, (list, tuple)):
            self.sidebar.set_section_sizes(saved_sidebar_sizes)
        self.splitter.addWidget(self.sidebar)

        center = QWidget(self.splitter)
        center.setObjectName("CenterPane")
        center_lay = QVBoxLayout(center)
        center_lay.setContentsMargins(14, 10, 14, 10)
        center_lay.setSpacing(8)

        self.clip_bar = QFrame(center)
        self.clip_bar.setObjectName("ClipBar")
        clip_lay = QHBoxLayout(self.clip_bar)
        clip_lay.setContentsMargins(12, 7, 10, 7)
        clip_lay.setSpacing(8)
        self.clip_label = QLabel("", self.clip_bar)
        self.clip_label.setTextFormat(Qt.TextFormat.PlainText)
        clip_lay.addWidget(self.clip_label, 1)
        self.clip_add_btn = QPushButton(tr("clip_add"), self.clip_bar)
        self.clip_add_btn.setProperty("accent", "true")
        self.clip_add_btn.clicked.connect(self._on_clip_add)
        clip_lay.addWidget(self.clip_add_btn)
        self.clip_dismiss_btn = QPushButton(tr("clip_dismiss"), self.clip_bar)
        self.clip_dismiss_btn.clicked.connect(self._on_clip_dismiss)
        clip_lay.addWidget(self.clip_dismiss_btn)
        self.clip_bar.setVisible(False)
        center_lay.addWidget(self.clip_bar)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(2, 0, 2, 0)
        self.header_title = QLabel(tr("header_all_bookmarks"), center)
        self.header_title.setObjectName("PageTitle")
        header_row.addWidget(self.header_title)
        self.count_label = QLabel("", center)
        self.count_label.setObjectName("MutedSmall")
        header_row.addWidget(self.count_label)
        header_row.addStretch(1)
        center_lay.addLayout(header_row)

        # Recently viewed shelf (shown on the main All view)
        self.recent_shelf = QWidget(center)
        shelf_root = QVBoxLayout(self.recent_shelf)
        shelf_root.setContentsMargins(0, 0, 0, 2)
        shelf_root.setSpacing(2)
        shelf_head = QHBoxLayout()
        shelf_head.setContentsMargins(2, 0, 2, 0)
        self.recent_title = QLabel(tr("recent_shelf_title"), self.recent_shelf)
        self.recent_title.setObjectName("SectionHeader")
        shelf_head.addWidget(self.recent_title)
        shelf_head.addStretch(1)
        shelf_root.addLayout(shelf_head)
        self.recent_scroll = QScrollArea(self.recent_shelf)
        self.recent_scroll.setWidgetResizable(True)
        self.recent_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.recent_scroll.setFixedHeight(186)
        self.recent_container = QWidget(self.recent_scroll)
        self.recent_layout = QHBoxLayout(self.recent_container)
        self.recent_layout.setContentsMargins(2, 2, 6, 4)
        self.recent_layout.setSpacing(10)
        self.recent_layout.addStretch(1)
        self.recent_scroll.setWidget(self.recent_container)
        shelf_root.addWidget(self.recent_scroll)
        self.recent_shelf.setVisible(False)
        center_lay.addWidget(self.recent_shelf)

        self.center_stack = QStackedWidget(center)
        center_lay.addWidget(self.center_stack, 1)

        # Empty / filtered page
        empty_page = QWidget(self.center_stack)
        el = QVBoxLayout(empty_page)
        el.setContentsMargins(30, 30, 30, 30)
        el.addStretch(1)
        self.empty_title = QLabel("", empty_page)
        self.empty_title.setObjectName("EmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_title)
        self.empty_text = QLabel("", empty_page)
        self.empty_text.setObjectName("EmptyText")
        self.empty_text.setWordWrap(True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_text)
        el.addSpacing(8)
        self.empty_btn = QPushButton("", empty_page)
        self.empty_btn.setProperty("accent", "true")
        self.empty_btn.clicked.connect(self._on_empty_action)
        el.addWidget(self.empty_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        el.addStretch(1)
        self.center_stack.addWidget(empty_page)

        # Cards scroll page
        self.cards_scroll = QScrollArea(self.center_stack)
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_container = QWidget(self.cards_scroll)
        self.cards_layout = CardGridLayout(
            self.cards_container, min_column_width=270, max_column_width=420,
            h_spacing=12, v_spacing=12,
        )
        self.cards_layout.setContentsMargins(2, 2, 6, 12)
        self.cards_layout.list_mode = self.view_mode == "list"
        self.cards_scroll.setWidget(self.cards_container)
        self.center_stack.addWidget(self.cards_scroll)
        self.center_stack.setCurrentIndex(0)
        self.splitter.addWidget(center)

        self.detail = DetailPanel(self.thumbs, self.splitter)
        self.detail.play_requested.connect(self._on_detail_play)
        self.detail.open_external_requested.connect(self._open_external_by_id)
        self.detail.edit_requested.connect(self._on_edit)
        self.detail.delete_requested.connect(self._on_delete)
        self.detail.favorite_toggled.connect(self._on_toggle_favorite)
        self.detail.watched_toggled.connect(self._on_toggle_watched)
        self.detail.notes_changed.connect(self._on_notes_changed)
        self.detail.tags_changed.connect(self._on_tags_changed)
        self.detail.timestamp_added.connect(self._on_timestamp_added)
        self.detail.timestamp_deleted.connect(self._on_timestamp_deleted)
        self.splitter.addWidget(self.detail)

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([235, 715, 430])
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setCollapsible(2, False)

        self.setStatusBar(QStatusBar(self))
        self.statusBar().showMessage(tr("app_tagline"), 4000)

    def _update_view_button(self) -> None:
        if self.view_mode == "cards":
            self.view_btn.setIcon(theme.view_icon("cards"))
            self.view_btn.setText(" " + tr("view_cards"))
            self.view_btn.setToolTip(tr("view_list"))
        else:
            self.view_btn.setIcon(theme.view_icon("list"))
            self.view_btn.setText(" " + tr("view_list"))
            self.view_btn.setToolTip(tr("view_cards"))

    def _build_menus(self) -> None:
        bar = self.menuBar()
        old_menus = [a.menu() for a in bar.actions() if a.menu() is not None]
        bar.clear()
        for old in old_menus:
            old.deleteLater()
        menu_file = bar.addMenu(tr("menu_file"))
        act_add = QAction(tr("action_add"), menu_file)
        act_add.setShortcut(QKeySequence("Ctrl+N"))
        act_add.triggered.connect(self.open_add_dialog)
        menu_file.addAction(act_add)
        act_import_legacy = QAction(tr("action_import_legacy"), menu_file)
        act_import_legacy.triggered.connect(self._on_import_legacy_menu)
        menu_file.addAction(act_import_legacy)
        menu_file.addSeparator()
        act_backup = QAction(tr("action_backup"), menu_file)
        act_backup.triggered.connect(lambda: self.open_settings(2))
        menu_file.addAction(act_backup)
        menu_file.addSeparator()
        act_quit = QAction(tr("action_quit"), menu_file)
        act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self.close)
        menu_file.addAction(act_quit)

        menu_view = bar.addMenu(tr("menu_view"))
        act_refresh = QAction(tr("btn_refresh"), menu_view)
        act_refresh.setShortcut(QKeySequence("F5"))
        act_refresh.triggered.connect(lambda: self.refresh(self.selected_id))
        menu_view.addAction(act_refresh)
        act_check = QAction(tr("action_check_links"), menu_view)
        act_check.triggered.connect(lambda: self.open_settings(2))
        menu_view.addAction(act_check)
        menu_view.addSeparator()
        act_settings = QAction(tr("action_settings"), menu_view)
        act_settings.setShortcut(QKeySequence("Ctrl+,"))
        act_settings.triggered.connect(lambda: self.open_settings(0))
        menu_view.addAction(act_settings)

        menu_help = bar.addMenu(tr("menu_help"))
        act_shortcuts = QAction(tr("action_shortcuts"), menu_help)
        act_shortcuts.triggered.connect(self._show_shortcuts)
        menu_help.addAction(act_shortcuts)
        act_about = QAction(tr("action_about"), menu_help)
        act_about.triggered.connect(self._show_about)
        menu_help.addAction(act_about)

    def _setup_shortcuts(self) -> None:
        from PySide6.QtGui import QShortcut

        for old in self._shortcuts:
            try:
                old.setEnabled(False)
                old.deleteLater()
            except RuntimeError:
                pass
        self._shortcuts = []
        sc = QShortcut(QKeySequence("Ctrl+F"), self)
        sc.activated.connect(self._focus_search)
        self._shortcuts.append(sc)
        for i, key in enumerate(SMART_ORDER[:8]):
            sc = QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self)
            sc.activated.connect(lambda k=key: self._select_smart(k))
            self._shortcuts.append(sc)
        sc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        sc.activated.connect(self._on_escape)
        self._shortcuts.append(sc)

    def _setup_tray(self) -> None:
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(theme.make_app_icon(), self)
            menu = QMenu(tray)
            act_show = menu.addAction(tr("app_title"))
            act_show.triggered.connect(self._show_window)
            act_add = menu.addAction(tr("action_add"))
            act_add.triggered.connect(self._tray_add)
            act_settings = menu.addAction(tr("action_settings"))
            act_settings.triggered.connect(lambda: self.open_settings(0))
            menu.addSeparator()
            act_quit = menu.addAction(tr("action_quit"))
            act_quit.triggered.connect(self.close)
            tray.setContextMenu(menu)
            tray.setToolTip(APP_NAME)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self.tray = tray
            self._tray_menu = menu  # keep ref
        except Exception:  # noqa: BLE001
            self.tray = None

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_add(self) -> None:
        self._show_window()
        self.open_add_dialog()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_window()

    # ---------------- data / filtering / refreshing ----------------
    def _matches_search(self, b: dict[str, Any], q: str) -> bool:
        parts = [
            str(b.get("title") or ""), str(b.get("channel_title") or ""),
            str(b.get("description") or ""), str(b.get("notes") or ""),
            str(b.get("url") or ""), str(b.get("category") or ""),
            " ".join(str(t) for t in (b.get("tags") or [])),
            " ".join(str(k) for k in (b.get("keywords") or [])),
            str(b.get("video_id") or ""),
        ]
        return q in "\n".join(parts).lower()

    def _sort_books(self, books: list[dict[str, Any]]) -> list[dict[str, Any]]:
        key = self.sort_key
        if key == "oldest":
            return sorted(books, key=lambda b: str(b.get("created_at") or ""))
        if key == "viewed":
            return sorted(books, key=lambda b: str(b.get("last_viewed_at") or ""), reverse=True)
        if key == "title":
            return sorted(books, key=lambda b: str(b.get("title") or "").lower())
        if key == "duration":
            return sorted(books, key=lambda b: int(b.get("duration") or 0), reverse=True)
        if key == "progress":
            def progress_key(b: dict[str, Any]) -> tuple[float, float]:
                # Only actively in-progress bookmarks have meaningful progress;
                # finished/watched or effectively-at-end items sort as 0.
                if not is_in_progress(b):
                    return (0.0, 0.0)
                return (progress_ratio(b), float(b.get("start_at") or 0))
            return sorted(books, key=progress_key, reverse=True)
        return sorted(books, key=lambda b: str(b.get("created_at") or ""), reverse=True)

    def filtered_bookmarks(self) -> list[dict[str, Any]]:
        books = list(self.all_bookmarks)
        q = self.search_text.strip().lower()
        if q:
            books = [b for b in books if self._matches_search(b, q)]
        else:
            kind, value = self.active_filter
            if kind == "smart":
                if value == "all":
                    pass
                elif value == "progress":
                    books = [b for b in books if is_in_progress(b)]
                elif value == "favorites":
                    books = [b for b in books if b.get("favorite")]
                elif value == "watched":
                    books = [b for b in books if b.get("watched")]
                elif value == "unwatched":
                    books = [b for b in books if not b.get("watched")]
                elif value == "playlists":
                    books = [b for b in books if b.get("kind") == "playlist" or b.get("list_id")]
                elif value == "links":
                    books = [b for b in books if b.get("kind") in ("link", "media")]
                elif value == "recent":
                    books = self._sort_books(books)[:20]
            elif kind == "category":
                books = [b for b in books if str(b.get("category") or "") == value]
            elif kind == "tag":
                books = [b for b in books if value in [str(t) for t in (b.get("tags") or [])]]
        return self._sort_books(books)

    def refresh(self, select_id: int | None = None, reset_scroll: bool = False) -> None:
        if self._closing:
            return
        if hasattr(self, "detail"):
            self.detail.flush_pending()
        scroll_val = 0 if reset_scroll else self.cards_scroll.verticalScrollBar().value()
        self.all_bookmarks = self.db.list_bookmarks()
        self.sidebar.refresh_theme()
        self.sidebar.set_data(self.all_bookmarks, self.db.get_categories(), self.db.get_tags(), self.active_filter)
        self.displayed = self.filtered_bookmarks()
        clear_layout(self.cards_layout)
        self.cards_layout.list_mode = self.view_mode == "list"
        self.cards = {}
        self._update_header()
        self._update_recent_shelf()

        # Keep the active bookmark across sidebar/filter/search changes; only an
        # explicit card click or a deleted bookmark changes the active item.
        active_id = select_id if select_id is not None else self.selected_id
        active_bookmark = (
            self.db.get_bookmark(int(active_id)) if active_id is not None else None
        )
        if active_bookmark is None:
            fallback_id = self._last_viewed_id(self.all_bookmarks)
            if fallback_id is None and self.displayed:
                fallback_id = int(self.displayed[0]["id"])
            if fallback_id is not None:
                active_bookmark = self.db.get_bookmark(fallback_id)

        if not self.displayed:
            self._update_empty_state()
            self.center_stack.setCurrentIndex(0)
            if active_bookmark is not None:
                bid = int(active_bookmark["id"])
                self.selected_id = bid
                self.detail.set_bookmark(active_bookmark, self.db.timestamps(bid))
            else:
                self.selected_id = None
                self.detail.set_bookmark(None)
            return
        self.center_stack.setCurrentIndex(1)
        for b in self.displayed:
            card = BookmarkCard(b, self.thumbs, self.view_mode, self.cards_container)
            bid = int(b["id"])
            card.clicked.connect(self.select_bookmark)
            card.double_clicked.connect(lambda bid_: self._on_card_double_click(bid_))
            self.cards_layout.addWidget(card)
            self.cards[bid] = card
        self.cards_layout.invalidate()
        self.cards_container.updateGeometry()
        self.cards_layout.activate()
        if active_bookmark is not None:
            active_bid = int(active_bookmark["id"])
            if active_bid in self.cards:
                self.select_bookmark(active_bid)
            else:
                self.selected_id = active_bid
                self._remember_active(active_bid)
                self.detail.set_bookmark(active_bookmark, self.db.timestamps(active_bid))
        else:
            self.select_bookmark(int(self.displayed[0]["id"]))
        QTimer.singleShot(0, lambda: self.cards_scroll.verticalScrollBar().setValue(scroll_val))

    def _refresh_for_view_change(self) -> None:
        # Every sidebar/search view change starts from the top with the first row.
        self.refresh(reset_scroll=True)

    def _last_viewed_id(self, books: list[dict[str, Any]] | None = None) -> int | None:
        source = self.all_bookmarks if books is None else books
        candidates = [
            b for b in source
            if str(b.get("last_viewed_at") or "").strip()
        ]
        if not candidates:
            return None
        latest = max(
            candidates,
            key=lambda b: parse_iso_dt(str(b.get("last_viewed_at") or ""))
            or datetime.min.replace(tzinfo=timezone.utc),
        )
        return int(latest["id"])

    def _update_recent_shelf(self) -> None:
        clear_layout(self.recent_layout)
        self.recent_cards = {}
        self.recent_active_id: int | None = None
        if self.search_text.strip():
            self.recent_shelf.setVisible(False)
            return
        recent = [
            b for b in self.all_bookmarks
            if str(b.get("last_viewed_at") or "").strip()
        ]
        recent.sort(
            key=lambda b: parse_iso_dt(str(b.get("last_viewed_at") or ""))
            or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        recent = recent[:12]
        if not recent:
            self.recent_shelf.setVisible(False)
            return
        self.recent_active_id = int(recent[0]["id"])
        for b in recent:
            card = RecentCard(b, self.thumbs, self.recent_container)
            bid = int(b["id"])
            card.clicked.connect(self.select_bookmark)
            card.double_clicked.connect(lambda bid_: self._on_card_double_click(bid_))
            if bid == self.recent_active_id:
                card.set_selected(True)
            self.recent_layout.addWidget(card)
            self.recent_cards[bid] = card
        self.recent_layout.addStretch(1)
        self.recent_shelf.setVisible(True)
        self.recent_scroll.horizontalScrollBar().setValue(0)

    def _sync_recent_active(self) -> None:
        active = self._last_viewed_id()
        self.recent_active_id = active
        for bid, card in self.recent_cards.items():
            card.set_selected(bid == active)

    def _update_header(self) -> None:
        if self.search_text.strip():
            self.header_title.setText(tr("header_search", q=self.search_text.strip()))
            self.count_label.setText(
                tr("count_items", n=len(self.displayed)) + "  ·  " + tr("search_scope_all")
            )
            return
        kind, value = self.active_filter
        if kind == "smart":
            if value == "all":
                title = tr("header_all_bookmarks")
            else:
                title = tr(f"col_{value}")
        elif kind == "category":
            title = value
        elif kind == "tag":
            title = "#" + value
        else:
            title = tr("header_all_bookmarks")
        self.header_title.setText(title)
        self.count_label.setText(tr("count_items", n=len(self.displayed)))

    def _update_empty_state(self) -> None:
        if not self.all_bookmarks:
            self.empty_title.setText(tr("empty_title"))
            self.empty_text.setText(tr("empty_text"))
            self.empty_btn.setText(tr("empty_add"))
        else:
            self.empty_title.setText(tr("empty_filter_title"))
            self.empty_text.setText(tr("empty_filter_text"))
            self.empty_btn.setText(tr("clear_filter"))

    def _update_toolbar_state(self) -> None:
        idx = self.sort_combo.findData(self.sort_key)
        if idx >= 0:
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(idx)
            self.sort_combo.blockSignals(False)
        self._update_view_button()

    def _on_sidebar_sizes_changed(self, sizes: list) -> None:
        try:
            values = [int(s) for s in sizes]
        except (TypeError, ValueError):
            return
        if len(values) != 3 or any(v <= 20 for v in values):
            return
        self._pending_sidebar_sizes = values
        self._sidebar_sizes_timer.start()

    def _save_sidebar_sizes_now(self) -> None:
        sizes = self._pending_sidebar_sizes
        if sizes is None and hasattr(self, "sidebar"):
            sizes = self.sidebar.section_sizes()
        if not isinstance(sizes, (list, tuple)) or len(sizes) != 3:
            return
        values = [int(s) for s in sizes]
        if any(v <= 20 for v in values):
            return
        self._pending_sidebar_sizes = None
        try:
            if self.db.get_setting("sidebar_section_sizes", None) != values:
                self.db.set_setting("sidebar_section_sizes", values)
        except Exception:  # noqa: BLE001
            pass

    # ---------------- selection / detail ----------------
    def _remember_active(self, bookmark_id: int) -> None:
        bid = int(bookmark_id)
        if self._last_active_id == bid:
            return
        self._last_active_id = bid
        try:
            self.db.set_setting("last_active_bookmark_id", bid)
        except Exception:  # noqa: BLE001
            pass

    def _scroll_to_selected(self) -> None:
        if self._closing or self.selected_id is None:
            return
        card = self.cards.get(int(self.selected_id))
        if card is not None:
            self.cards_scroll.ensureWidgetVisible(card, 0, 80)

    def select_bookmark(self, bookmark_id: int) -> None:
        bookmark_id = int(bookmark_id)
        for bid, card in self.cards.items():
            card.set_selected(bid == bookmark_id)
        self.selected_id = bookmark_id
        b = self.db.get_bookmark(bookmark_id)
        if b is None:
            self.selected_id = None
            self.detail.set_bookmark(None)
            return
        self._remember_active(bookmark_id)
        self.detail.set_bookmark(b, self.db.timestamps(bookmark_id))

    def _on_card_double_click(self, bookmark_id: int) -> None:
        self.select_bookmark(bookmark_id)
        self.play_bookmark(bookmark_id, None)

    def _on_detail_play(self, bookmark_id: int, seconds: float) -> None:
        self.play_bookmark(bookmark_id, None if seconds < 0 else float(seconds))

    def _dispose_player(self) -> None:
        player = self.player
        self.player = None
        self._pending_updates.clear()
        if player is None:
            return
        try:
            player.blockSignals(True)
        except RuntimeError:
            pass
        try:
            player.close()
        except RuntimeError:
            pass
        try:
            player.deleteLater()
        except RuntimeError:
            pass

    def play_bookmark(self, bookmark_id: int, start_seconds: float | None = None) -> None:
        bookmark_id = int(bookmark_id)
        b = self.db.get_bookmark(bookmark_id)
        if not b:
            return
        kind = b.get("kind")
        if kind == "link":
            reason = str(b.get("unavailable_reason") or "").strip()
            if reason:
                QMessageBox.information(self, tr("player_unavailable_title"), reason)
                return
            self._open_external_by_id(bookmark_id)
            return
        self.select_bookmark(bookmark_id)
        self._remember_active(bookmark_id)
        self.detail.flush_pending()
        if self.player is None:
            self.player = PlayerDialog(self.db, self)
            self.player.bookmark_updated.connect(self._on_player_bookmark_updated)
            self.player.quota_changed.connect(self._on_quota_changed)
            self.player.library_changed.connect(self._on_player_library_changed)
            self.player.closed.connect(self._on_player_closed)
        self.player.open_bookmark(bookmark_id, start_seconds)

    def _open_external_by_id(self, bookmark_id: int) -> None:
        b = self.db.get_bookmark(bookmark_id)
        if b and b.get("url"):
            QDesktopServices.openUrl(QUrl(str(b["url"])))

    def _on_edit(self, bookmark_id: int) -> None:
        b = self.db.get_bookmark(bookmark_id)
        if not b:
            return
        dlg = EditDialog(b, self.db.get_categories(), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.db.update_bookmark(bookmark_id, **dlg.updates)
            self.refresh(bookmark_id)

    def _on_delete(self, bookmark_id: int) -> None:
        b = self.db.get_bookmark(bookmark_id)
        if not b:
            return
        answer = QMessageBox.question(
            self, tr("confirm_delete_title"),
            tr("confirm_delete_text", title=str(b.get("title") or b.get("url") or "")),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.player and self.player.current and int(self.player.current.get("id") or 0) == bookmark_id:
            self.player.close()
        self.db.delete_bookmark(bookmark_id)
        self.statusBar().showMessage(tr("status_deleted"), 4000)
        self.selected_id = None
        self.refresh()

    def _on_toggle_favorite(self, bookmark_id: int) -> None:
        b = self.db.get_bookmark(bookmark_id)
        if not b:
            return
        self.db.update_bookmark(bookmark_id, favorite=0 if b.get("favorite") else 1)
        self.refresh(bookmark_id)

    def _on_toggle_watched(self, bookmark_id: int) -> None:
        b = self.db.get_bookmark(bookmark_id)
        if not b:
            return
        if b.get("watched"):
            self.db.update_bookmark(bookmark_id, watched=0)
        else:
            self.db.update_bookmark(bookmark_id, watched=1, start_at=0.0)
        self.refresh(bookmark_id)

    def _on_notes_changed(self, bookmark_id: int, text: str) -> None:
        self.db.update_bookmark(bookmark_id, notes=text)
        self.statusBar().showMessage(tr("notes_saved"), 1500)

    def _on_tags_changed(self, bookmark_id: int, tags: list) -> None:
        self.db.update_bookmark(bookmark_id, tags=tags)
        self.statusBar().showMessage(tr("tags_saved"), 1500)
        self.refresh(bookmark_id)

    def _on_timestamp_added(self, bookmark_id: int, seconds: float, label: str) -> None:
        self.db.add_timestamp(bookmark_id, seconds, label)
        self.detail.set_timestamps(self.db.timestamps(bookmark_id))
        self.statusBar().showMessage(
            tr("timestamp_added", time=format_duration(seconds), label=label), 3000
        )

    def _on_timestamp_deleted(self, timestamp_id: int) -> None:
        self.db.delete_timestamp(timestamp_id)
        if self.selected_id:
            self.detail.set_timestamps(self.db.timestamps(self.selected_id))

    # ---------------- sidebar / search / filter handlers ----------------
    def _on_filter_changed(self, kind: str, value: str) -> None:
        self.active_filter = (kind, value)
        if self.search_text:
            self.search_text = ""
            self.search_input.blockSignals(True)
            self.search_input.clear()
            self.search_input.blockSignals(False)
        self._refresh_for_view_change()

    def _select_smart(self, key: str) -> None:
        self.sidebar.select_filter("smart", key)
        self._on_filter_changed("smart", key)

    def _on_search_text(self, text: str) -> None:
        self.search_text = text
        self._search_timer.start()

    def _apply_search(self) -> None:
        self._refresh_for_view_change()

    def _focus_search(self) -> None:
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _on_escape(self) -> None:
        if self.search_input.hasFocus() and self.search_input.text():
            self.search_input.clear()
        elif self.search_text:
            self.search_input.clear()

    def _on_sort_changed(self) -> None:
        self.sort_key = str(self.sort_combo.currentData() or "recent")
        self.db.set_setting("sort", self.sort_key)
        self.refresh(self.selected_id)

    def _on_view_toggled(self) -> None:
        self.view_mode = "list" if self.view_mode == "cards" else "cards"
        self.db.set_setting("view_mode", self.view_mode)
        self._update_view_button()
        self.refresh(self.selected_id)

    def _on_empty_action(self) -> None:
        if not self.all_bookmarks:
            self.open_add_dialog()
            return
        self.search_text = ""
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self.active_filter = ("smart", "all")
        self.sidebar.select_filter("smart", "all")
        self._refresh_for_view_change()

    # ---------------- category actions ----------------
    def _on_add_category(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, tr("add_category"), tr("category_name"))
        if ok and name.strip():
            self.db.add_category(name.strip())
            self.refresh(self.selected_id)

    def _on_rename_category(self, old: str) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, tr("detail_edit"), tr("category_name"), text=old)
        if ok and name.strip() and name.strip() != old:
            self.db.rename_category(old, name.strip())
            if self.active_filter == ("category", old):
                self.active_filter = ("category", name.strip())
            self.refresh(self.selected_id)

    def _prompt_nonempty_category(self, name: str, count: int) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("category_delete_title"))
        box.setText(tr("category_not_empty", name=name, n=count))
        box.setInformativeText(tr("category_not_empty_hint"))
        move_btn = box.addButton(tr("category_move_button"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("btn_cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is move_btn

    def _choose_category_target(self, name: str) -> str | None:
        from PySide6.QtWidgets import QInputDialog

        targets = [c for c in self.db.get_categories() if c != name]
        if not targets:
            QMessageBox.information(self, tr("info_title"), tr("category_no_target"))
            return None
        target, ok = QInputDialog.getItem(
            self, tr("category_move_title"), tr("category_move_to"), targets, 0, False
        )
        if not ok or not target:
            return None
        return str(target)

    def _on_delete_category(self, name: str) -> None:
        count = sum(
            1 for b in self.db.list_bookmarks()
            if str(b.get("category") or "") == name
        )
        if count > 0:
            if not self._prompt_nonempty_category(name, count):
                return
            target = self._choose_category_target(name)
            if not target:
                return
            moved = self.db.rename_category(name, target)
            if self.active_filter == ("category", name):
                self.active_filter = ("category", target)
            self.refresh(self.selected_id)
            self.statusBar().showMessage(
                tr("category_moved", n=moved, name=name, target=target), 6000
            )
            return
        answer = QMessageBox.question(
            self, tr("category_delete_title"), tr("category_delete_confirm", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self.db.remove_category(name):
            QMessageBox.information(self, tr("info_title"), tr("category_not_empty_hint"))
            return
        if self.active_filter == ("category", name):
            self.active_filter = ("smart", "all")
        self.refresh(self.selected_id)

    # ---------------- add / import ----------------
    def open_add_dialog(self, prefill: str = "") -> None:
        dlg = AddDialog(self.db, prefill, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.add_urls(dlg.urls, dlg.category, dlg.tags, dlg.notes, dlg.fetch_metadata)

    def add_urls(self, urls: list[str], category: str = "", tags: list[str] | None = None,
                 notes: str = "", fetch_meta: bool = True) -> None:
        if not urls:
            return
        self.detail.flush_pending()
        tags = list(tags or [])
        added: list[tuple[int, dict[str, Any]]] = []
        skipped = 0
        for raw_url in urls:
            desc = detect_url(raw_url)
            url = desc["url"]
            existing = self.db.get_bookmark_by_url(url)
            if not existing and desc.get("video_id"):
                existing = self.db.find_by_video_id(str(desc["video_id"]))
            if existing:
                skipped += 1
                continue
            kind = desc.get("kind") or "link"
            if kind not in ("video", "playlist", "media", "link"):
                kind = "link"
            data = {
                "kind": kind,
                "url": url,
                "title": metadata.guess_title(desc, url),
                "category": category,
                "notes": notes,
                "tags": tags,
                "video_id": desc.get("video_id") or "",
                "list_id": desc.get("list_id") or "",
                "start_at": float(desc.get("start_seconds") or 0),
                "keywords": [],
                "source": "manual",
            }
            bid, created = self.db.add_bookmark(data)
            if created:
                added.append((bid, desc))
            else:
                skipped += 1
        self.refresh(added[0][0] if added else self.selected_id)
        if not added:
            self.statusBar().showMessage(tr("add_duplicate"), 4000)
            return
        self._select_smart("all") if self.active_filter != ("smart", "all") and not self.search_text else None
        if not fetch_meta or paths.offline_mode():
            self._finish_add(added, skipped, failed=0)
            return
        self._run_enrich_queue(added, skipped)

    def _run_enrich_queue(self, added: list[tuple[int, dict[str, Any]]], skipped: int) -> None:
        progress = QProgressDialog(
            tr("add_processing", i=1, n=len(added)), "", 0, len(added), self
        )
        progress.setWindowTitle(tr("add_title"))
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        progress.show()
        self._progress = progress
        failed_count = 0

        def process_index(index: int) -> None:
            if self._closing:
                progress.close()
                self._progress = None
                return
            if index >= len(added):
                progress.setValue(len(added))
                progress.close()
                self._progress = None
                self._finish_add(added, skipped, failed_count)
                return
            progress.setLabelText(tr("add_processing", i=index + 1, n=len(added)))
            progress.setValue(index)
            bid, _desc = added[index]
            b = self.db.get_bookmark(bid)
            if not b:
                process_index(index + 1)
                return

            def done(updates: Any) -> None:
                nonlocal failed_count
                if updates and isinstance(updates, dict):
                    self.db.update_bookmark(bid, **updates)
                    updated = self.db.get_bookmark(bid)
                    if updated:
                        card = self.cards.get(bid)
                        if card:
                            card.refresh(updated)
                        if self.selected_id == bid and updated:
                            self.detail.set_bookmark(updated, self.db.timestamps(bid))
                        # trigger thumbnail download
                        self.thumbs.ensure(updated)
                else:
                    failed_count += 1
                process_index(index + 1)

            def failed(_err: str) -> None:
                nonlocal failed_count
                failed_count += 1
                process_index(index + 1)

            def do_work(buf):
                return metadata.enrich_bookmark_data(b, buf, True)

            try:
                run_async_buffered(
                    self.db, do_work, on_result=done, on_error=failed
                )
            except Exception as exc:  # noqa: BLE001
                failed(str(exc))

        process_index(0)

    def _finish_add(self, added: list[tuple[int, dict[str, Any]]], skipped: int, failed: int) -> None:
        if self._progress is not None:
            try:
                self._progress.close()
            finally:
                self._progress = None
        self._schedule_availability_checks(600)
        self.all_bookmarks = self.db.list_bookmarks()
        if added:
            self.selected_id = added[0][0]
        self.refresh(self.selected_id)
        msg = tr("add_done_text", added=len(added), skipped=skipped).replace("\n", " ")
        if failed:
            msg += "  " + tr("add_failed_items")
        self.statusBar().showMessage(msg, 8000)
        if any(d.get("kind") == "video" for _, d in added):
            pass

    def _on_import_legacy_menu(self) -> None:
        res = import_legacy_dump(self.db)
        if res.get("ok"):
            self.settings = self.db.get_settings()
            self._apply_loaded_settings()
            self.refresh()
            self.statusBar().showMessage(
                tr("status_imported", added=res.get("added", 0), skipped=res.get("skipped", 0)), 6000
            )
        else:
            QMessageBox.warning(self, tr("error_title"), tr("data_import_failed", err=res.get("error", "")))

    # ---------------- settings ----------------
    def open_settings(self, tab: int = 0) -> None:
        old_lang = str(self.db.get_setting("language") or "et")
        old_theme = str(self.db.get_setting("theme") or "system")
        dlg = SettingsDialog(self.db, self, initial_tab=tab)
        dlg.data_changed.connect(self._on_settings_data_changed)
        dlg.exec()
        new_lang = str(self.db.get_setting("language") or "et")
        new_theme = str(self.db.get_setting("theme") or "system")
        self.settings = self.db.get_settings()
        if new_lang != old_lang:
            self.reload_for_language(new_lang)
        elif new_theme != old_theme:
            self.theme_key = new_theme
            theme.apply_theme(QApplication.instance(), self.theme_key)
            self.sidebar.refresh_theme()
            self.detail.refresh_theme()
            self.add_btn_top.setIcon(theme.plus_icon("on_accent"))
            self._update_view_button()
            self.refresh(self.selected_id)
        else:
            self._apply_loaded_settings()
            self.refresh(self.selected_id)

    def _on_settings_data_changed(self) -> None:
        self.thumbs.clear()
        self.all_bookmarks = self.db.list_bookmarks()
        self.refresh(self.selected_id)
        self._schedule_availability_checks(600)

    def _apply_loaded_settings(self) -> None:
        s = self.settings
        self.theme_key = str(s.get("theme") or "system")
        self.sort_key = str(s.get("sort") or self.sort_key)
        self.view_mode = str(s.get("view_mode") or self.view_mode)
        set_language(str(s.get("language") or "et"))
        self._update_toolbar_state()

    def reload_for_language(self, new_lang: str) -> None:
        self.db.set_setting("language", "en" if str(new_lang).lower().startswith("en") else "et")
        set_language(new_lang)
        # The player UI is built once with translated strings; discard an old
        # instance so the next open is created in the new language.
        self._dispose_player()
        state_search = self.search_text
        state_filter = self.active_filter
        state_selected = self.selected_id
        self.settings = self.db.get_settings()
        self._apply_loaded_settings()
        try:
            self.detail.flush_pending()
        except Exception:  # noqa: BLE001
            pass
        old_central = self.centralWidget()
        if old_central is not None:
            old_central.setParent(None)
            old_central.deleteLater()
        if self.tray is not None:
            old_tray = self.tray
            self.tray = None
            try:
                old_tray.hide()
                old_tray.deleteLater()
            except RuntimeError:
                pass
        self._build_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self.search_text = state_search
        self.active_filter = state_filter
        self.search_input.blockSignals(True)
        self.search_input.setText(state_search)
        self.search_input.blockSignals(False)
        self.sidebar.select_filter(*state_filter)
        self.refresh(state_selected)

    # ---------------- clipboard / drag-drop ----------------
    def _check_clipboard(self) -> None:
        if self._closing or not bool(self.db.get_setting("clipboard_suggest", True)):
            return
        try:
            text = QGuiApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            return
        urls = extract_urls(text)
        url = urls[0] if urls else ""
        if self._dismissed_clip and url != self._dismissed_clip:
            # Clipboard changed since the dismissal (possibly while the app was closed).
            self._clear_dismissed_clip()
        if not url:
            self.clip_bar.setVisible(False)
            return
        if url == self._dismissed_clip or self.db.get_bookmark_by_url(url):
            self.clip_bar.setVisible(False)
            return
        short = url if len(url) <= 70 else url[:67] + "…"
        self.clip_label.setText(f"{tr('clip_found')} {short}")
        self.clip_bar.setVisible(True)
        self._clip_url = url

    def _on_clip_add(self) -> None:
        url = getattr(self, "_clip_url", "")
        self.clip_bar.setVisible(False)
        if url:
            # Open the normal add dialog so category, tags, notes and metadata
            # options can be chosen instead of silently adding without a category.
            self.open_add_dialog(url)

    def _on_clip_dismiss(self) -> None:
        url = getattr(self, "_clip_url", "")
        self._dismissed_clip = url
        if url:
            try:
                self.db.set_setting("dismissed_clipboard_url", url)
            except Exception:  # noqa: BLE001
                pass
        self.clip_bar.setVisible(False)

    def _clear_dismissed_clip(self) -> None:
        self._dismissed_clip = ""
        try:
            if str(self.db.get_setting("dismissed_clipboard_url", "") or ""):
                self.db.set_setting("dismissed_clipboard_url", "")
        except Exception:  # noqa: BLE001
            pass

    def _on_clipboard_changed(self) -> None:
        if self._closing:
            return
        if not getattr(self, "_clipboard_ready", False):
            if time.monotonic() < getattr(self, "_clipboard_ignore_until", 0.0):
                return
            self._clipboard_ready = True
        try:
            text = QGuiApplication.clipboard().text()
        except Exception:  # noqa: BLE001
            text = ""
        urls = extract_urls(text)
        url = urls[0] if urls else ""
        if self._dismissed_clip and url == self._dismissed_clip:
            # Wayland/X11 can emit dataChanged again for the same clipboard
            # selection on focus/window changes. Keep the dismissal active.
            self.clip_bar.setVisible(False)
            return
        # A different clipboard content re-enables suggestions.
        self._clear_dismissed_clip()
        QTimer.singleShot(120, self._check_clipboard)

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.WindowActivate:
            QTimer.singleShot(150, self._check_clipboard)
            self._schedule_availability_checks(1800)
        return super().event(ev)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.search_input and ev.type() == QEvent.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape:
                self.search_input.clear()
                return True
        return super().eventFilter(obj, ev)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        md = event.mimeData()
        if md.hasText() or md.hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        md: QMimeData = event.mimeData()
        text = md.text() if md.hasText() else ""
        html_imported = False
        if md.hasUrls():
            for url in md.urls():
                if url.isLocalFile():
                    p = url.toLocalFile()
                    if p.lower().endswith((".html", ".htm")):
                        res = import_browser_html(self.db, p)
                        if res.get("ok"):
                            html_imported = True
                            self.refresh(self.selected_id)
                            self.statusBar().showMessage(
                                tr("data_import_result", added=res["added"], skipped=res["skipped"]), 6000
                            )
                    else:
                        text += "\n" + url.toString()
                else:
                    text += "\n" + url.toString()
        urls = extract_urls(text)
        if urls and not html_imported:
            self.open_add_dialog("\n".join(urls))
        event.acceptProposedAction()

    # ---------------- availability probing for cards ----------------
    def _schedule_availability_checks(self, delay_ms: int = 900) -> None:
        if self._closing or self._availability_busy or paths.offline_mode():
            return
        self._availability_timer.start(max(50, int(delay_ms)))

    def _start_availability_checks(self) -> None:
        if self._closing or self._availability_busy or paths.offline_mode():
            return
        now = datetime.now(timezone.utc)
        candidates: list[tuple[int, str, str]] = []
        for b in self.db.list_bookmarks():
            if str(b.get("unavailable_reason") or "").strip():
                continue
            kind = str(b.get("kind") or "")
            url = str(b.get("url") or "")
            if kind == "video" and b.get("video_id") and not is_rumble_video_id(str(b.get("video_id"))):
                probe_type, target = "video", str(b["video_id"])
            elif kind == "video" and is_rumble_video_id(str(b.get("video_id") or "")):
                if not url.lower().startswith(("http://", "https://")):
                    continue
                probe_type, target = "url", url
            elif kind in ("link", "media"):
                if not url.lower().startswith(("http://", "https://")):
                    continue
                probe_type, target = "url", url
            else:
                continue
            checked = parse_iso_dt(str(b.get("availability_checked_at") or ""))
            if checked is not None and (now - checked).days < 7:
                continue
            path, _url = metadata.thumbnail_target(b)
            if path is not None and path.is_file():
                continue
            candidates.append((int(b["id"]), probe_type, target))
        if not candidates:
            return
        self._availability_queue = candidates
        self._availability_busy = True
        self._probe_next_availability()

    def _probe_next_availability(self) -> None:
        if self._closing:
            self._availability_queue.clear()
            self._availability_busy = False
            return
        if not self._availability_queue:
            self._availability_busy = False
            return
        bid, probe_type, target = self._availability_queue.pop(0)

        def work():
            if probe_type == "video":
                return metadata.check_video_playability(target)
            return metadata.check_url_availability(target)

        def done(res) -> None:
            status = str(res.get("status") or "") if isinstance(res, dict) else ""
            if not self._closing and status not in ("network", "offline"):
                reason = str(res.get("text") or "").strip() if isinstance(res, dict) else ""
                fields: dict[str, Any] = {"availability_checked_at": now_iso()}
                if reason:
                    fields["unavailable_reason"] = reason
                try:
                    updated = self.db.update_bookmark(bid, **fields)
                except Exception:  # noqa: BLE001
                    updated = None
                if reason and updated is not None:
                    card = self.cards.get(bid)
                    if card is not None:
                        card.refresh(updated)
                    if self.selected_id == bid:
                        self.detail.set_bookmark(updated, self.db.timestamps(bid))
            self._probe_next_availability()

        def failed(_err: str) -> None:
            self._probe_next_availability()

        run_async(work, on_result=done, on_error=failed)

    # ---------------- player callbacks ----------------
    def _on_player_bookmark_updated(self, bookmark_id: int) -> None:
        self._pending_updates.add(int(bookmark_id))
        if not self._playback_timer.isActive():
            self._playback_timer.start()

    def _flush_playback_updates(self) -> None:
        if self._closing or not self._pending_updates:
            return
        updated_ids = set(self._pending_updates)
        self.all_bookmarks = self.db.list_bookmarks()
        by_id = {int(b["id"]): b for b in self.all_bookmarks}
        for bid in updated_ids:
            b = by_id.get(bid)
            card = self.cards.get(bid)
            if b and card:
                card.refresh(b)
        self._pending_updates.clear()
        self.sidebar.set_data(self.all_bookmarks, self.db.get_categories(), self.db.get_tags(), self.active_filter)
        if self.selected_id is not None and int(self.selected_id) in updated_ids:
            selected = by_id.get(int(self.selected_id))
            if selected is not None and not self.detail._notes_dirty:
                if not self.detail.notes_edit.hasFocus() and not self.detail.tags_edit.hasFocus():
                    self.detail.set_bookmark(selected, self.db.timestamps(int(selected["id"])))
        if self.recent_cards:
            self._sync_recent_active()

    def _on_quota_changed(self) -> None:
        pass

    def _on_player_library_changed(self) -> None:
        self.refresh(self.selected_id)

    def _on_player_closed(self) -> None:
        player = self.player
        # The bookmark that was actually being watched when the player closed
        # (the player may have navigated to another item) stays the active one.
        watched_id: int | None = None
        if player is not None and player.current:
            try:
                watched_id = int(player.current.get("id") or 0) or None
            except (TypeError, ValueError):
                watched_id = None
        if watched_id is not None and self.db.get_bookmark(watched_id) is not None:
            self.selected_id = watched_id
            self._remember_active(watched_id)
        self._flush_playback_updates()
        self.all_bookmarks = self.db.list_bookmarks()
        self.sidebar.set_data(self.all_bookmarks, self.db.get_categories(), self.db.get_tags(), self.active_filter)
        self.refresh(self.selected_id)
        self.player = None
        if player is not None:
            try:
                player.deleteLater()
            except RuntimeError:
                pass

    # ---------------- help ----------------
    def _show_shortcuts(self) -> None:
        QMessageBox.information(self, tr("shortcuts_title"), tr("shortcuts_text"))

    def _show_about(self) -> None:
        QMessageBox.about(self, tr("about_title"), tr("about_text", version=__version__))

    # ---------------- lifecycle ----------------
    def closeEvent(self, event) -> None:  # noqa: N802
        if self.selected_id is not None:
            self._remember_active(self.selected_id)
        self._save_sidebar_sizes_now()
        self._closing = True
        try:
            QGuiApplication.clipboard().dataChanged.disconnect(self._on_clipboard_changed)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.detail.flush_pending()
        except Exception:  # noqa: BLE001
            pass
        if self.player is not None:
            try:
                self.player.close()
            except Exception:  # noqa: BLE001
                pass
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
