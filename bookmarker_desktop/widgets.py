"""Reusable native widgets: thumbnails, sidebar, bookmark cards."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import metadata, paths, theme
from .db import parse_iso_dt
from .i18n import tr
from .urls import format_duration, parse_chapters
from .worker import run_async

COUNT_ROLE = int(Qt.ItemDataRole.UserRole) + 1
FILTER_ROLE = int(Qt.ItemDataRole.UserRole) + 2


def is_in_progress(b: dict[str, Any]) -> bool:
    if b.get("watched"):
        return False
    try:
        start = float(b.get("start_at") or 0)
        dur = float(b.get("duration") or 0)
    except (TypeError, ValueError):
        return False
    if start < 3:
        return False
    if dur > 0 and start >= max(dur - 10, dur * 0.95):
        return False
    return True


def format_date(value: str | None) -> str:
    dt = parse_iso_dt(value or "")
    if not dt:
        return ""
    local = dt.astimezone()
    return local.strftime("%d.%m.%Y")


def progress_ratio(b: dict[str, Any]) -> float:
    try:
        start = float(b.get("start_at") or 0)
        dur = float(b.get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0
    if dur <= 0:
        return 0.0
    return max(0.0, min(1.0, start / dur))


class ThumbnailCache(QObject):
    """Loads cached thumbnails and downloads missing ones in the background."""

    loaded = Signal(str)

    def __init__(self, db, parent: QObject | None = None):
        super().__init__(parent)
        self.db = db
        self._pixmaps: dict[str, QPixmap] = {}
        self._pending: set[str] = set()
        self._failed: set[str] = set()

    def ensure(self, bookmark: dict[str, Any]) -> str | None:
        path, url = metadata.thumbnail_target(bookmark)
        if path is None:
            return None
        pstr = str(path)
        if path.is_file():
            return pstr
        if url and pstr not in self._pending and pstr not in self._failed:
            self._pending.add(pstr)
            bid = bookmark.get("id")

            def work() -> tuple[str, bool]:
                ok = metadata.download_thumbnail(url, path)
                return pstr, ok

            def done(res: tuple[str, bool]) -> None:
                p, ok = res
                self._pending.discard(p)
                if ok:
                    if bid is not None:
                        try:
                            self.db.update_bookmark(int(bid), thumbnail_path=p)
                        except Exception:  # noqa: BLE001
                            pass
                    self._pixmaps.pop(p, None)
                    self.loaded.emit(p)
                else:
                    self._failed.add(p)

            def failed(_err: str) -> None:
                self._pending.discard(pstr)
                self._failed.add(pstr)

            run_async(work, on_result=done, on_error=failed)
        return None

    def clear(self) -> None:
        """Forget cached pixmaps and retry state (e.g. after clearing thumbnails)."""
        self._pixmaps.clear()
        self._pending.clear()
        self._failed.clear()

    def pixmap(self, path: str) -> QPixmap | None:
        if not path:
            return None
        if path in self._pixmaps:
            return self._pixmaps[path]
        if not paths.Path(path).is_file():
            return None
        pm = QPixmap(path)
        if pm.isNull():
            return None
        self._pixmaps[path] = pm
        return pm


def rounded_thumb(path: str | None, width: int, height: int, cache: ThumbnailCache | None = None,
                  fallback_kind: str = "video") -> QPixmap:
    """Render a cover-cropped, rounded thumbnail; neutral gradient placeholder if missing."""
    dpr = 1.0
    target = QPixmap(int(width * dpr), int(height * dpr))
    target.setDevicePixelRatio(dpr)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    rect = QRectF(0, 0, width, height)
    radius = 10.0
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)
    pm = cache.pixmap(path) if (cache and path) else (QPixmap(path) if path else None)
    if pm is not None and not pm.isNull():
        scaled = pm.scaled(
            int(width), int(height),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = (scaled.width() - width) // 2
        y = (scaled.height() - height) // 2
        painter.drawPixmap(0, 0, scaled.copy(x, y, int(width), int(height)))
    else:
        pal = theme.current_palette()
        grad = QLinearGradient(0, 0, width, height)
        c1 = QColor(pal["surface"])
        c2 = QColor(pal["active"])
        grad.setColorAt(0, c1)
        grad.setColorAt(1, c2)
        painter.fillRect(rect, grad)
        # simple neutral glyph
        pen = QPen(QColor(pal["text_muted"]))
        pen.setWidthF(2.0)
        painter.setPen(pen)
        cx, cy = width / 2, height / 2
        r = min(width, height) * 0.16
        if fallback_kind == "link":
            painter.drawRoundedRect(QRectF(cx - r * 1.3, cy - r * 0.7, r * 2.6, r * 1.4), r * 0.5, r * 0.5)
        else:
            tri = QPainterPath()
            tri.moveTo(cx - r * 0.6, cy - r)
            tri.lineTo(cx + r, cy)
            tri.lineTo(cx - r * 0.6, cy + r)
            tri.closeSubpath()
            painter.fillPath(tri, QColor(pal["text_muted"]))
    painter.end()
    return target


def elide(text: str, font: QFont, width: int, mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight) -> str:
    fm = QFontMetrics(font)
    return fm.elidedText(text or "", mode, max(10, width))


class BookmarkCard(QFrame):
    clicked = Signal(int)
    double_clicked = Signal(int)

    GRID_MARGIN = 10
    GRID_SPACING = 6
    GRID_TITLE_H = 38
    GRID_META_H = 18
    GRID_BADGE_H = 22
    GRID_PROGRESS_H = 4

    def __init__(self, bookmark: dict[str, Any], thumbs: ThumbnailCache,
                 view_mode: str = "cards", parent: QWidget | None = None):
        super().__init__(parent)
        self.bookmark = bookmark
        self.thumbs = thumbs
        self.view_mode = view_mode
        self._grid = view_mode != "list"
        self.selected = False
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._path: str | None = None
        self._meta_text = ""

        if self._grid:
            self._thumb_w, self._thumb_h = 300, 169
            self._build_grid_layout()
        else:
            self._thumb_w, self._thumb_h = 96, 54
            self._build_list_layout()

        self._apply_content()
        self._load_thumb()
        self._refresh_selected_style()

    # ---------- layouts ----------
    def _build_list_layout(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 10, 12, 10)
        outer.setSpacing(12)

        self.thumb_label = QLabel(self)
        self.thumb_label.setFixedSize(self._thumb_w, self._thumb_h)
        self.thumb_label.setScaledContents(True)
        outer.addWidget(self.thumb_label, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(3)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self.title_label = QLabel(self)
        self.title_label.setWordWrap(False)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        tf = QFont(self.font())
        tf.setPointSize(12)
        tf.setBold(True)
        self.title_label.setFont(tf)
        self.title_label.setMaximumHeight(20)
        title_row.addWidget(self.title_label, 1)
        self.duration_label = QLabel(self)
        self.duration_label.setObjectName("BadgeMuted")
        title_row.addWidget(self.duration_label, 0, Qt.AlignmentFlag.AlignTop)
        text_col.addLayout(title_row)

        self.meta_label = QLabel(self)
        self.meta_label.setObjectName("Muted")
        mf = QFont(self.font())
        mf.setPointSize(10)
        self.meta_label.setFont(mf)
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        text_col.addWidget(self.meta_label)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 2, 0, 0)
        badge_row.setSpacing(6)
        self.badges: list[QLabel] = []
        for _ in range(5):
            lbl = QLabel(self)
            lbl.setObjectName("Badge")
            lbl.setVisible(False)
            badge_row.addWidget(lbl)
            self.badges.append(lbl)
        badge_row.addStretch(1)
        text_col.addLayout(badge_row)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 1000)
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        text_col.addWidget(self.progress)
        outer.addLayout(text_col, 1)

    def _build_grid_layout(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.GRID_MARGIN, self.GRID_MARGIN, self.GRID_MARGIN, self.GRID_MARGIN)
        outer.setSpacing(self.GRID_SPACING)

        self.thumb_wrap = QWidget(self)
        self.thumb_wrap.setStyleSheet("background: transparent;")
        self.thumb_wrap.setFixedHeight(self._thumb_h)
        self.thumb_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        stack = QGridLayout(self.thumb_wrap)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0)
        self.thumb_label = QLabel(self.thumb_wrap)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setScaledContents(False)
        self.thumb_label.setFixedHeight(self._thumb_h)
        self.thumb_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        stack.addWidget(self.thumb_label, 0, 0)

        overlay = QWidget(self.thumb_wrap)
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setStyleSheet("background: transparent;")
        ov = QVBoxLayout(overlay)
        ov.setContentsMargins(8, 8, 8, 8)
        ov.setSpacing(0)
        ov.addStretch(1)
        dur_row = QHBoxLayout()
        dur_row.setContentsMargins(0, 0, 0, 0)
        dur_row.addStretch(1)
        self.duration_label = QLabel(overlay)
        self.duration_label.setObjectName("BadgeMuted")
        dur_row.addWidget(self.duration_label)
        ov.addLayout(dur_row)
        stack.addWidget(overlay, 0, 0)
        self._thumb_overlay = overlay
        overlay.raise_()
        outer.addWidget(self.thumb_wrap)

        self.title_label = QLabel(self)
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        tf = QFont(self.font())
        tf.setPointSize(13)
        tf.setBold(True)
        self.title_label.setFont(tf)
        self.title_label.setFixedHeight(self.GRID_TITLE_H)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        outer.addWidget(self.title_label)

        self.meta_label = QLabel(self)
        self.meta_label.setObjectName("Muted")
        mf = QFont(self.font())
        mf.setPointSize(10)
        self.meta_label.setFont(mf)
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.meta_label.setFixedHeight(self.GRID_META_H)
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        outer.addWidget(self.meta_label)

        self.badge_widget = QWidget(self)
        self.badge_widget.setStyleSheet("background: transparent;")
        self.badge_widget.setFixedHeight(self.GRID_BADGE_H)
        self.badge_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        badge_row = QHBoxLayout(self.badge_widget)
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(4)
        self.badges: list[QLabel] = []
        for _ in range(5):
            lbl = QLabel(self.badge_widget)
            lbl.setObjectName("Badge")
            lbl.setVisible(False)
            badge_row.addWidget(lbl)
            self.badges.append(lbl)
        badge_row.addStretch(1)
        outer.addWidget(self.badge_widget)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 1000)
        self.progress.setFixedHeight(self.GRID_PROGRESS_H)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        outer.addWidget(self.progress)
        outer.addStretch(1)

    def grid_height_for_width(self, width: int) -> int:
        inner = max(80, int(width) - 2 * self.GRID_MARGIN)
        thumb_h = max(60, round(inner * 9 / 16))
        gaps = 4 * self.GRID_SPACING
        return (2 * self.GRID_MARGIN + thumb_h + self.GRID_TITLE_H + self.GRID_META_H
                + self.GRID_BADGE_H + self.GRID_PROGRESS_H + gaps)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._grid:
            return
        inner = max(80, self.width() - 2 * self.GRID_MARGIN)
        thumb_h = max(60, round(inner * 9 / 16))
        if abs(inner - self._thumb_w) >= 2 or abs(thumb_h - self._thumb_h) >= 2:
            self._thumb_w, self._thumb_h = inner, thumb_h
            self.thumb_wrap.setFixedHeight(thumb_h)
            self.thumb_label.setFixedHeight(thumb_h)
            self._render_thumb()
        if hasattr(self, "_thumb_overlay"):
            self._thumb_overlay.raise_()
        self._refresh_meta_label()

    def _refresh_meta_label(self) -> None:
        if self._grid:
            width = max(40, self.width() - 2 * self.GRID_MARGIN)
            self.meta_label.setText(elide(self._meta_text, self.meta_label.font(), width))
        else:
            self.meta_label.setText(self._meta_text)
        self.meta_label.setToolTip(self._meta_text)

    def _apply_content(self) -> None:
        b = self.bookmark
        compact = self.view_mode == "list"
        pal = theme.current_palette()
        title = b.get("title") or b.get("url") or ""
        self.title_label.setText(title)
        self.title_label.setStyleSheet(f"color: {pal['text']}; background: transparent;")
        self.title_label.setToolTip(title)
        duration = int(b.get("duration") or 0)
        kind = b.get("kind") or "link"
        if duration > 0:
            self.duration_label.setText(format_duration(duration))
            self.duration_label.setVisible(True)
        elif kind == "link":
            self.duration_label.setText(tr("badge_link"))
            self.duration_label.setVisible(True)
        else:
            self.duration_label.setVisible(False)

        bits: list[str] = []
        if b.get("channel_title"):
            bits.append(str(b["channel_title"]))
        elif b.get("url"):
            host = re.sub(r"^https?://(www\.)?", "", str(b["url"])).split("/")[0]
            bits.append(host)
        if b.get("category"):
            bits.append(str(b["category"]))
        if is_in_progress(b):
            start = float(b.get("start_at") or 0)
            if duration > 0:
                bits.append(f"{format_duration(start)} / {format_duration(duration)}")
            else:
                bits.append(format_duration(start))
        self._meta_text = "  ·  ".join(bits)
        self._refresh_meta_label()

        is_playlist = kind == "playlist" or bool(str(b.get("list_id") or "").strip())
        badges: list[tuple[str, str]] = []
        if str(b.get("unavailable_reason") or "").strip():
            badges.append((tr("badge_unavailable"), "BadgeDanger"))
        if is_playlist:
            badges.append((f"▤ {tr('badge_playlist')}", "BadgePlaylist"))
        if b.get("favorite"):
            badges.append((tr("badge_favorite"), "Badge"))
        if b.get("watched"):
            badges.append((tr("badge_watched"), "BadgeSuccess"))
        elif is_in_progress(b):
            badges.append((tr("badge_in_progress"), "Badge"))
        if b.get("link_status") == "broken":
            badges.append((tr("badge_broken"), "BadgeDanger"))
        for tag in (b.get("tags") or [])[:2]:
            badges.append((f"#{tag}", "BadgeMuted"))
        limit = 4 if self._grid else (3 if compact else 5)
        badges = badges[:limit]
        for i, lbl in enumerate(self.badges):
            if i < len(badges):
                text, obj = badges[i]
                lbl.setText(text)
                lbl.setObjectName(obj)
                lbl.style().unpolish(lbl)
                lbl.style().polish(lbl)
                lbl.setVisible(True)
            else:
                lbl.setVisible(False)

        ratio = progress_ratio(b)
        if is_in_progress(b) and ratio > 0:
            self.progress.setValue(int(ratio * 1000))
            self.progress.setVisible(True)
        else:
            self.progress.setVisible(False)
        self._apply_unavailable_view()

    def _apply_unavailable_view(self) -> None:
        reason = str(self.bookmark.get("unavailable_reason") or "").strip()
        if not reason:
            self.thumb_label.setText("")
            self.thumb_label.setStyleSheet("")
            self.thumb_label.setToolTip("")
            return
        pal = theme.current_palette()
        self.thumb_label.setPixmap(QPixmap())
        self.thumb_label.setText(reason if self._grid else tr("badge_unavailable"))
        self.thumb_label.setWordWrap(True)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet(
            f"background: {pal['surface']}; color: {pal['danger']};"
            f"border-radius: 10px; padding: 8px; font-weight: 600;"
            f"font-size: {'11' if self._grid else '9'}px;"
        )
        self.thumb_label.setToolTip(reason)
        if self._grid:
            self.duration_label.setVisible(False)

    def _expected_path(self) -> str | None:
        path, _url = metadata.thumbnail_target(self.bookmark)
        return str(path) if path else None

    def _load_thumb(self) -> None:
        if str(self.bookmark.get("unavailable_reason") or "").strip():
            self._path = self._expected_path()
            return
        local = self.thumbs.ensure(self.bookmark)
        self._path = local or self._expected_path()
        self._set_thumb_pixmap(local)
        try:
            self.thumbs.loaded.connect(self._on_thumb_loaded)
        except Exception:  # noqa: BLE001
            pass

    def _render_thumb(self, path: str | None = None) -> None:
        if str(self.bookmark.get("unavailable_reason") or "").strip():
            return
        if path is None:
            candidate = self._path
            path = candidate if candidate and Path(candidate).is_file() else None
        kind = self.bookmark.get("kind") or "video"
        pm = rounded_thumb(path, self._thumb_w, self._thumb_h, self.thumbs, fallback_kind=kind)
        self.thumb_label.setPixmap(pm)

    def _set_thumb_pixmap(self, path: str | None) -> None:
        self._render_thumb(path)

    def _on_thumb_loaded(self, path: str) -> None:
        if self._path and path == self._path:
            self._set_thumb_pixmap(path)

    def refresh(self, bookmark: dict[str, Any]) -> None:
        self.bookmark = bookmark
        self._apply_content()
        if self._path and Path(self._path).is_file():
            self._set_thumb_pixmap(self._path)
        else:
            self._load_thumb()

    def set_selected(self, selected: bool) -> None:
        if self.selected != selected:
            self.selected = selected
            self._refresh_selected_style()

    def _refresh_selected_style(self) -> None:
        self.setProperty("selected", "true" if self.selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(int(self.bookmark.get("id") or 0))
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(int(self.bookmark.get("id") or 0))
        super().mouseDoubleClickEvent(event)


class RecentCard(QFrame):
    """Compact card used in the horizontally scrolling 'Recently viewed' shelf."""

    clicked = Signal(int)
    double_clicked = Signal(int)

    W = 200
    H = 166
    MARGIN = 8
    THUMB_W = W - 2 * MARGIN
    THUMB_H = 104
    TITLE_H = 34

    def __init__(self, bookmark: dict[str, Any], thumbs: ThumbnailCache,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.bookmark = bookmark
        self.thumbs = thumbs
        self.selected = False
        self._path: str | None = None
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self.setFixedSize(self.W, self.H)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.MARGIN, self.MARGIN, self.MARGIN, self.MARGIN)
        outer.setSpacing(4)

        self.thumb_wrap = QWidget(self)
        self.thumb_wrap.setStyleSheet("background: transparent;")
        self.thumb_wrap.setFixedHeight(self.THUMB_H)
        self.thumb_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid = QGridLayout(self.thumb_wrap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        self.thumb_label = QLabel(self.thumb_wrap)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setFixedHeight(self.THUMB_H)
        self.thumb_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.thumb_label, 0, 0)

        overlay = QWidget(self.thumb_wrap)
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setStyleSheet("background: transparent;")
        ov = QVBoxLayout(overlay)
        ov.setContentsMargins(6, 6, 6, 6)
        ov.setSpacing(0)
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        self.playlist_badge = QLabel(f"▤ {tr('badge_playlist')}", overlay)
        self.playlist_badge.setObjectName("BadgePlaylist")
        self.playlist_badge.setVisible(False)
        top_row.addWidget(self.playlist_badge)
        top_row.addStretch(1)
        ov.addLayout(top_row)
        ov.addStretch(1)
        dur_row = QHBoxLayout()
        dur_row.setContentsMargins(0, 0, 0, 0)
        dur_row.addStretch(1)
        self.duration_label = QLabel(overlay)
        self.duration_label.setObjectName("BadgeMuted")
        dur_row.addWidget(self.duration_label)
        ov.addLayout(dur_row)
        grid.addWidget(overlay, 0, 0)
        self._thumb_overlay = overlay
        overlay.raise_()
        outer.addWidget(self.thumb_wrap)

        self.title_label = QLabel(self)
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        tf = QFont(self.font())
        tf.setPointSize(11)
        tf.setBold(True)
        self.title_label.setFont(tf)
        self.title_label.setFixedHeight(self.TITLE_H)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        outer.addWidget(self.title_label)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 1000)
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        outer.addWidget(self.progress)

        self._apply_content()
        self._load_thumb()
        self._refresh_selected_style()

    def _apply_content(self) -> None:
        b = self.bookmark
        pal = theme.current_palette()
        title = str(b.get("title") or b.get("url") or "")
        self.title_label.setText(title)
        self.title_label.setStyleSheet(f"color: {pal['text']}; background: transparent;")
        meta_parts = [title]
        if b.get("channel_title"):
            meta_parts.append(str(b["channel_title"]))
        if b.get("category"):
            meta_parts.append(str(b["category"]))
        reason = str(b.get("unavailable_reason") or "").strip()
        if reason:
            meta_parts.append(reason)
        self.setToolTip("  ·  ".join(meta_parts))

        kind = b.get("kind") or "video"
        is_playlist = kind == "playlist" or bool(str(b.get("list_id") or "").strip())
        self.playlist_badge.setVisible(is_playlist)

        duration = int(b.get("duration") or 0)
        if reason:
            self.thumb_label.setPixmap(QPixmap())
            self.thumb_label.setText(tr("badge_unavailable"))
            self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.thumb_label.setStyleSheet(
                f"background: {pal['surface']}; color: {pal['danger']};"
                "border-radius: 10px; padding: 6px; font-weight: 600; font-size: 11px;"
            )
            self.thumb_label.setToolTip(reason)
            self.duration_label.setVisible(False)
        else:
            if self.thumb_label.text():
                self.thumb_label.setText("")
                self.thumb_label.setStyleSheet("")
                self.thumb_label.setToolTip("")
            if duration > 0:
                self.duration_label.setText(format_duration(duration))
                self.duration_label.setVisible(True)
            elif kind == "link":
                self.duration_label.setText(tr("badge_link"))
                self.duration_label.setVisible(True)
            elif kind == "playlist":
                self.duration_label.setText(tr("badge_playlist"))
                self.duration_label.setVisible(True)
            else:
                self.duration_label.setVisible(False)

        ratio = progress_ratio(b)
        if is_in_progress(b) and ratio > 0:
            self.progress.setValue(int(ratio * 1000))
            self.progress.setVisible(True)
        else:
            self.progress.setVisible(False)

    def _load_thumb(self) -> None:
        if str(self.bookmark.get("unavailable_reason") or "").strip():
            path, _url = metadata.thumbnail_target(self.bookmark)
            self._path = str(path) if path else None
            return
        local = self.thumbs.ensure(self.bookmark)
        path, _url = metadata.thumbnail_target(self.bookmark)
        self._path = local or (str(path) if path else None)
        self._set_thumb_pixmap(local)
        try:
            self.thumbs.loaded.connect(self._on_thumb_loaded)
        except Exception:  # noqa: BLE001
            pass

    def _set_thumb_pixmap(self, path: str | None) -> None:
        if str(self.bookmark.get("unavailable_reason") or "").strip():
            return
        kind = self.bookmark.get("kind") or "video"
        pm = rounded_thumb(path, self.THUMB_W, self.THUMB_H, self.thumbs, fallback_kind=kind)
        self.thumb_label.setPixmap(pm)

    def _on_thumb_loaded(self, path: str) -> None:
        if self._path and path == self._path:
            self._set_thumb_pixmap(path)

    def set_selected(self, selected: bool) -> None:
        if self.selected != selected:
            self.selected = selected
            self._refresh_selected_style()

    def _refresh_selected_style(self) -> None:
        self.setProperty("selected", "true" if self.selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(int(self.bookmark.get("id") or 0))
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(int(self.bookmark.get("id") or 0))
        super().mouseDoubleClickEvent(event)


class SidebarDelegate(QStyledItemDelegate):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.palette_tokens = theme.current_palette()

    def refresh_theme(self) -> None:
        self.palette_tokens = theme.current_palette()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), 32)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self.palette_tokens
        rect = QRectF(option.rect).adjusted(4, 2, -4, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            color = QColor(p["accent"])
            color.setAlpha(42)
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 8, 8)
        elif hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p["hover"]))
            painter.drawRoundedRect(rect, 8, 8)
        text_color = QColor(p["accent_hover"] if selected else p["text_secondary"])
        count_color = QColor(p["accent_hover"] if selected else p["text_muted"])
        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        count = index.data(COUNT_ROLE)
        font = QFont(option.font)
        font.setPointSize(10)
        font.setBold(selected)
        painter.setFont(font)
        painter.setPen(text_color)
        count_w = 44 if count is not None else 0
        text_rect = QRectF(rect.left() + 10, rect.top(), rect.width() - 20 - count_w, rect.height())
        fm = QFontMetrics(font)
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         fm.elidedText(name, Qt.TextElideMode.ElideRight, int(text_rect.width())))
        if count is not None:
            count_rect = QRectF(rect.right() - 10 - count_w, rect.top(), count_w, rect.height())
            cfont = QFont(option.font)
            cfont.setPointSize(9)
            painter.setFont(cfont)
            painter.setPen(count_color)
            painter.drawText(count_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), str(count))
        painter.restore()


class SidebarSplitterHandle(QSplitterHandle):
    """Thin full-width divider with a small centered grip; highlights on hover."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setCursor(Qt.CursorShape.SplitVCursor)
        self.setToolTip(tr("sidebar_resize_handle"))

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = theme.current_palette()
        hover = self.underMouse()
        y = self.height() / 2.0
        line_color = QColor(p["border_strong"] if hover else p["border"])
        painter.setPen(QPen(line_color, 1))
        painter.drawLine(0, int(y), self.width(), int(y))
        # Small centered grip with three dots, breaking the line slightly.
        pill_w, pill_h = 34.0, 7.0
        pill = QRectF((self.width() - pill_w) / 2.0, y - pill_h / 2.0, pill_w, pill_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p["deep"]))
        painter.drawRoundedRect(pill, 3.5, 3.5)
        painter.setBrush(QColor(p["accent_hover"] if hover else p["text_muted"]))
        cx = self.width() / 2.0
        for dx in (-6.0, 0.0, 6.0):
            painter.drawEllipse(QRectF(cx + dx - 1.25, y - 1.25, 2.5, 2.5))
        painter.end()


