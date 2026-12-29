"""Right-hand detail panel with actions, chapters, notes, tags and timestamps."""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import metadata, theme
from .flow_layout import FlowLayout
from .i18n import tr
from .urls import external_service, format_duration, parse_chapters, parse_timestamp, simplify_description
from .widgets import ThumbnailCache, format_date, is_in_progress, progress_ratio, rounded_thumb


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                clear_layout(sub)


class DetailPanel(QFrame):
    play_requested = Signal(int, float)
    open_external_requested = Signal(int)
    edit_requested = Signal(int)
    delete_requested = Signal(int)
    favorite_toggled = Signal(int)
    watched_toggled = Signal(int)
    notes_changed = Signal(int, str)
    tags_changed = Signal(int, list)
    timestamp_added = Signal(int, float, str)
    timestamp_deleted = Signal(int)

    def __init__(self, thumbs: ThumbnailCache, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DetailPanel")
        self.setMinimumWidth(390)
        self.thumbs = thumbs
        self.current: dict[str, Any] | None = None
        self._timestamps: list[dict[str, Any]] = []
        self._loading = False
        self._notes_dirty = False
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(500)
        self._notes_timer.timeout.connect(self._emit_notes)
        self._thumb_path: str | None = None

        self._stack = QStackedWidget(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

        # --- empty state ---
        empty = QWidget(self)
        el = QVBoxLayout(empty)
        el.setContentsMargins(24, 24, 24, 24)
        el.addStretch(1)
        t1 = QLabel(tr("detail_empty_title"))
        t1.setObjectName("EmptyTitle")
        t1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t2 = QLabel(tr("detail_empty_text"))
        t2.setObjectName("EmptyText")
        t2.setWordWrap(True)
        t2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(t1)
        el.addWidget(t2)
        el.addStretch(1)
        self._stack.addWidget(empty)

        # --- content ---
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget(scroll)
        self.content.setObjectName("DetailContent")
        self.cl = QVBoxLayout(self.content)
        self.cl.setContentsMargins(16, 14, 16, 18)
        self.cl.setSpacing(9)
        scroll.setWidget(self.content)
        self._stack.addWidget(scroll)
        self._stack.setCurrentIndex(0)

        self.thumb_label = QLabel(self.content)
        self.thumb_label.setFixedSize(316, 170)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cl.addWidget(self.thumb_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel(self.content)
        self.title_label.setObjectName("DetailTitle")
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.cl.addWidget(self.title_label)

        self.meta_label = QLabel(self.content)
        self.meta_label.setObjectName("Muted")
        self.meta_label.setWordWrap(True)
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.cl.addWidget(self.meta_label)

        self.badge_row = QHBoxLayout()
        self.badge_row.setSpacing(6)
        self.cl.addLayout(self.badge_row)

        actions1 = QHBoxLayout()
        actions1.setSpacing(8)
        self.play_btn = QPushButton(tr("detail_play"), self.content)
        self.play_btn.setProperty("accent", "true")
        self.play_btn.clicked.connect(self._on_play)
        actions1.addWidget(self.play_btn, 1)
        self.external_btn = QPushButton(" " + tr("btn_open"), self.content)
        self.external_btn.setToolTip(tr("detail_open_external"))
        self.external_btn.setIconSize(QSize(18, 16))
        self.external_btn.clicked.connect(self._on_external)
        actions1.addWidget(self.external_btn)
        self.cl.addLayout(actions1)

        actions2 = QHBoxLayout()
        actions2.setSpacing(6)
        self.fav_btn = QPushButton(" " + tr("col_favorites"), self.content)
        self.fav_btn.setCheckable(True)
        self.fav_btn.setIconSize(QSize(18, 18))
        self.fav_btn.setIcon(theme.toggle_icon("favorite", False))
        self.fav_btn.clicked.connect(self._on_fav)
        actions2.addWidget(self.fav_btn, 1)
        self.watched_btn = QPushButton(" " + tr("col_watched"), self.content)
        self.watched_btn.setCheckable(True)
        self.watched_btn.setIconSize(QSize(18, 18))
        self.watched_btn.setIcon(theme.toggle_icon("watched", False))
        self.watched_btn.clicked.connect(self._on_watched)
        actions2.addWidget(self.watched_btn, 1)
        self.cl.addLayout(actions2)

        actions3 = QHBoxLayout()
        actions3.setSpacing(6)
        self.edit_btn = QPushButton(tr("detail_edit"), self.content)
        self.edit_btn.clicked.connect(self._on_edit)
        actions3.addWidget(self.edit_btn, 1)
        self.delete_btn = QPushButton(tr("detail_delete"), self.content)
        self.delete_btn.setProperty("danger", "true")
        self.delete_btn.clicked.connect(self._on_delete)
        actions3.addWidget(self.delete_btn, 1)
        self.cl.addLayout(actions3)

        self.cl.addWidget(self._separator())

        # Chapters
        self.chapters_header = QLabel(tr("detail_chapters"), self.content)
        self.chapters_header.setObjectName("SectionHeader")
        self.cl.addWidget(self.chapters_header)
        self.chapters_widget = QWidget(self.content)
        self.chapters_layout = FlowLayout(self.chapters_widget, 0, 5, 5)
        self.cl.addWidget(self.chapters_widget)
        self.no_chapters_label = QLabel(tr("detail_no_chapters"), self.content)
        self.no_chapters_label.setObjectName("MutedSmall")
        self.cl.addWidget(self.no_chapters_label)

        # Description
        self.desc_header = QLabel(tr("detail_description"), self.content)
        self.desc_header.setObjectName("SectionHeader")
        self.cl.addWidget(self.desc_header)
        self.desc_browser = QTextBrowser(self.content)
        self.desc_browser.setOpenExternalLinks(False)
        self.desc_browser.setOpenLinks(False)
        self.desc_browser.setMaximumHeight(180)
        self.desc_browser.setMinimumHeight(70)
        self.desc_browser.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.cl.addWidget(self.desc_browser)

        # Notes
        notes_header = QLabel(tr("detail_notes"), self.content)
        notes_header.setObjectName("SectionHeader")
        self.cl.addWidget(notes_header)
        self.notes_edit = QPlainTextEdit(self.content)
        self.notes_edit.setPlaceholderText(tr("notes_placeholder"))
        self.notes_edit.setMaximumHeight(96)
        self.notes_edit.textChanged.connect(self._on_notes_text)
        self.cl.addWidget(self.notes_edit)

        # Tags
        tags_header = QLabel(tr("detail_tags"), self.content)
        tags_header.setObjectName("SectionHeader")
        self.cl.addWidget(tags_header)
        self.tags_edit = QLineEdit(self.content)
        self.tags_edit.setPlaceholderText(tr("tags_placeholder"))
        self.tags_edit.editingFinished.connect(self._commit_tags)
        self.cl.addWidget(self.tags_edit)
        self.tags_chips_widget = QWidget(self.content)
        self.tags_chips_layout = FlowLayout(self.tags_chips_widget, 0, 5, 4)
        self.cl.addWidget(self.tags_chips_widget)

        # Personal timestamps
        ts_header = QLabel(tr("detail_timestamps"), self.content)
        ts_header.setObjectName("SectionHeader")
        self.cl.addWidget(ts_header)
        self.ts_container = QWidget(self.content)
        self.ts_layout = QVBoxLayout(self.ts_container)
        self.ts_layout.setContentsMargins(0, 0, 0, 0)
        self.ts_layout.setSpacing(3)
        self.cl.addWidget(self.ts_container)
        ts_add_row = QHBoxLayout()
        ts_add_row.setSpacing(6)
        self.ts_time_edit = QLineEdit(self.content)
        self.ts_time_edit.setPlaceholderText("1:23")
        self.ts_time_edit.setFixedWidth(58)
        ts_add_row.addWidget(self.ts_time_edit)
        self.ts_label_edit = QLineEdit(self.content)
        self.ts_label_edit.setPlaceholderText(tr("detail_timestamp_label"))
        self.ts_label_edit.returnPressed.connect(self._on_add_timestamp)
        ts_add_row.addWidget(self.ts_label_edit, 1)
        self.ts_add_btn = QPushButton(" " + tr("btn_add"), self.content)
        self.ts_add_btn.setIconSize(QSize(16, 16))
        self.ts_add_btn.setIcon(theme.plus_icon("text"))
        self.ts_add_btn.clicked.connect(self._on_add_timestamp)
        ts_add_row.addWidget(self.ts_add_btn)
        self.cl.addLayout(ts_add_row)

        self.cl.addWidget(self._separator())

        # Info
        info_header = QLabel(tr("detail_info"), self.content)
        info_header.setObjectName("SectionHeader")
        self.cl.addWidget(info_header)
        self.info_widget = QWidget(self.content)
        self.info_grid = QGridLayout(self.info_widget)
        self.info_grid.setContentsMargins(0, 0, 0, 0)
        self.info_grid.setHorizontalSpacing(12)
        self.info_grid.setVerticalSpacing(5)
        self.cl.addWidget(self.info_widget)
        self.cl.addStretch(1)

        try:
            self.thumbs.loaded.connect(self._on_thumb_loaded)
        except Exception:  # noqa: BLE001
            pass

    def _separator(self) -> QFrame:
        line = QFrame(self.content)
        line.setObjectName("Separator")
        line.setFrameShape(QFrame.Shape.NoFrame)
        return line

    # ---------- public API ----------
    def set_bookmark(self, bookmark: dict[str, Any] | None, timestamps: list[dict[str, Any]] | None = None) -> None:
        if self.current is not None:
            cur_id = int(self.current.get("id") or 0)
            new_id = int(bookmark.get("id") or 0) if bookmark is not None else -1
            if new_id != cur_id:
                self.flush_pending()
                self._commit_tags(force=True)
        self.current = bookmark
        if bookmark is None:
            self._stack.setCurrentIndex(0)
            return
        self._loading = True
        self._notes_dirty = False
        self._notes_timer.stop()
        b = bookmark
        bid = int(b.get("id") or 0)
        self._stack.setCurrentIndex(1)
        self.title_label.setText(b.get("title") or b.get("url") or "")
        meta_bits: list[str] = []
        if b.get("channel_title"):
            meta_bits.append(str(b["channel_title"]))
        if b.get("category"):
            meta_bits.append(str(b["category"]))
        if b.get("duration"):
            meta_bits.append(format_duration(b.get("duration")))
        if b.get("publish_date"):
            meta_bits.append(format_date(b.get("publish_date")))
        self.meta_label.setText("  ·  ".join(meta_bits))
        self.meta_label.setVisible(bool(meta_bits))

        self.thumb_label.setPixmap(
            rounded_thumb(None, 316, 170, self.thumbs, fallback_kind=b.get("kind") or "video")
        )
        self._thumb_path = None
        local = self.thumbs.ensure(b)
        if local:
            self._thumb_path = local
            self.thumb_label.setPixmap(rounded_thumb(local, 316, 170, self.thumbs, fallback_kind=b.get("kind") or "video"))
        else:
            path, url = metadata.thumbnail_target(b)
            self._thumb_path = str(path) if path else None

        # badges
        clear_layout(self.badge_row)
        badge_defs: list[tuple[str, str]] = []
        if b.get("kind") == "playlist" or str(b.get("list_id") or "").strip():
            badge_defs.append((f"▤ {tr('badge_playlist')}", "BadgePlaylist"))
        if b.get("category"):
            badge_defs.append((str(b["category"]), "BadgeMuted"))
        if b.get("favorite"):
            badge_defs.append((tr("badge_favorite"), "Badge"))
        if b.get("watched"):
            badge_defs.append((tr("badge_watched"), "BadgeSuccess"))
        elif is_in_progress(b):
            badge_defs.append((tr("badge_in_progress"), "Badge"))
        if b.get("link_status") == "broken":
            badge_defs.append((tr("badge_broken"), "BadgeDanger"))
        if str(b.get("unavailable_reason") or "").strip():
            badge_defs.append((tr("badge_unavailable"), "BadgeDanger"))
        if b.get("kind") == "link" or b.get("kind") == "media":
            badge_defs.append((tr("badge_link"), "BadgeMuted"))
        for text, obj in badge_defs:
            lbl = QLabel(text, self.content)
            lbl.setObjectName(obj)
            if text == tr("badge_unavailable"):
                lbl.setToolTip(str(b.get("unavailable_reason") or ""))
            self.badge_row.addWidget(lbl)
        self.badge_row.addStretch(1)

        ratio = progress_ratio(b)
        play_text = tr("detail_play")
        if is_in_progress(b) and b.get("start_at"):
            play_text = tr("detail_resume", time=format_duration(float(b.get("start_at") or 0)))
        self.play_btn.setText(play_text)
        service = external_service(str(b.get("url") or ""), str(b.get("video_id") or ""))
        self.external_btn.setText(" " + tr("btn_open"))
        self.external_btn.setIcon(theme.service_icon(service))
        favorite = bool(b.get("favorite"))
        self.fav_btn.setChecked(favorite)
        self._style_toggle(self.fav_btn, favorite)
        self.fav_btn.setText(" " + tr("col_favorites"))
        self.fav_btn.setIcon(theme.toggle_icon("favorite", favorite))
        self.fav_btn.setToolTip(tr("detail_favorite_on") if favorite else tr("detail_favorite_off"))
        watched = bool(b.get("watched"))
        self.watched_btn.setChecked(watched)
        self._style_toggle(self.watched_btn, watched)
        self.watched_btn.setText(" " + tr("col_watched"))
        self.watched_btn.setIcon(theme.toggle_icon("watched", watched))
        self.watched_btn.setToolTip(tr("detail_watched_on") if watched else tr("detail_watched_off"))

        # chapters
        clear_layout(self.chapters_layout)
        chapters = parse_chapters(b.get("description") or "")
        visible_chapters = [c for c in chapters if c["seconds"] <= max(int(b.get("duration") or 0) + 5, 1)]
        if visible_chapters:
            self.chapters_header.setVisible(True)
            self.chapters_widget.setVisible(True)
            self.no_chapters_label.setVisible(False)
            for ch in visible_chapters[:40]:
                label = ch["label"]
                if len(label) > 34:
                    label = label[:33].rstrip() + "…"
                btn = QPushButton(f"▶ {format_duration(ch['seconds'])}  {label}", self.chapters_widget)
                btn.setProperty("flat", "true")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, sec=float(ch["seconds"]): self.play_requested.emit(bid, sec))
                self.chapters_layout.addWidget(btn)
        else:
            self.chapters_header.setVisible(False)
            self.chapters_widget.setVisible(False)
            self.no_chapters_label.setVisible(False)

        # description
        desc = simplify_description(b.get("description") or "", 4000)
        self.desc_header.setVisible(bool(desc))
        self.desc_browser.setVisible(bool(desc))
        if desc:
            self.desc_browser.setPlainText(desc)
            lines = 0
            for raw in desc.split("\n"):
                lines += max(1, math.ceil(len(raw) / 46))
            h = max(56, min(190, lines * 19 + 22))
            self.desc_browser.setFixedHeight(h)
        else:
            self.desc_browser.setPlainText("")
            self.desc_browser.setFixedHeight(70)

        # notes
        self.notes_edit.blockSignals(True)
        self.notes_edit.setPlainText(str(b.get("notes") or ""))
        self.notes_edit.blockSignals(False)

        # tags
        tags = [str(t) for t in (b.get("tags") or [])]
        self.tags_edit.setText(", ".join(tags))
        self._rebuild_tag_chips(tags)

        # timestamps
        self.set_timestamps(timestamps or [])

        # info
        clear_layout(self.info_grid)
        info_rows: list[tuple[str, str]] = []
        if b.get("channel_title"):
            info_rows.append((tr("detail_channel"), str(b["channel_title"])))
        if b.get("category"):
            info_rows.append((tr("detail_category"), str(b["category"])))
        if b.get("duration"):
            info_rows.append((tr("detail_duration"), format_duration(b.get("duration"), long=True)))
        if b.get("publish_date"):
            info_rows.append((tr("detail_published"), format_date(b.get("publish_date"))))
        if b.get("created_at"):
            info_rows.append((tr("detail_added"), format_date(b.get("created_at"))))
        if b.get("view_count"):
            info_rows.append((tr("detail_views"), f"{int(b['view_count']):,}".replace(",", " ")))
        if b.get("like_count"):
            info_rows.append((tr("detail_likes"), f"{int(b['like_count']):,}".replace(",", " ")))
        if b.get("comment_count"):
            info_rows.append((tr("detail_comments"), f"{int(b['comment_count']):,}".replace(",", " ")))
        status = b.get("link_status") or ""
        status_text = tr("link_ok") if status == "ok" else tr("link_broken") if status == "broken" else tr("link_unknown")
        info_rows.append((tr("detail_link_status"), status_text))
        for row, (k, v) in enumerate(info_rows):
            kl = QLabel(k, self.info_widget)
            kl.setObjectName("MutedSmall")
            vl = QLabel(v, self.info_widget)
            vl.setWordWrap(True)
            vl.setTextFormat(Qt.TextFormat.PlainText)
            self.info_grid.addWidget(kl, row, 0, Qt.AlignmentFlag.AlignTop)
            self.info_grid.addWidget(vl, row, 1, Qt.AlignmentFlag.AlignTop)
        self.info_grid.setColumnStretch(1, 1)
        self._loading = False

    def set_timestamps(self, timestamps: list[dict[str, Any]]) -> None:
        self._timestamps = list(timestamps)
        clear_layout(self.ts_layout)
        if not self._timestamps:
            lbl = QLabel(tr("detail_no_timestamps"), self.ts_container)
            lbl.setObjectName("MutedSmall")
            lbl.setWordWrap(True)
            self.ts_layout.addWidget(lbl)
            return
        bid = int(self.current.get("id") or 0) if self.current else 0
        for ts in self._timestamps:
            row = QHBoxLayout()
            row.setSpacing(2)
            btn = QPushButton(
                f"▶ {format_duration(ts['seconds'])}  {ts.get('label') or ''}",
                self.ts_container,
            )
            btn.setProperty("flat", "true")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tr("detail_play_at"))
            btn.clicked.connect(lambda _=False, sec=float(ts["seconds"]): self.play_requested.emit(bid, sec))
            row.addWidget(btn, 1)
            del_btn = QToolButton(self.ts_container)
            del_btn.setText("✕")
            del_btn.setToolTip(tr("timestamp_delete"))
            del_btn.clicked.connect(lambda _=False, tid=int(ts["id"]): self.timestamp_deleted.emit(tid))
            row.addWidget(del_btn)
            self.ts_layout.addLayout(row)

    def refresh_theme(self) -> None:
        self.ts_add_btn.setIcon(theme.plus_icon("text"))
        if self.current:
            b = self.current
            local = self._thumb_path
            self.thumb_label.setPixmap(
                rounded_thumb(local if local and local.endswith((".jpg", ".png", ".webp")) else None,
                              316, 170, self.thumbs, fallback_kind=b.get("kind") or "video")
            )
            favorite = bool(b.get("favorite"))
            watched = bool(b.get("watched"))
            self.fav_btn.setIcon(theme.toggle_icon("favorite", favorite))
            self.watched_btn.setIcon(theme.toggle_icon("watched", watched))

    # ---------- helpers / actions ----------
    def _style_toggle(self, btn: QPushButton, on: bool) -> None:
        btn.setProperty("accent", "true" if on else "false")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _rebuild_tag_chips(self, tags: list[str]) -> None:
        clear_layout(self.tags_chips_layout)
        for t in tags:
            lbl = QLabel(f"#{t}", self.tags_chips_widget)
            lbl.setObjectName("BadgeMuted")
            self.tags_chips_layout.addWidget(lbl)

    def _on_thumb_loaded(self, path: str) -> None:
        if self.current is not None and path == self._thumb_path:
            b = self.current
            self.thumb_label.setPixmap(rounded_thumb(path, 316, 170, self.thumbs, fallback_kind=b.get("kind") or "video"))

    def _on_play(self) -> None:
        if self.current:
            self.flush_pending()
            self.play_requested.emit(int(self.current["id"]), -1.0)

    def _on_external(self) -> None:
        if self.current:
            self.open_external_requested.emit(int(self.current["id"]))

    def _on_edit(self) -> None:
        if self.current:
            self.flush_pending()
            self.edit_requested.emit(int(self.current["id"]))

    def _on_delete(self) -> None:
        if self.current:
            self.delete_requested.emit(int(self.current["id"]))

    def _on_fav(self) -> None:
        if self.current:
            self.favorite_toggled.emit(int(self.current["id"]))

    def _on_watched(self) -> None:
        if self.current:
            self.watched_toggled.emit(int(self.current["id"]))

    def _on_notes_text(self) -> None:
        if self._loading or self.current is None:
            return
        self._notes_dirty = True
        self._notes_timer.start()

    def _emit_notes(self) -> None:
        if self.current is None or not self._notes_dirty:
            return
        self._notes_dirty = False
        self.notes_changed.emit(int(self.current["id"]), self.notes_edit.toPlainText())

    def flush_pending(self) -> None:
        self._notes_timer.stop()
        self._emit_notes()

    def _commit_tags(self, force: bool = False) -> None:
        if self.current is None or self._loading:
            return
        raw = self.tags_edit.text()
        parsed = list(dict.fromkeys([t.strip().lstrip("#") for t in raw.split(",") if t.strip()]))
        current_tags = [str(t) for t in (self.current.get("tags") or [])]
        if parsed != current_tags or force:
            self._rebuild_tag_chips(parsed)
            if parsed != current_tags:
                self.tags_changed.emit(int(self.current["id"]), parsed)

    def _on_add_timestamp(self) -> None:
        if self.current is None:
            return
        secs = parse_timestamp(self.ts_time_edit.text())
        if secs is None:
            self.ts_time_edit.setFocus()
            return
        label = self.ts_label_edit.text().strip() or format_duration(secs)
        self.timestamp_added.emit(int(self.current["id"]), float(secs), label)
        self.ts_time_edit.clear()
        self.ts_label_edit.clear()
