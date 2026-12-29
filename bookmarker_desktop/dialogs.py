"""Add / Edit / Settings dialogs."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import metadata, paths, quota, theme
from .db import Database
from .desktop_integration import install_launcher
from .i18n import tr
from .importer import (
    export_browser_html,
    import_browser_html,
    import_legacy_dump,
)
from .urls import extract_urls
from .worker import run_async


def _category_combo(parent: QWidget, categories: list[str], current: str = "") -> QComboBox:
    """Editable category picker with a visible dropdown and substring search."""
    combo = QComboBox(parent)
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setMaxVisibleItems(18)
    combo.addItem("")
    for c in categories:
        combo.addItem(c)
    combo.setCurrentText(current)
    if combo.completer() is not None:
        combo.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    return combo


class AddDialog(QDialog):
    def __init__(self, db: Database, default_text: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(tr("add_title"))
        self.setMinimumWidth(560)
        self.urls: list[str] = []
        self.category = ""
        self.tags: list[str] = []
        self.notes = ""
        self.fetch_metadata = True

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        title = QLabel(tr("add_title"), self)
        title.setObjectName("PageTitle")
        root.addWidget(title)
        hint = QLabel(tr("add_hint"), self)
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.urls_edit = QPlainTextEdit(self)
        self.urls_edit.setPlaceholderText(tr("add_urls_placeholder"))
        self.urls_edit.setMinimumHeight(110)
        if default_text:
            self.urls_edit.setPlainText(default_text)
        root.addWidget(self.urls_edit)

        form = QFormLayout()
        form.setSpacing(8)
        self.category_combo = _category_combo(self, db.get_categories())
        if self.category_combo.lineEdit() is not None:
            self.category_combo.lineEdit().setPlaceholderText(tr("add_category_auto"))
        form.addRow(tr("add_category_auto"), self.category_combo)
        self.tags_edit = QLineEdit(self)
        self.tags_edit.setPlaceholderText(tr("tags_placeholder"))
        form.addRow(tr("add_tags_label"), self.tags_edit)
        self.notes_edit = QLineEdit(self)
        self.notes_edit.setPlaceholderText(tr("notes_placeholder"))
        form.addRow(tr("add_notes_label"), self.notes_edit)
        root.addLayout(form)

        self.fetch_cb = QCheckBox(tr("add_fetch_metadata"), self)
        self.fetch_cb.setChecked(not paths.offline_mode())
        self.fetch_cb.setEnabled(not paths.offline_mode())
        root.addWidget(self.fetch_cb)
        if paths.offline_mode():
            off = QLabel(tr("add_offline_hint"), self)
            off.setObjectName("MutedSmall")
            off.setWordWrap(True)
            root.addWidget(off)

        buttons = QDialogButtonBox(self)
        ok_btn = buttons.addButton(tr("add_submit"), QDialogButtonBox.ButtonRole.AcceptRole)
        ok_btn.setProperty("accent", "true")
        ok_btn.setDefault(True)
        cancel_btn = buttons.addButton(tr("btn_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        cancel_btn.clicked.connect(self.reject)
        ok_btn.clicked.connect(self._on_accept)
        root.addWidget(buttons)

    def _on_accept(self) -> None:
        urls = extract_urls(self.urls_edit.toPlainText())
        if not urls:
            QMessageBox.warning(self, tr("error_title"), tr("add_nothing"))
            return
        if urls:
            # normalize missing scheme via extractor (already adds https:// for known hosts)
            pass
        self.urls = urls
        self.category = self.category_combo.currentText().strip()
        self.tags = list(dict.fromkeys([t.strip().lstrip("#") for t in self.tags_edit.text().split(",") if t.strip()]))
        self.notes = self.notes_edit.text().strip()
        self.fetch_metadata = bool(self.fetch_cb.isChecked())
        self.accept()


class EditDialog(QDialog):
    def __init__(self, bookmark: dict[str, Any], categories: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.bookmark = bookmark
        self.updates: dict[str, Any] = {}
        self.setWindowTitle(tr("detail_edit"))
        self.setMinimumWidth(540)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)
        self.title_edit = QLineEdit(str(bookmark.get("title") or ""), self)
        form.addRow(tr("edit_title"), self.title_edit)
        self.url_edit = QLineEdit(str(bookmark.get("url") or ""), self)
        self.url_edit.setReadOnly(True)
        form.addRow(tr("add_urls_label"), self.url_edit)
        self.category_combo = _category_combo(self, categories, str(bookmark.get("category") or ""))
        form.addRow(tr("detail_category"), self.category_combo)
        self.channel_edit = QLineEdit(str(bookmark.get("channel_title") or ""), self)
        form.addRow(tr("detail_channel"), self.channel_edit)
        self.tags_edit = QLineEdit(", ".join(str(t) for t in (bookmark.get("tags") or [])), self)
        form.addRow(tr("detail_tags"), self.tags_edit)
        root.addLayout(form)
        desc_lbl = QLabel(tr("detail_description"), self)
        desc_lbl.setObjectName("SectionHeader")
        root.addWidget(desc_lbl)
        self.desc_edit = QPlainTextEdit(self)
        self.desc_edit.setPlainText(str(bookmark.get("description") or ""))
        self.desc_edit.setMinimumHeight(150)
        root.addWidget(self.desc_edit)
        buttons = QDialogButtonBox(self)
        save_btn = buttons.addButton(tr("btn_save"), QDialogButtonBox.ButtonRole.AcceptRole)
        save_btn.setProperty("accent", "true")
        save_btn.setDefault(True)
        cancel_btn = buttons.addButton(tr("btn_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        cancel_btn.clicked.connect(self.reject)
        save_btn.clicked.connect(self._on_save)
        root.addWidget(buttons)

    def _on_save(self) -> None:
        self.updates = {
            "title": self.title_edit.text().strip() or str(self.bookmark.get("title") or ""),
            "category": self.category_combo.currentText().strip(),
            "channel_title": self.channel_edit.text().strip(),
            "description": self.desc_edit.toPlainText(),
            "tags": list(dict.fromkeys([t.strip().lstrip("#") for t in self.tags_edit.text().split(",") if t.strip()])),
        }
        self.accept()


class SettingsDialog(QDialog):
    settings_changed = Signal()
    data_changed = Signal()

    def __init__(self, db: Database, parent: QWidget | None = None, initial_tab: int = 0):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(tr("settings_title"))
        self.setMinimumSize(720, 680)
        self.data_touched = False
        self.settings_saved = False
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        self._build_general_tab()
        self._build_youtube_tab()
        self._build_data_tab()
        self._load_settings()
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

        buttons = QDialogButtonBox(self)
        save_btn = buttons.addButton(tr("btn_save"), QDialogButtonBox.ButtonRole.AcceptRole)
        save_btn.setProperty("accent", "true")
        save_btn.setDefault(True)
        cancel_btn = buttons.addButton(tr("btn_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        cancel_btn.clicked.connect(self.reject)
        save_btn.clicked.connect(self._on_accept)
        root.addWidget(buttons)

    # ---------- General tab ----------
    def _build_general_tab(self) -> None:
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        inner = QWidget(scroll)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        h = QLabel(tr("section_appearance"), inner)
        h.setObjectName("SectionHeader")
        lay.addWidget(h)
        form = QFormLayout()
        form.setSpacing(8)
        self.theme_combo = QComboBox(inner)
        for key in theme.THEME_KEYS:
            self.theme_combo.addItem(tr(f"theme_{key}"), key)
        form.addRow(tr("theme"), self.theme_combo)
        self.lang_combo = QComboBox(inner)
        self.lang_combo.addItem(tr("lang_et"), "et")
        self.lang_combo.addItem(tr("lang_en"), "en")
        form.addRow(tr("language"), self.lang_combo)
        lay.addLayout(form)

        h2 = QLabel(tr("section_behaviour"), inner)
        h2.setObjectName("SectionHeader")
        lay.addWidget(h2)
        self.autoplay_cb = QCheckBox(tr("autoplay_on_open"), inner)
        self.clipboard_cb = QCheckBox(tr("clipboard_suggest"), inner)
        self.remember_cb = QCheckBox(tr("remember_volume"), inner)
        lay.addWidget(self.autoplay_cb)
        lay.addWidget(self.clipboard_cb)
        lay.addWidget(self.remember_cb)
        form2 = QFormLayout()
        self.view_combo = QComboBox(inner)
        self.view_combo.addItem(tr("view_cards"), "cards")
        self.view_combo.addItem(tr("view_list"), "list")
        form2.addRow(tr("view_mode_label"), self.view_combo)
        lay.addLayout(form2)

        h3 = QLabel(tr("section_desktop"), inner)
        h3.setObjectName("SectionHeader")
        lay.addWidget(h3)
        hint = QLabel(tr("install_desktop_hint"), inner)
        hint.setObjectName("MutedSmall")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.install_btn = QPushButton(tr("install_desktop"), inner)
        self.install_btn.clicked.connect(self._on_install_desktop)
        lay.addWidget(self.install_btn)
        self.install_status = QLabel("", inner)
        self.install_status.setObjectName("MutedSmall")
        self.install_status.setWordWrap(True)
        lay.addWidget(self.install_status)
        shortcut_lbl = QLabel(tr("shortcuts_text"), inner)
        shortcut_lbl.setObjectName("MutedSmall")
        lay.addSpacing(8)
        sh = QLabel(tr("shortcuts_title"), inner)
        sh.setObjectName("SectionHeader")
        lay.addWidget(sh)
        lay.addWidget(shortcut_lbl)
        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.tabs.addTab(page, tr("tab_general"))

    # ---------- YouTube / quota tab ----------
    def _build_youtube_tab(self) -> None:
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        inner = QWidget(scroll)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(9)

        h = QLabel(tr("yt_mode_label"), inner)
        h.setObjectName("SectionHeader")
        lay.addWidget(h)
        self.mode_group = QButtonGroup(self)
        self.mode_radios: dict[str, QRadioButton] = {}
        self.mode_descs: dict[str, QLabel] = {}
        for mode in ("save", "keyless", "full"):
            rb = QRadioButton(tr(f"mode_{mode}"), inner)
            self.mode_radios[mode] = rb
            self.mode_group.addButton(rb)
            lay.addWidget(rb)
            desc = QLabel(tr(f"mode_{mode}_desc"), inner)
            desc.setObjectName("MutedSmall")
            desc.setWordWrap(True)
            desc.setIndent(24)
            self.mode_descs[mode] = desc
            lay.addWidget(desc)
            rb.toggled.connect(lambda checked, m=mode: self._apply_mode_preset(m) if checked and not self._loading else None)

        lay.addWidget(self._sep(inner))

        form = QFormLayout()
        form.setSpacing(8)
        self.comments_combo = QComboBox(inner)
        self.comments_combo.addItem(tr("comments_off"), "off")
        self.comments_combo.addItem(tr("comments_click"), "click")
        self.comments_combo.addItem(tr("comments_auto"), "auto")
        form.addRow(tr("comments_mode"), self.comments_combo)
        lay.addLayout(form)
        self.comments_pages_cb = QCheckBox(tr("comments_pages_on_demand"), inner)
        lay.addWidget(self.comments_pages_cb)

        self.auto_playlist_cb = QCheckBox(tr("auto_playlist_search"), inner)
        lay.addWidget(self.auto_playlist_cb)
        hint1 = QLabel(tr("auto_playlist_search_hint"), inner)
        hint1.setObjectName("MutedSmall")
        hint1.setWordWrap(True)
        hint1.setIndent(24)
        lay.addWidget(hint1)

        self.playlist_load_cb = QCheckBox(tr("playlist_load"), inner)
        lay.addWidget(self.playlist_load_cb)
        pages_row = QHBoxLayout()
        pages_row.setContentsMargins(24, 0, 0, 0)
        pages_row.addWidget(QLabel(tr("playlist_max_pages"), inner))
        self.playlist_pages_spin = QSpinBox(inner)
        self.playlist_pages_spin.setRange(1, 50)
        pages_row.addWidget(self.playlist_pages_spin)
        pages_row.addStretch(1)
        lay.addLayout(pages_row)
        hint2 = QLabel(tr("playlist_pages_hint"), inner)
        hint2.setObjectName("MutedSmall")
        hint2.setWordWrap(True)
        hint2.setIndent(24)
        lay.addWidget(hint2)

        self.channel_playlists_cb = QCheckBox(tr("channel_playlists"), inner)
        lay.addWidget(self.channel_playlists_cb)
        self.related_cb = QCheckBox(tr("related_videos"), inner)
        lay.addWidget(self.related_cb)
        self.related_warn = QLabel(tr("related_warning"), inner)
        pal = theme.current_palette()
        self.related_warn.setStyleSheet(f"color: {pal['danger']};")
        self.related_warn.setWordWrap(True)
        self.related_warn.setIndent(24)
        lay.addWidget(self.related_warn)
        self.auto_stats_cb = QCheckBox(tr("auto_stats_refresh"), inner)
        lay.addWidget(self.auto_stats_cb)
        hint3 = QLabel(tr("auto_stats_refresh_hint"), inner)
        hint3.setObjectName("MutedSmall")
        hint3.setWordWrap(True)
        hint3.setIndent(24)
        lay.addWidget(hint3)

        lay.addWidget(self._sep(inner))

        form2 = QFormLayout()
        form2.setSpacing(8)
        self.ttl_combo = QComboBox(inner)
        self.ttl_combo.addItem(tr("ttl_24h"), "24h")
        self.ttl_combo.addItem(tr("ttl_7d"), "7d")
        self.ttl_combo.addItem(tr("ttl_manual"), "manual")
        form2.addRow(tr("cache_ttl"), self.ttl_combo)
        self.daily_limit_spin = QSpinBox(inner)
        self.daily_limit_spin.setRange(0, 50000)
        self.daily_limit_spin.setSingleStep(500)
        form2.addRow(tr("daily_limit"), self.daily_limit_spin)
        lay.addLayout(form2)

        self.api_key_edit = QLineEdit(inner)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(tr("api_key_placeholder"))
        form3 = QFormLayout()
        form3.addRow(tr("api_key"), self.api_key_edit)
        lay.addLayout(form3)
        key_hint = QLabel(tr("api_key_hint"), inner)
        key_hint.setObjectName("MutedSmall")
        key_hint.setWordWrap(True)
        lay.addWidget(key_hint)

        quota_box = QFrame(inner)
        quota_box.setObjectName("PanelCard")
        ql = QVBoxLayout(quota_box)
        ql.setContentsMargins(12, 10, 12, 12)
        ql.setSpacing(6)
        qh = QLabel(tr("quota_breakdown"), quota_box)
        qh.setObjectName("SectionHeader")
        ql.addWidget(qh)
        self.quota_label = QLabel("", quota_box)
        self.quota_label.setStyleSheet("font-weight: 600;")
        ql.addWidget(self.quota_label)
        self.quota_bar = QProgressBar(quota_box)
        self.quota_bar.setRange(0, 1000)
        self.quota_bar.setFixedHeight(8)
        self.quota_bar.setTextVisible(False)
        ql.addWidget(self.quota_bar)
        self.quota_detail = QLabel("", quota_box)
        self.quota_detail.setObjectName("MutedSmall")
        self.quota_detail.setWordWrap(True)
        ql.addWidget(self.quota_detail)
        self.quota_exhausted = QLabel(tr("quota_exceeded_today"), quota_box)
        self.quota_exhausted.setWordWrap(True)
        self.quota_exhausted.setStyleSheet(f"color: {pal['danger']}; font-weight: 600;")
        self.quota_exhausted.setVisible(False)
        ql.addWidget(self.quota_exhausted)
        self.quota_refresh_btn = QPushButton(tr("quota_refresh"), quota_box)
        self.quota_refresh_btn.clicked.connect(self._update_quota_view)
        ql.addWidget(self.quota_refresh_btn)
        lay.addWidget(quota_box)

        save_note = QLabel(tr("quota_save_note"), inner)
        save_note.setObjectName("MutedSmall")
        save_note.setWordWrap(True)
        lay.addWidget(save_note)
        zero_note = QLabel(tr("zero_cost_note"), inner)
        zero_note.setObjectName("MutedSmall")
        zero_note.setWordWrap(True)
        lay.addWidget(zero_note)
        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.tabs.addTab(page, tr("tab_youtube"))

    # ---------- Data tab ----------
    def _build_data_tab(self) -> None:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        self.stats_label = QLabel("", page)
        self.stats_label.setWordWrap(True)
        self.stats_label.setObjectName("Muted")
        lay.addWidget(self.stats_label)
        folder_row = QHBoxLayout()
        fl = QLabel(tr("data_folder") + ":", page)
        fl.setObjectName("MutedSmall")
        folder_row.addWidget(fl)
        folder_val = QLabel(str(paths.data_dir()), page)
        folder_val.setObjectName("MutedSmall")
        folder_val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        folder_row.addWidget(folder_val, 1)
        lay.addLayout(folder_row)

        legacy_row = QHBoxLayout()
        self.legacy_btn = QPushButton(tr("data_import_legacy"), page)
        self.legacy_btn.clicked.connect(self._on_import_legacy)
        legacy_row.addWidget(self.legacy_btn)
        legacy_row.addStretch(1)
        lay.addLayout(legacy_row)
        lh = QLabel(tr("data_import_legacy_hint"), page)
        lh.setObjectName("MutedSmall")
        lh.setWordWrap(True)
        lay.addWidget(lh)

        browser_row = QHBoxLayout()
        self.browser_btn = QPushButton(tr("data_import_browser"), page)
        self.browser_btn.clicked.connect(self._on_import_browser)
        browser_row.addWidget(self.browser_btn)
        browser_row.addStretch(1)
        lay.addLayout(browser_row)
        bh = QLabel(tr("data_import_browser_hint"), page)
        bh.setObjectName("MutedSmall")
        bh.setWordWrap(True)
        lay.addWidget(bh)

        lay.addWidget(self._sep(page))

        backup_row = QHBoxLayout()
        self.export_json_btn = QPushButton(tr("data_export_json"), page)
        self.export_json_btn.clicked.connect(self._on_export_json)
        backup_row.addWidget(self.export_json_btn)
        self.import_json_btn = QPushButton(tr("data_import_json"), page)
        self.import_json_btn.clicked.connect(self._on_import_json)
        backup_row.addWidget(self.import_json_btn)
        self.export_html_btn = QPushButton(tr("data_export_html"), page)
        self.export_html_btn.clicked.connect(self._on_export_html)
        backup_row.addWidget(self.export_html_btn)
        backup_row.addStretch(1)
        lay.addLayout(backup_row)

        lay.addWidget(self._sep(page))

        tools_row = QHBoxLayout()
        self.check_links_btn = QPushButton(tr("data_check_links"), page)
        self.check_links_btn.clicked.connect(self._on_check_links)
        tools_row.addWidget(self.check_links_btn)
        self.clear_cache_btn = QPushButton(tr("data_clear_cache"), page)
        self.clear_cache_btn.clicked.connect(self._on_clear_cache)
        tools_row.addWidget(self.clear_cache_btn)
        tools_row.addStretch(1)
        lay.addLayout(tools_row)

        self.data_status = QLabel("", page)
        self.data_status.setWordWrap(True)
        self.data_status.setObjectName("MutedSmall")
        lay.addWidget(self.data_status)
        lay.addStretch(1)
        self.tabs.addTab(page, tr("tab_data"))

    def _sep(self, parent: QWidget) -> QFrame:
        line = QFrame(parent)
        line.setObjectName("Separator")
        line.setFrameShape(QFrame.Shape.NoFrame)
        line.setMinimumHeight(1)
        return line

    # ---------- settings load/save ----------
    def _load_settings(self) -> None:
        self._loading = True
        s = self.db.get_settings()
        idx = self.theme_combo.findData(str(s.get("theme") or "system"))
        self.theme_combo.setCurrentIndex(max(0, idx))
        idx = self.lang_combo.findData(str(s.get("language") or "et"))
        self.lang_combo.setCurrentIndex(max(0, idx))
        self.autoplay_cb.setChecked(bool(s.get("autoplay_on_open", True)))
        self.clipboard_cb.setChecked(bool(s.get("clipboard_suggest", True)))
        self.remember_cb.setChecked(bool(s.get("remember_volume", True)))
        idx = self.view_combo.findData(str(s.get("view_mode") or "cards"))
        self.view_combo.setCurrentIndex(max(0, idx))

        mode = str(s.get("yt_mode") or "save")
        if mode not in self.mode_radios:
            mode = "save"
        self.mode_radios[mode].setChecked(True)
        idx = self.comments_combo.findData(str(s.get("comments_mode") or "off"))
        self.comments_combo.setCurrentIndex(max(0, idx))
        self.comments_pages_cb.setChecked(bool(s.get("comments_pages_on_demand", True)))
        self.auto_playlist_cb.setChecked(bool(s.get("auto_playlist_search", False)))
        self.playlist_load_cb.setChecked(bool(s.get("playlist_load", True)))
        self.playlist_pages_spin.setValue(int(s.get("playlist_max_pages", 1) or 1))
        self.channel_playlists_cb.setChecked(bool(s.get("channel_playlists", False)))
        self.related_cb.setChecked(bool(s.get("related_videos", False)))
        self.auto_stats_cb.setChecked(bool(s.get("auto_stats_refresh", False)))
        idx = self.ttl_combo.findData(str(s.get("cache_ttl") or "7d"))
        self.ttl_combo.setCurrentIndex(max(0, idx))
        try:
            daily_limit = int(s.get("daily_limit", 8000))
        except (TypeError, ValueError):
            daily_limit = 8000
        self.daily_limit_spin.setValue(max(0, min(50000, daily_limit)))
        self.api_key_edit.setText(str(s.get("youtube_api_key") or ""))
        self._update_quota_view()
        self._update_data_stats()
        self._loading = False

    def _apply_mode_preset(self, mode: str) -> None:
        if mode in ("save", "keyless"):
            self.comments_combo.setCurrentIndex(self.comments_combo.findData("off"))
            self.auto_playlist_cb.setChecked(False)
            self.playlist_load_cb.setChecked(True)
            self.playlist_pages_spin.setValue(1)
            self.channel_playlists_cb.setChecked(False)
            self.related_cb.setChecked(False)
            self.auto_stats_cb.setChecked(False)
        elif mode == "full":
            self.comments_combo.setCurrentIndex(self.comments_combo.findData("click"))
            self.auto_playlist_cb.setChecked(False)
            self.playlist_load_cb.setChecked(True)
            self.channel_playlists_cb.setChecked(False)
            self.related_cb.setChecked(False)
            self.auto_stats_cb.setChecked(False)

    def _collect_settings(self) -> dict[str, Any]:
        mode = "save"
        for m, rb in self.mode_radios.items():
            if rb.isChecked():
                mode = m
                break
        return {
            "theme": self.theme_combo.currentData(),
            "language": self.lang_combo.currentData(),
            "autoplay_on_open": self.autoplay_cb.isChecked(),
            "clipboard_suggest": self.clipboard_cb.isChecked(),
            "remember_volume": self.remember_cb.isChecked(),
            "view_mode": self.view_combo.currentData(),
            "yt_mode": mode,
            "comments_mode": self.comments_combo.currentData(),
            "comments_pages_on_demand": self.comments_pages_cb.isChecked(),
            "auto_playlist_search": self.auto_playlist_cb.isChecked(),
            "playlist_load": self.playlist_load_cb.isChecked(),
            "playlist_max_pages": int(self.playlist_pages_spin.value()),
            "channel_playlists": self.channel_playlists_cb.isChecked(),
            "related_videos": self.related_cb.isChecked(),
            "auto_stats_refresh": self.auto_stats_cb.isChecked(),
            "cache_ttl": self.ttl_combo.currentData(),
            "daily_limit": int(self.daily_limit_spin.value()),
            "youtube_api_key": self.api_key_edit.text().strip(),
        }

    def _on_accept(self) -> None:
        self.db.set_settings(self._collect_settings())
        self.settings_saved = True
        self.settings_changed.emit()
        self.accept()

    # ---------- quota view ----------
    def _update_quota_view(self) -> None:
        st = quota.status(self.db)
        limit = max(1, int(st["limit"]))
        self.quota_label.setText(tr("quota_today", used=st["units"], limit=st["limit"]))
        self.quota_bar.setRange(0, 1000)
        self.quota_bar.setValue(int(min(1000, st["units"] / limit * 1000)))
        if st["breakdown"]:
            lines = [f"• {label}: {units}" for label, units in sorted(st["breakdown"].items())]
            self.quota_detail.setText("\n".join(lines))
        else:
            self.quota_detail.setText(tr("quota_none"))
        self.quota_exhausted.setVisible(bool(st["exhausted"]))

    def _update_data_stats(self) -> None:
        st = self.db.stats()
        self.stats_label.setText(
            tr("data_stats", bookmarks=st["bookmarks"], categories=st["categories"],
               thumbs=st["thumbnails"], size=st["db_size_kb"])
        )

    # ---------- desktop integration ----------
    def _on_install_desktop(self) -> None:
        ok, detail = install_launcher()
        if ok:
            self.install_status.setText(tr("desktop_install_success"))
        else:
            self.install_status.setText(tr("desktop_install_error", err=detail))

    # ---------- data actions ----------
    def _mark_data_changed(self) -> None:
        self.data_touched = True
        self._update_data_stats()
        self.data_changed.emit()

    def _on_import_legacy(self) -> None:
        res = import_legacy_dump(self.db)
        if res.get("ok"):
            self.data_status.setText(tr("data_import_result", added=res.get("added", 0), skipped=res.get("skipped", 0)))
            self._mark_data_changed()
        else:
            self.data_status.setText(tr("data_import_failed", err=res.get("error", "")))

    def _on_import_browser(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("data_import_browser"), str(Path.home()), tr("file_filter_html") + ";;" + tr("file_filter_all")
        )
        if not path:
            return
        res = import_browser_html(self.db, path)
        if res.get("ok"):
            self.data_status.setText(tr("data_import_result", added=res.get("added", 0), skipped=res.get("skipped", 0)))
            self._mark_data_changed()
        else:
            self.data_status.setText(tr("data_import_failed", err=res.get("error", "")))

    def _on_export_json(self) -> None:
        default = paths.backups_dir() / f"bookmarker-backup-{datetime.now().strftime('%Y%m%d-%H%M')}.json"
        path, _ = QFileDialog.getSaveFileName(self, tr("data_export_json"), str(default), tr("file_filter_json"))
        if not path:
            return
        try:
            payload = self.db.export_backup()
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.data_status.setText(tr("data_export_result", path=path))
        except Exception as exc:  # noqa: BLE001
            self.data_status.setText(tr("data_import_failed", err=str(exc)))

    def _on_import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("data_import_json"), str(paths.backups_dir()), tr("file_filter_json") + ";;" + tr("file_filter_all")
        )
        if not path:
            return
        answer = QMessageBox.question(
            self, tr("data_import_json"), tr("confirm_import_json"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            res = self.db.import_backup(payload)
            self.data_status.setText(tr("data_import_result", added=res["added"], skipped=res["skipped"]))
            self._mark_data_changed()
            self._load_settings()
        except Exception as exc:  # noqa: BLE001
            self.data_status.setText(tr("data_import_failed", err=str(exc)))

    def _on_export_html(self) -> None:
        default = paths.backups_dir() / f"bookmarker-bookmarks-{datetime.now().strftime('%Y%m%d')}.html"
        path, _ = QFileDialog.getSaveFileName(self, tr("data_export_html"), str(default), tr("file_filter_html"))
        if not path:
            return
        try:
            n = export_browser_html(self.db, path)
            self.data_status.setText(tr("data_export_result", path=f"{path} ({n})"))
        except Exception as exc:  # noqa: BLE001
            self.data_status.setText(tr("data_import_failed", err=str(exc)))

    def _on_check_links(self) -> None:
        bookmarks = self.db.list_bookmarks()
        if not bookmarks:
            return
        self.check_links_btn.setEnabled(False)
        self.data_status.setText(tr("status_link_check_started"))

        def work() -> dict[str, Any]:
            ok = broken = 0
            changes: list[tuple[int, str]] = []
            for b in bookmarks:
                status, _detail = metadata.link_check_status(str(b.get("url") or ""))
                if status:
                    changes.append((int(b["id"]), status))
                if status == "ok":
                    ok += 1
                elif status == "broken":
                    broken += 1
            return {"ok": ok, "broken": broken, "changes": changes}

        def done(res: dict[str, Any]) -> None:
            from .db import now_iso

            checked_at = now_iso()
            for bid, status in res.get("changes") or []:
                try:
                    self.db.update_bookmark(int(bid), link_status=status, link_checked_at=checked_at)
                except Exception:  # noqa: BLE001
                    pass
            self.check_links_btn.setEnabled(True)
            self.data_status.setText(tr("data_link_check_result", ok=res["ok"], broken=res["broken"]))
            self._mark_data_changed()

        def failed(err: str) -> None:
            self.check_links_btn.setEnabled(True)
            self.data_status.setText(tr("data_import_failed", err=err))

        run_async(work, on_result=done, on_error=failed)

    def _on_clear_cache(self) -> None:
        answer = QMessageBox.question(
            self, tr("data_clear_cache"), tr("data_clear_cache") + "?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.db.clear_cache(remove_thumbs=True)
        self.data_status.setText(tr("data_clear_cache_done"))
        self._mark_data_changed()