class SidebarSplitter(QSplitter):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setObjectName("SidebarSplitter")
        self.setChildrenCollapsible(False)
        self.setHandleWidth(9)

    def createHandle(self):  # noqa: N802
        return SidebarSplitterHandle(self.orientation(), self)


class Sidebar(QFrame):
    filter_changed = Signal(str, str)
    add_category_requested = Signal()
    rename_category_requested = Signal(str)
    delete_category_requested = Signal(str)
    section_sizes_changed = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setMinimumWidth(210)
        self.setMaximumWidth(310)
        self._delegate = SidebarDelegate(self)
        self._active_filter: tuple[str, str] = ("smart", "all")

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 8, 10)
        root.setSpacing(0)

        self.section_splitter = SidebarSplitter(Qt.Orientation.Vertical, self)
        root.addWidget(self.section_splitter, 1)

        # Collections section
        collections_panel = QWidget(self.section_splitter)
        collections_panel.setMinimumHeight(60)
        col_lay = QVBoxLayout(collections_panel)
        col_lay.setContentsMargins(0, 0, 0, 0)
        col_lay.setSpacing(4)
        col_lay.addWidget(self._header(tr("sidebar_collections")))
        self.collections_list = self._make_list()
        col_lay.addWidget(self.collections_list, 1)
        self.section_splitter.addWidget(collections_panel)

        # Categories section
        categories_panel = QWidget(self.section_splitter)
        categories_panel.setMinimumHeight(70)
        cat_lay = QVBoxLayout(categories_panel)
        cat_lay.setContentsMargins(0, 0, 0, 0)
        cat_lay.setSpacing(4)
        cat_header = QHBoxLayout()
        cat_header.setContentsMargins(2, 0, 2, 0)
        cat_header.addWidget(self._header(tr("sidebar_categories")), 1)
        self.add_cat_btn = QToolButton(self)
        self.add_cat_btn.setObjectName("SidebarAddButton")
        self.add_cat_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.add_cat_btn.setIconSize(QSize(14, 14))
        self.add_cat_btn.setIcon(theme.plus_icon("accent_hover", "on_accent"))
        self.add_cat_btn.setText(" " + tr("btn_add"))
        self.add_cat_btn.setToolTip(tr("add_category"))
        self.add_cat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_cat_btn.setFixedHeight(24)
        self.add_cat_btn.clicked.connect(self.add_category_requested.emit)
        cat_header.addWidget(self.add_cat_btn)
        cat_lay.addLayout(cat_header)
        self.cat_hint = QLabel(tr("categories_hint"), categories_panel)
        self.cat_hint.setObjectName("MutedSmall")
        self.cat_hint.setWordWrap(True)
        self.cat_hint.setVisible(False)
        cat_lay.addWidget(self.cat_hint)
        self.categories_list = self._make_list()
        self.categories_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.categories_list.customContextMenuRequested.connect(self._category_menu)
        self.categories_list.setToolTip(tr("categories_hint"))
        cat_lay.addWidget(self.categories_list, 1)
        self.section_splitter.addWidget(categories_panel)

        # Tags section
        tags_panel = QWidget(self.section_splitter)
        tags_panel.setMinimumHeight(60)
        tags_lay = QVBoxLayout(tags_panel)
        tags_lay.setContentsMargins(0, 0, 0, 0)
        tags_lay.setSpacing(4)
        tags_lay.addWidget(self._header(tr("sidebar_tags")))
        self.tags_list = self._make_list()
        tags_lay.addWidget(self.tags_list, 1)
        self.section_splitter.addWidget(tags_panel)

        self.section_splitter.setSizes([270, 310, 190])
        self.section_splitter.splitterMoved.connect(self._on_sections_moved)
        self.collections_list.currentItemChanged.connect(self._on_select)
        self.categories_list.currentItemChanged.connect(self._on_select)
        self.tags_list.currentItemChanged.connect(self._on_select)

    def _on_sections_moved(self, _pos: int, _index: int) -> None:
        sizes = self.section_sizes()
        if len(sizes) == 3 and all(s > 0 for s in sizes):
            self.section_sizes_changed.emit(sizes)

    def section_sizes(self) -> list[int]:
        return [int(s) for s in self.section_splitter.sizes()]

    def set_section_sizes(self, sizes: list[int] | tuple[int, ...]) -> None:
        try:
            values = [int(s) for s in sizes]
        except (TypeError, ValueError):
            return
        if len(values) != 3 or any(v <= 20 for v in values):
            return
        self.section_splitter.setSizes(values)

    def _header(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("SectionHeader")
        return lbl

    def _make_list(self) -> QListWidget:
        lw = QListWidget(self)
        lw.setItemDelegate(self._delegate)
        lw.setMouseTracking(True)
        lw.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        lw.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return lw

    def _add_item(self, lw: QListWidget, name: str, count: int | None, filter_data: tuple[str, str]) -> QListWidgetItem:
        item = QListWidgetItem(name)
        item.setData(COUNT_ROLE, count)
        item.setData(FILTER_ROLE, filter_data)
        item.setToolTip(name)
        lw.addItem(item)
        return item

    def set_data(self, bookmarks: list[dict[str, Any]], categories: list[str], tags: list[str],
                 active_filter: tuple[str, str]) -> None:
        self._active_filter = active_filter
        for lw in (self.collections_list, self.categories_list, self.tags_list):
            lw.blockSignals(True)
            lw.clear()
        recent_count = min(len(bookmarks), 20)
        smart = [
            ("all", tr("col_all"), len(bookmarks)),
            ("progress", tr("col_progress"), sum(1 for b in bookmarks if is_in_progress(b))),
            ("favorites", tr("col_favorites"), sum(1 for b in bookmarks if b.get("favorite"))),
            ("unwatched", tr("col_unwatched"), sum(1 for b in bookmarks if not b.get("watched"))),
            ("watched", tr("col_watched"), sum(1 for b in bookmarks if b.get("watched"))),
            ("playlists", tr("col_playlists"), sum(1 for b in bookmarks if (b.get("kind") == "playlist" or b.get("list_id")))),
            ("links", tr("col_links"), sum(1 for b in bookmarks if b.get("kind") in ("link", "media"))),
            ("recent", tr("col_recent"), recent_count),
        ]
        selected_item: QListWidgetItem | None = None
        for key, label, count in smart:
            item = self._add_item(self.collections_list, label, count, ("smart", key))
            if active_filter == ("smart", key):
                selected_item = item
        cat_counts: dict[str, int] = {}
        for b in bookmarks:
            c = str(b.get("category") or "")
            if c:
                cat_counts[c] = cat_counts.get(c, 0) + 1
        for c in categories:
            item = self._add_item(self.categories_list, c, cat_counts.get(c, 0), ("category", c))
            if active_filter == ("category", c):
                selected_item = item
        self.cat_hint.setVisible(bool(categories))
        tag_counts: dict[str, int] = {}
        for b in bookmarks:
            for t in b.get("tags") or []:
                tag_counts[str(t)] = tag_counts.get(str(t), 0) + 1
        for t in tags:
            item = self._add_item(self.tags_list, t, tag_counts.get(t, 0), ("tag", t))
            if active_filter == ("tag", t):
                selected_item = item
        if not tags:
            item = QListWidgetItem(tr("no_tags"))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setData(COUNT_ROLE, None)
            self.tags_list.addItem(item)
        for lw in (self.collections_list, self.categories_list, self.tags_list):
            lw.blockSignals(False)
        if selected_item is not None:
            # select without emitting signal loops
            for lw in (self.collections_list, self.categories_list, self.tags_list):
                lw.blockSignals(True)
                lw.setCurrentRow(-1)
                for i in range(lw.count()):
                    if lw.item(i) is selected_item:
                        lw.setCurrentItem(lw.item(i))
                        break
                lw.blockSignals(False)

    def _on_select(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        data = current.data(FILTER_ROLE)
        if not data:
            return
        sender = self.sender()
        for lw in (self.collections_list, self.categories_list, self.tags_list):
            if lw is not sender:
                lw.blockSignals(True)
                lw.setCurrentRow(-1)
                lw.blockSignals(False)
        kind, value = data
        self._active_filter = (kind, value)
        self.filter_changed.emit(kind, value)

    def select_filter(self, kind: str, value: str) -> None:
        """Programmatically select a sidebar row without emitting."""
        for lw in (self.collections_list, self.categories_list, self.tags_list):
            lw.blockSignals(True)
            lw.setCurrentRow(-1)
            for i in range(lw.count()):
                it = lw.item(i)
                if it.data(FILTER_ROLE) == (kind, value):
                    lw.setCurrentItem(it)
                    break
            lw.blockSignals(False)
        self._active_filter = (kind, value)

    def refresh_theme(self) -> None:
        self._delegate.refresh_theme()
        self.add_cat_btn.setIcon(theme.plus_icon("accent_hover", "on_accent"))
        self.collections_list.viewport().update()
        self.categories_list.viewport().update()
        self.tags_list.viewport().update()
        for index in (1, 2):
            handle = self.section_splitter.handle(index)
            if handle is not None:
                handle.update()

    def _category_menu(self, pos: QPoint) -> None:
        item = self.categories_list.itemAt(pos)
        if item is None:
            return
        data = item.data(FILTER_ROLE)
        if not data:
            return
        kind, name = data
        menu = QMenu(self)
        act_rename = menu.addAction(tr("category_rename"))
        act_delete = menu.addAction(tr("detail_delete"))
        chosen = menu.exec(self.categories_list.viewport().mapToGlobal(pos))
        if chosen is act_rename:
            self.rename_category_requested.emit(name)
        elif chosen is act_delete:
            self.delete_category_requested.emit(name)
