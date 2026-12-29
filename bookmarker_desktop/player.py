"""Built-in native video player dialog (QtMultimedia, keyless YouTube resolution)."""
from __future__ import annotations

import bisect
import re
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import metadata, paths, quota, theme
from .db import Database, now_iso
from .detail_panel import clear_layout
from .i18n import get_language, tr
from .mpris import MprisBridge, MprisService
from .stream_proxy import StreamProxyServer
from .urls import external_service, format_duration, is_rumble_video_id, parse_chapters, parse_timestamp
from .worker import run_async, run_async_buffered

SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]

_SUBTITLE_LANG_ET = {
    "et": "Eesti", "en": "Inglise", "ru": "Vene", "fi": "Soome", "sv": "Rootsi",
    "no": "Norra", "da": "Taani", "is": "Islandi", "de": "Saksa", "fr": "Prantsuse",
    "es": "Hispaania", "it": "Itaalia", "pt": "Portugali", "pt-BR": "Portugali (Brasiilia)",
    "pt-PT": "Portugali (Portugal)", "nl": "Hollandi", "pl": "Poola", "uk": "Ukraina",
    "cs": "Tšehhi", "sk": "Slovaki", "sl": "Sloveeni", "hr": "Horvaadi", "sr": "Serbia",
    "bs": "Bosnia", "lv": "Läti", "lt": "Leedu", "hu": "Ungari", "ro": "Rumeenia",
    "bg": "Bulgaaria", "el": "Kreeka", "tr": "Türgi", "ar": "Araabia", "he": "Heebrea",
    "iw": "Heebrea", "fa": "Pärsia", "hi": "Hindi", "bn": "Bengali", "ur": "Urdu",
    "ta": "Tamili", "te": "Telugu", "zh-Hans": "Hiina (lihtsustatud)",
    "zh-Hant": "Hiina (traditsiooniline)", "zh": "Hiina", "ja": "Jaapani", "ko": "Korea",
    "vi": "Vietnami", "th": "Tai", "id": "Indoneesia", "ms": "Malai", "ca": "Katalaani",
    "eu": "Baski", "gl": "Galeegi", "af": "Afrikaani", "sq": "Albaania", "hy": "Armeenia",
    "az": "Aserbaidžaani", "be": "Valgevene", "ka": "Gruusia", "kk": "Kasahhi",
    "ky": "Kõrgõzi", "uz": "Usbeki", "mn": "Mongoli", "ne": "Nepali", "si": "Singali",
    "sw": "Suahiili", "zu": "Zulu", "xh": "Xhosa", "yo": "Joruba", "ig": "Ibo",
    "ha": "Hausa", "am": "Amhari", "so": "Somaali", "tl": "Tagalogi", "fil": "Filipino",
    "ceb": "Cebuano", "jv": "Jaava", "su": "Sunda", "haw": "Havai", "mi": "Maoori",
    "sm": "Samoa", "to": "Tonga", "fj": "Fidži", "mg": "Malagasi", "eo": "Esperanto",
    "la": "Ladina", "cy": "Kõmri", "ga": "Iiri", "gd": "Gaeli", "br": "Bretooni",
    "fo": "Fääri", "lb": "Luksemburgi", "mt": "Malta", "mk": "Makedoonia",
    "yi": "Jidiši", "ku": "Kurdi", "ps": "Puštu", "sd": "Sindhi", "pa": "Pandžabi",
    "gu": "Gudžarati", "mr": "Marathi", "kn": "Kannada", "ml": "Malajalami",
    "my": "Birma", "km": "Khmeeri", "lo": "Lao", "bo": "Tiibeti", "ug": "Uiguuri",
    "tt": "Tatari", "tg": "Tadžiki", "tk": "Türkmeeni", "om": "Oromo", "ti": "Tigrinja",
}


def _api_wrap(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        data = fn(*args, **kwargs)
        return {"ok": True, "data": data}
    except quota.QuotaError as exc:
        return {"ok": False, "kind": "quota", "code": exc.code, "message": exc.message, "data": exc.data}
    except quota.ApiDisabledError as exc:
        return {"ok": False, "kind": "disabled", "message": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "kind": "error", "message": str(exc)}


def parse_subtitles(path: str | Path) -> list[tuple[int, int, str]]:
    """Parse .srt or .vtt subtitle files into (start_ms, end_ms, text) cues."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[tuple[int, int, str]] = []
    time_re = re.compile(r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}|\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}|\d{2}:\d{2}[,.]\d{1,3})")

    def to_ms(ts: str) -> int:
        ts = ts.replace(",", ".")
        parts = ts.split(":")
        if len(parts) == 2:
            h = 0
            m, s = parts
        else:
            h, m, s = parts
        sec = float(s)
        return int((int(h) * 3600 + int(m) * 60 + sec) * 1000)

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = time_re.search(lines[i])
        if not m:
            i += 1
            continue
        start = to_ms(m.group(1))
        end = to_ms(m.group(2))
        i += 1
        body: list[str] = []
        while i < len(lines) and lines[i].strip() != "":
            if time_re.search(lines[i]):
                break
            body.append(re.sub(r"<[^>]+>", "", lines[i]).strip())
            i += 1
        label = "\n".join([b for b in body if b]).strip()
        if label:
            cues.append((start, end, label))
    cues.sort(key=lambda c: c[0])
    return cues


class PlayerDialog(QDialog):
    bookmark_updated = Signal(int)
    quota_changed = Signal()
    library_changed = Signal()
    closed = Signal()

    def __init__(self, db: Database, parent: QWidget | None = None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(tr("player_title", title=tr("app_title")))
        self.setMinimumSize(900, 560)
        self.resize(1180, 740)
        self._last_normal_size = (self.width(), self.height())
        self._restore_player_window_state()
        self.current: dict[str, Any] | None = None
        self._generation = 0
        self._pending_start: float | None = None
        self._seek_target_ms = 0
        self._seek_applied = False
        self._autoplay_done = False
        self._started = False
        self._media_ready = False
        self._playable = False
        self._loading = False
        self._comments_loading = False
        self._expanded_comments: set[str] = set()
        self._comments_next = ""
        self._playlist_loaded: dict[str, Any] | None = None
        self._playlist_loading = False
        self._playlist_load_btn: QPushButton | None = None
        self._nav_items: list[dict[str, Any]] = []
        self._cancel_sub_url: str | None = None
        self._subs: list[tuple[int, int, str]] = []
        self._subs_starts: list[int] = []
        self._subs_enabled = False
        self._subs_loading = False
        self._subs_key = ""
        self._subs_language = ""
        self._subs_source_lang = ""
        self._subs_translate_to = ""
        self._translated_cues: dict[int, str] = {}
        self._translation_busy = False
        self._translation_retry_after = 0.0
        self._subs_version = 0
        self._caption_catalog: dict[str, Any] | None = None
        self._caption_catalog_key = ""
        self._catalog_loading = False
        self._selected_track_key: tuple[str, str, str] | None = None
        self._selected_translate_to = ""
        self._subtitle_font_px = 0
        self._subtitle_pad_v = 0
        self._subtitle_pad_h = 0
        self._dragging = False
        self._fullscreen = False
        self._video_fullscreen = False
        self._pre_fullscreen_maximized = False
        self._saved_right_visible = True
        self._saved_header_visible = True
        self._saved_controls_visible: dict[QWidget, bool] = {}
        self._loading_label_text = ""
        self._proxy: StreamProxyServer | None = None
        self._proxy_urls: list[str] = []
        self._audio_drift_ticks = 0
        self._last_audio_correction = 0.0
        self._audio_held = False
        self._awaiting_seek_frame = False
        self._seek_hold_started = 0.0
        self._last_sync_vpos = -1

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        # YouTube serves adaptive video and audio as two separate streams; this
        # second player plays the audio-only stream in sync with the video.
        self.audio_player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_player.setAudioOutput(self.audio_out)
        self._split_audio = False
        self._video_ready = False
        self._audio_ready = True
        self._audio_failed = False
        self._first_frame_seen = False
        self._expect_video = True
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(5000)
        self.progress_timer.timeout.connect(self.save_progress)
        self.audio_sync_timer = QTimer(self)
        self.audio_sync_timer.setInterval(1000)
        self.audio_sync_timer.timeout.connect(self._sync_audio)

        self._build_ui()
        self._connect_player()

        self._saved_volume = max(0.0, min(1.0, float(db.get_setting("volume", 0.8) or 0.8)))
        self.audio.setVolume(self._saved_volume)
        self.audio_out.setVolume(self._saved_volume)
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(int(self._saved_volume * 100))
        self.volume_slider.blockSignals(False)
        self._apply_saved_speed()
        self._update_volume_icon()
        self._setup_mpris()

    # ---------------- MPRIS (Linux media keys / desktop media widget) ----------------
    def _setup_mpris(self) -> None:
        self._mpris_bridge = MprisBridge(self)
        self.mpris = MprisService(self._mpris_bridge)
        b = self._mpris_bridge
        b.play.connect(self._mpris_play)
        b.pause.connect(self._mpris_pause)
        b.play_pause.connect(self._on_play_pause)
        b.next.connect(self._on_next)
        b.previous.connect(self._on_prev)
        b.stop.connect(self._on_stop)
        b.seek.connect(self._mpris_seek)
        b.set_position.connect(self._mpris_set_position)
        b.set_volume.connect(self._mpris_set_volume)
        b.raise_window.connect(self._mpris_raise)
        b.quit.connect(self._mpris_quit)
        try:
            self.mpris.start()
        except Exception:  # noqa: BLE001
            pass

    def _mpris_play(self) -> None:
        if self._media_ready:
            self._start_playing()
        elif self.current and not self._loading:
            self.open_bookmark(int(self.current["id"]), None)

    def _mpris_pause(self) -> None:
        self._audio_held = False
        self._awaiting_seek_frame = False
        self.player.pause()
        if self._split_audio:
            self.audio_player.pause()

    def _mpris_seek(self, offset_us: int) -> None:
        self.seek_to(max(0.0, self._playback_pos_seconds() + offset_us / 1_000_000.0))

    def _mpris_set_position(self, pos_us: int) -> None:
        self.seek_to(max(0.0, pos_us / 1_000_000.0))

    def _mpris_set_volume(self, vol: float) -> None:
        self.volume_slider.setValue(int(max(0.0, min(1.0, float(vol))) * 100))

    def _mpris_raise(self) -> None:
        parent = self.parent()
        if parent is not None and hasattr(parent, "showNormal"):
            parent.showNormal()
            parent.raise_()
            parent.activateWindow()

    def _mpris_quit(self) -> None:
        parent = self.parent()
        if parent is not None:
            parent.close()
        else:
            QApplication.instance().quit()

    def _mpris_status(self) -> str:
        st = self.player.playbackState()
        if st == QMediaPlayer.PlaybackState.PlayingState:
            return "Playing"
        if st == QMediaPlayer.PlaybackState.PausedState:
            return "Paused"
        return "Stopped"

    def _mpris_sync_metadata(self) -> None:
        b = self.current
        if not b:
            self.mpris.update_state(title="", artist="", length_us=0, art_url="")
            return
        art_url = str(b.get("thumb_url") or "")
        npath, _nurl = metadata.thumbnail_target(b)
        if npath is not None and npath.is_file():
            art_url = QUrl.fromLocalFile(str(npath)).toString()
        dur = float(b.get("duration") or 0)
        self.mpris.update_state(
            title=str(b.get("title") or ""),
            artist=str(b.get("channel_title") or b.get("category") or ""),
            length_us=int(dur * 1_000_000),
            art_url=art_url,
        )

    def _mpris_sync_nav(self) -> None:
        if not self._nav_items:
            self._collect_nav_items()
        idx = self._current_nav_index()
        total = len(self._nav_items)
        self.mpris.update_state(
            can_prev=idx > 0,
            can_next=0 <= idx < total - 1,
        )

    def _mpris_sync_status(self) -> None:
        try:
            self.mpris.update_state(status=self._mpris_status())
        except Exception:  # noqa: BLE001
            pass

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(self.splitter, 1)

        left = QWidget(self.splitter)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(8)
        self._left_layout = left_lay

        self.header_label = QLabel("", left)
        self.header_label.setObjectName("DetailTitle")
        self.header_label.setWordWrap(False)
        self.header_label.setTextFormat(Qt.TextFormat.PlainText)
        left_lay.addWidget(self.header_label)

        self.surface = QFrame(left)
        self.surface.setObjectName("PlayerSurface")
        self.surface.setMinimumSize(480, 280)
        surface_lay = QGridLayout(self.surface)
        surface_lay.setContentsMargins(0, 0, 0, 0)
        surface_lay.setSpacing(0)
        self.video_view = QGraphicsView(self.surface)
        self.video_view.setObjectName("VideoView")
        self.video_view.setStyleSheet("background: #000000; border: none;")
        self.video_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setFrameShape(QFrame.Shape.NoFrame)
        self.video_scene = QGraphicsScene(self.video_view)
        self.video_view.setScene(self.video_scene)
        self.video_item = QGraphicsVideoItem()
        self.video_item.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.video_scene.addItem(self.video_item)
        self.player.setVideoOutput(self.video_item)
        try:
            self.video_item.videoSink().videoFrameChanged.connect(self._on_video_frame)
        except Exception:  # noqa: BLE001
            pass
        surface_lay.addWidget(self.video_view, 0, 0)
        # Kept for tests/compatibility; this is the viewport widget that
        # receives mouse/wheel events over the video image.
        self.video = self.video_view.viewport()
        overlay = QWidget(self.surface)
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setStyleSheet("background: transparent;")
        ov = QVBoxLayout(overlay)
        ov.setContentsMargins(18, 14, 18, 14)
        self.volume_osd = QLabel("", overlay)
        self.volume_osd.setStyleSheet(
            "color: #ffffff; background: rgba(0,0,0,0.72); border-radius: 6px;"
            "padding: 5px 10px; font-size: 14px; font-weight: 600;"
        )
        self.volume_osd.setVisible(False)
        ov.addWidget(self.volume_osd, 0, Qt.AlignmentFlag.AlignRight)
        self._volume_osd_timer = QTimer(self)
        self._volume_osd_timer.setSingleShot(True)
        self._volume_osd_timer.setInterval(1000)
        self._volume_osd_timer.timeout.connect(self.volume_osd.hide)
        ov.addStretch(1)
        self.loading_label = QLabel("", overlay)
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setWordWrap(True)
        self.loading_label.setStyleSheet(
            "color: #ffffff; font-size: 15px; font-weight: 600; background: rgba(0,0,0,0.55);"
            "border-radius: 10px; padding: 14px 18px;"
        )
        self.loading_label.setVisible(False)
        ov.addWidget(self.loading_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.pause_indicator = QLabel(f"⏸  {tr('player_paused')}", overlay)
        self.pause_indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pause_indicator.setStyleSheet(
            "color: #ffffff; background: rgba(0,0,0,0.62); border-radius: 16px;"
            "padding: 14px 22px; font-size: 22px; font-weight: 700;"
        )
        self.pause_indicator.setVisible(False)
        ov.addWidget(self.pause_indicator, 0, Qt.AlignmentFlag.AlignHCenter)
        ov.addStretch(1)
        self.subtitle_label = QLabel("", overlay)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.subtitle_label.setStyleSheet(
            "color: #ffffff; background: rgba(0,0,0,0.72); border-radius: 6px;"
            "padding: 5px 10px; font-size: 15px; font-weight: 600;"
        )
        self.subtitle_label.setVisible(False)
        ov.addWidget(self.subtitle_label)
        surface_lay.addWidget(overlay, 0, 0)
        self._surface_overlay = overlay
        overlay.raise_()
        left_lay.addWidget(self.surface, 1)
        self.video.installEventFilter(self)
        self.video_view.installEventFilter(self)
        self.surface.installEventFilter(self)
        QTimer.singleShot(0, self._fit_video_item)

        timeline = QHBoxLayout()
        timeline.setSpacing(8)
        self.time_current = QLabel("0:00", left)
        self.time_current.setObjectName("MutedSmall")
        self.time_current.setMinimumWidth(46)
        timeline.addWidget(self.time_current)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal, left)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        timeline.addWidget(self.seek_slider, 1)
        self.time_total = QLabel("0:00", left)
        self.time_total.setObjectName("MutedSmall")
        self.time_total.setMinimumWidth(46)
        self.time_total.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        timeline.addWidget(self.time_total)
        left_lay.addLayout(timeline)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.prev_btn = QToolButton(left)
        self.prev_btn.setText("⏮")
        self.prev_btn.setToolTip(tr("player_prev"))
        self.prev_btn.clicked.connect(self._on_prev)
        controls.addWidget(self.prev_btn)
        self.play_btn = QPushButton(tr("player_play"), left)
        self.play_btn.setProperty("accent", "true")
        self.play_btn.setMinimumWidth(94)
        self.play_btn.clicked.connect(self._on_play_pause)
        controls.addWidget(self.play_btn)
        self.stop_btn = QToolButton(left)
        self.stop_btn.setText("■")
        self.stop_btn.setToolTip(tr("player_stop"))
        self.stop_btn.clicked.connect(self._on_stop)
        controls.addWidget(self.stop_btn)
        self.next_btn = QToolButton(left)
        self.next_btn.setText("⏭")
        self.next_btn.setToolTip(tr("player_next"))
        self.next_btn.clicked.connect(self._on_next)
        controls.addWidget(self.next_btn)
        controls.addSpacing(6)
        self.speed_combo = QComboBox(left)
        for sp in SPEEDS:
            self.speed_combo.addItem(f"{sp:g}×", sp)
        self.speed_combo.setFixedWidth(74)
        self.speed_combo.setToolTip(tr("player_speed"))
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)
        controls.addWidget(self.speed_combo)
        self.mute_btn = QToolButton(left)
        self.mute_btn.setText("🔊")
        self.mute_btn.setToolTip(tr("player_mute"))
        self.mute_btn.clicked.connect(self._toggle_mute)
        controls.addWidget(self.mute_btn)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal, left)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(86)
        self.volume_slider.setValue(int(self.audio.volume() * 100))
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        controls.addWidget(self.volume_slider)
        controls.addStretch(1)
        self.subs_btn = QPushButton("CC", left)
        self.subs_btn.setProperty("flat", "true")
        self.subs_btn.setCheckable(True)
        self.subs_btn.setToolTip(tr("player_subtitles"))
        self.subs_btn.clicked.connect(self._on_subtitles_clicked)
        controls.addWidget(self.subs_btn)
        self.subs_menu_btn = QToolButton(left)
        self.subs_menu_btn.setText("▾")
        self.subs_menu_btn.setToolTip(tr("player_subtitles_menu"))
        self.subs_menu_btn.setFixedWidth(24)
        self.subs_menu_btn.clicked.connect(self._show_subtitle_menu)
        controls.addWidget(self.subs_menu_btn)
        self.fullscreen_btn = QToolButton(left)
        self.fullscreen_btn.setText("⛶")
        self.fullscreen_btn.setToolTip(tr("player_fullscreen"))
        self.fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        controls.addWidget(self.fullscreen_btn)
        self.external_btn = QPushButton(" " + tr("btn_open"), left)
        self.external_btn.setToolTip(tr("player_open_external"))
        self.external_btn.setIconSize(QSize(18, 16))
        self.external_btn.clicked.connect(self._open_external)
        controls.addWidget(self.external_btn)
        left_lay.addLayout(controls)
        self._control_widgets = [
            self.time_current, self.seek_slider, self.time_total,
            self.prev_btn, self.play_btn, self.stop_btn, self.next_btn,
            self.speed_combo, self.mute_btn, self.volume_slider,
            self.subs_btn, self.subs_menu_btn, self.fullscreen_btn, self.external_btn,
        ]

        self.tabs = QTabWidget(self.splitter)
        self.tabs.setMinimumWidth(310)
        self.tabs.setMaximumWidth(420)
        self._build_chapters_tab()
        self._build_playlist_tab()
        self._build_comments_tab()
        self._build_related_tab()
        self.splitter.addWidget(left)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([820, 350])

        # shortcuts
        QShortcut(QKeySequence(Qt.Key.Key_F11), self, activated=self._toggle_fullscreen)
        video_fs = QShortcut(QKeySequence(Qt.Key.Key_F), self)
        video_fs.setContext(Qt.ShortcutContext.WindowShortcut)
        video_fs.activated.connect(self._toggle_video_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._on_escape)
        # Window-level shortcuts so arrow keys work even when focus is on the
        # video viewport, tabs, sliders or buttons (which would otherwise eat
        # arrow keys for their own navigation).
        seek_back = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        seek_back.setContext(Qt.ShortcutContext.WindowShortcut)
        seek_back.activated.connect(self._seek_backward)
        seek_fwd = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        seek_fwd.setContext(Qt.ShortcutContext.WindowShortcut)
        seek_fwd.activated.connect(self._seek_forward)

    def _restore_player_window_state(self) -> None:
        try:
            saved = self.db.get_setting("player_size", None)
            if isinstance(saved, (list, tuple)) and len(saved) == 2:
                width = max(self.minimumWidth(), int(saved[0]))
                height = max(self.minimumHeight(), int(saved[1]))
                self.resize(width, height)
                self._last_normal_size = (width, height)
        except (TypeError, ValueError):
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_last_normal_size") and not (
            self.isMaximized() or self.isFullScreen()
            or self._fullscreen or self._video_fullscreen
        ):
            self._last_normal_size = (self.width(), self.height())

    def _save_player_window_state(self) -> None:
        try:
            if (self.isMaximized() or self.isFullScreen()
                    or self._fullscreen or self._video_fullscreen):
                width, height = self._last_normal_size
            else:
                width, height = self.width(), self.height()
                self._last_normal_size = (width, height)
            width = max(self.minimumWidth(), int(width))
            height = max(self.minimumHeight(), int(height))
            if width >= 400 and height >= 300:
                self.db.set_setting("player_size", [int(width), int(height)])
        except Exception:  # noqa: BLE001
            pass

    def _make_scroll_tab(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(4, 4, 4, 8)
        lay.setSpacing(7)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        page._outer = outer  # type: ignore[attr-defined]
        page._lay = lay  # type: ignore[attr-defined]
        page._inner = inner  # type: ignore[attr-defined]
        return page, lay

    def _build_chapters_tab(self) -> None:
        page, lay = self._make_scroll_tab()
        self.ch_outer = page._outer  # type: ignore[attr-defined]
        self.ch_lay = lay
        self.chapters_tab = page
        self.tabs.addTab(page, tr("tab_chapters"))

    def _build_playlist_tab(self) -> None:
        page, lay = self._make_scroll_tab()
        self.pl_lay = lay
        self.playlist_tab = page
        self.tabs.addTab(page, tr("tab_playlist"))

    def _build_comments_tab(self) -> None:
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)
        top = QHBoxLayout()
        self.comments_status = QLabel("", page)
        self.comments_status.setObjectName("MutedSmall")
        self.comments_status.setWordWrap(True)
        top.addWidget(self.comments_status, 1)
        self.comments_load_btn = QPushButton(tr("comments_load"), page)
        self.comments_load_btn.clicked.connect(self._on_load_comments)
        top.addWidget(self.comments_load_btn)
        outer.addLayout(top)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.comments_inner = QWidget(scroll)
        self.comments_lay = QVBoxLayout(self.comments_inner)
        self.comments_lay.setContentsMargins(2, 2, 2, 6)
        self.comments_lay.setSpacing(8)
        scroll.setWidget(self.comments_inner)
        outer.addWidget(scroll, 1)
        self.comments_tab = page
        self.tabs.addTab(page, tr("tab_comments"))

    def _build_related_tab(self) -> None:
        page, lay = self._make_scroll_tab()
        self.rel_lay = lay
        self.related_tab = page
        self.tabs.addTab(page, tr("tab_related"))

    # ---------------- player signals ----------------
    def _connect_player(self) -> None:
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.playbackStateChanged.connect(self._on_playback_state)
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.errorOccurred.connect(self._on_player_error)
        self.audio_player.mediaStatusChanged.connect(self._on_audio_media_status)
        self.audio_player.errorOccurred.connect(self._on_audio_error)

    def _apply_saved_speed(self) -> None:
        try:
            speed = float(self.db.get_setting("speed", 1.0) or 1.0)
        except (TypeError, ValueError):
            speed = 1.0
        idx = -1
        for i in range(self.speed_combo.count()):
            if abs(float(self.speed_combo.itemData(i)) - speed) < 0.01:
                idx = i
                break
        if idx < 0:
            idx = SPEEDS.index(1.0)
        self.speed_combo.blockSignals(True)
        self.speed_combo.setCurrentIndex(idx)
        self.speed_combo.blockSignals(False)
        self.player.setPlaybackRate(float(self.speed_combo.currentData() or 1.0))

    # ---------------- open / play ----------------
    def open_bookmark(self, bookmark_id: int, start_seconds: float | None = None) -> None:
        bookmark = self.db.get_bookmark(bookmark_id)
        if not bookmark:
            return
        if self.current is not None:
            self.save_progress()
        self._stop_and_clear()
        self._generation += 1
        self._media_ready = False
        self._started = False
        self._playable = False
        self._seek_applied = False
        self._autoplay_done = False
        self._first_frame_seen = False
        self._expect_video = True
        self._expanded_comments = set()
        self._comments_next = ""
        self._playlist_loaded = None
        self._playlist_loading = False
        self._playlist_load_btn = None
        self._subs = []
        self._subs_starts = []
        self._subs_enabled = False
        self._subs_loading = False
        self._subs_key = ""
        self._subs_language = ""
        self._subs_source_lang = ""
        self._subs_translate_to = ""
        self._translated_cues = {}
        self._translation_busy = False
        self._translation_retry_after = 0.0
        self._subs_version += 1
        self._caption_catalog = None
        self._caption_catalog_key = ""
        self._catalog_loading = False
        self._selected_track_key = None
        self._selected_translate_to = ""
        self.subs_btn.setChecked(False)
        self.subs_btn.setEnabled(True)
        self.subs_btn.setText("CC")
        self.subs_btn.setToolTip(tr("player_subtitles"))
        self.subs_menu_btn.setEnabled(True)
        self.subs_menu_btn.setVisible(
            bool(bookmark.get("video_id"))
            and not is_rumble_video_id(str(bookmark.get("video_id") or ""))
        )
        self.subtitle_label.setVisible(False)
        self.current = bookmark
        bid = int(bookmark["id"])
        self.header_label.setText(str(bookmark.get("title") or bookmark.get("url") or ""))
        self.setWindowTitle(tr("player_title", title=str(bookmark.get("title") or tr("app_title"))))
        # resume logic: start_seconds < 0 / None means resume from local progress
        if start_seconds is None or float(start_seconds) < 0:
            resume = float(bookmark.get("start_at") or 0)
            dur = float(bookmark.get("duration") or 0)
            if bookmark.get("watched") or resume < 3 or (dur > 0 and resume >= max(dur - 10, dur * 0.95)):
                resume = 0.0
            self._pending_start = resume
        else:
            self._pending_start = float(start_seconds)
        self._seek_target_ms = int((self._pending_start or 0) * 1000)
        self._update_header_meta()
        self._render_chapters_tab()
        self._render_playlist_tab()
        self._render_comments_tab()
        self._render_related_tab()
        if not self.mpris.is_running():
            try:
                self.mpris.start()
            except Exception:  # noqa: BLE001
                pass
        self._mpris_sync_metadata()
        self._mpris_sync_nav()
        self.mpris.update_state(status="Stopped")

        kind = bookmark.get("kind")
        video_id = str(bookmark.get("video_id") or "")
        url = str(bookmark.get("url") or "")
        if kind == "video" and is_rumble_video_id(video_id):
            self._loading = True
            self._set_loading(tr("player_resolving"))
            gen = self._generation
            run_async(
                metadata.resolve_rumble_stream_result,
                url,
                on_result=lambda res, g=gen: self._on_stream_resolved(g, res),
                on_error=lambda err, g=gen: self._on_stream_failed(g, err),
            )
        elif kind == "video" and video_id:
            self._loading = True
            self._set_loading(tr("player_resolving"))
            gen = self._generation
            run_async(
                metadata.resolve_stream_result,
                video_id,
                on_result=lambda res, g=gen, vid=video_id: self._on_stream_resolved(g, res),
                on_error=lambda err, g=gen: self._on_stream_failed(g, err),
            )
        elif kind == "media" or self._looks_like_media(url):
            self._loading = True
            self._set_loading(tr("player_loading"))
            self._start_source(url)
        else:
            self._playable = False
            self._set_loading("", visible=False)
            if kind == "playlist":
                self.tabs.setCurrentWidget(self.playlist_tab)
                self._render_playlist_tab()
            else:
                self.loading_label.setText(tr("player_resolve_failed_hint"))
                self.loading_label.setVisible(True)
            self._update_controls()
        self._update_controls()
        self.show()
        self.raise_()
        self.activateWindow()

    def _looks_like_media(self, url: str) -> bool:
        return bool(re.search(r"\.(mp4|webm|ogv|ogg|mp3|m4a|flac|wav|mkv)(\?|$)", url.lower()))

    def _on_stream_resolved(self, generation: int, res: dict[str, Any] | None) -> None:
        if generation != self._generation:
            return
        if isinstance(res, dict) and res.get("ok") is None and res.get("url"):
            # Legacy stream dict shape.
            self._clear_current_unavailable()
            self._start_source(res)
            return
        if isinstance(res, dict) and res.get("ok"):
            stream = res.get("stream")
            if isinstance(stream, dict) and stream.get("url"):
                self._clear_current_unavailable()
                self._start_source(stream)
                return
        error = res.get("error") if isinstance(res, dict) else None
        error_text = ""
        if isinstance(error, dict):
            status = str(error.get("status") or "").lower()
            if status not in ("offline", "network"):
                error_text = str(error.get("text") or "").strip()
        if error_text:
            self._mark_current_unavailable(error_text)
            self._show_stream_error(
                tr("player_unavailable_title") + "\n\n" + error_text
            )
            return
        self._on_stream_failed(generation, tr("player_resolve_failed_hint"))

    def _mark_current_unavailable(self, message: str) -> None:
        b = self.current
        if not b or not b.get("id"):
            return
        bid = int(b["id"])
        updated = self.db.update_bookmark(
            bid, unavailable_reason=message, availability_checked_at=now_iso()
        )
        if updated:
            self.current = updated
            self.bookmark_updated.emit(bid)

    def _clear_current_unavailable(self) -> None:
        b = self.current
        if not b or not b.get("id") or not b.get("unavailable_reason"):
            return
        bid = int(b["id"])
        updated = self.db.update_bookmark(
            bid, unavailable_reason="", availability_checked_at=now_iso()
        )
        if updated:
            self.current = updated
            self.bookmark_updated.emit(bid)

    def _show_stream_error(self, text: str) -> None:
        self._loading = False
        self._playable = False
        self._media_ready = False
        self.pause_indicator.setVisible(False)
        self._stop_audio_source()
        self._release_proxy_streams()
        self.loading_label.setText(text)
        self.loading_label.setVisible(True)
        if hasattr(self, "_surface_overlay"):
            self._surface_overlay.raise_()
        self._update_controls()

    def _on_stream_failed(self, generation: int, _err: str) -> None:
        if generation != self._generation:
            return
        self._show_stream_error(
            tr("player_resolve_failed") + "\n" + tr("player_resolve_failed_hint")
        )

    def _stop_audio_source(self) -> None:
        self.audio_sync_timer.stop()
        try:
            self.audio_player.stop()
            self.audio_player.setSource(QUrl())
        except Exception:  # noqa: BLE001
            pass

    def _release_proxy_streams(self) -> None:
        proxy = self._proxy
        urls = self._proxy_urls
        self._proxy_urls = []
        if proxy is None:
            return
        for local_url in urls:
            try:
                proxy.release_stream(local_url)
            except Exception:  # noqa: BLE001
                pass

    def _proxyize(self, url: str, content_length: int = 0, content_type: str = "") -> str:
        """Route a remote stream through the chunked range-caching proxy.

        googlevideo throttles open-ended sequential reads to ~16 KB/s, which
        makes QtMultimedia starve and stutter; bounded Range requests are fast.
        """
        if not url or not url.startswith(("http://", "https://")):
            return url
        try:
            if self._proxy is None:
                self._proxy = StreamProxyServer()
            local = self._proxy.add_stream(
                url,
                content_length=content_length,
                content_type=content_type or "application/octet-stream",
            )
            self._proxy_urls.append(local)
            return local
        except Exception:  # noqa: BLE001
            return url

    def _proxyize_hls(self, url: str) -> str:
        if not url or not url.startswith(("http://", "https://")):
            return url
        try:
            if self._proxy is None:
                self._proxy = StreamProxyServer()
            local = self._proxy.add_hls(url)
            self._proxy_urls.append(local)
            return local
        except Exception:  # noqa: BLE001
            return url

    def _start_source(self, source: str | dict[str, Any]) -> None:
        if isinstance(source, dict):
            video_url = str(source.get("url") or "")
            audio_url = str(source.get("audio_url") or "")
        else:
            video_url = str(source or "")
            audio_url = ""
        self._release_proxy_streams()
        if isinstance(source, dict):
            try:
                vlen = int(source.get("content_length") or 0)
            except (TypeError, ValueError):
                vlen = 0
            mime = str(source.get("mime") or "video/mp4")
            is_hls = bool(source.get("hls")) or "mpegurl" in mime.lower() or (
                video_url.split("?", 1)[0].lower().endswith(".m3u8")
            )
            if is_hls:
                video_url = self._proxyize_hls(video_url)
            else:
                video_url = self._proxyize(video_url, vlen, mime)
            if audio_url:
                try:
                    alen = int(source.get("audio_content_length") or 0)
                except (TypeError, ValueError):
                    alen = 0
                audio_url = self._proxyize(
                    audio_url, alen, str(source.get("audio_mime") or "audio/mp4")
                )
        elif metadata._googlevideo_host(video_url):
            video_url = self._proxyize(video_url)
        self._seek_applied = False
        self._autoplay_done = False
        self._started = False
        self._media_ready = False
        self._playable = False
        self._video_ready = False
        self._first_frame_seen = False
        self._split_audio = bool(audio_url)
        self._audio_ready = not self._split_audio
        self._audio_failed = False
        if isinstance(source, dict):
            self._expect_video = True
        else:
            self._expect_video = not bool(
                re.search(r"\.(mp3|m4a|flac|wav|ogg|oga)(\?|$)", video_url.lower())
            )
        self._set_loading(tr("player_loading"), visible=True)
        self.player.stop()
        self._stop_audio_source()
        self._audio_drift_ticks = 0
        self._last_audio_correction = 0.0
        self._audio_held = False
        self._awaiting_seek_frame = False
        self._seek_hold_started = 0.0
        self._last_sync_vpos = -1
        rate = float(self.speed_combo.currentData() or 1.0)
        self.player.setPlaybackRate(rate)
        self.audio_player.setPlaybackRate(rate)
        if self._split_audio:
            self.audio_player.setSource(QUrl(audio_url))
        self.player.setSource(QUrl(video_url))
        self._update_controls()

    def _set_loading(self, text: str, visible: bool = True) -> None:
        self.loading_label_text = text
        self.loading_label.setText(text)
        self.loading_label.setVisible(visible and bool(text))
        if visible and text and hasattr(self, "_surface_overlay"):
            self._surface_overlay.raise_()

    def _update_controls(self) -> None:
        enabled = self._playable or self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setEnabled(enabled)
        self.stop_btn.setEnabled(enabled)
        self.seek_slider.setEnabled(enabled)
        has_nav = len(self._nav_items) > 1
        self.prev_btn.setEnabled(has_nav)
        self.next_btn.setEnabled(has_nav)

    def _update_header_meta(self) -> None:
        if not self.current:
            return
        b = self.current
        self.header_label.setText(str(b.get("title") or b.get("url") or ""))
        self.header_label.setToolTip(str(b.get("title") or ""))
        self.setWindowTitle(tr("player_title", title=str(b.get("title") or tr("app_title"))))
        service = external_service(str(b.get("url") or ""), str(b.get("video_id") or ""))
        self.external_btn.setText(" " + tr("btn_open"))
        self.external_btn.setIcon(theme.service_icon(service))

    def _stop_and_clear(self) -> None:
        self.progress_timer.stop()
        self.audio_sync_timer.stop()
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:  # noqa: BLE001
            pass
        self._stop_audio_source()
        self._release_proxy_streams()
        self._split_audio = False
        self._video_ready = False
        self._audio_ready = True
        self._audio_failed = False
        self._loading = False
        self._playable = False
        self._media_ready = False
        self._started = False
        self._autoplay_done = True
        self.pause_indicator.setVisible(False)
        self._set_loading("", visible=False)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setValue(0)
        self.time_current.setText("0:00")
        self.time_total.setText("0:00")

    # ---------------- player callbacks ----------------
    def _on_video_frame(self, frame) -> None:
        try:
            valid = bool(frame is not None and frame.isValid())
        except Exception:  # noqa: BLE001
            valid = False
        if not valid:
            return
        if not self._first_frame_seen:
            self._first_frame_seen = True
            if self._media_ready:
                self._set_loading("", visible=False)
        if (
            self._awaiting_seek_frame
            and self._audio_held
            and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        ):
            pos = self.player.position()
            # Wait until the video really moves past the seek point instead of
            # releasing on a frame decoded while the image is still frozen.
            if self._seek_target_ms - 150 <= pos and pos > self._seek_target_ms + 80:
                self._awaiting_seek_frame = False
                self._release_audio_hold()

    def _on_media_status(self, status) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._video_ready = True
            self._maybe_media_ready()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._audio_held = False
            self._awaiting_seek_frame = False
            if self._split_audio:
                self.audio_sync_timer.stop()
                try:
                    self.audio_player.stop()
                except Exception:  # noqa: BLE001
                    pass
            self._mark_watched()
            self._update_play_button()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._on_stream_failed(self._generation, "invalid media")
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._release_audio_hold()

    def _on_audio_media_status(self, status) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._audio_ready = True
            if self._split_audio and self._media_ready and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                if not self._audio_held and self.audio_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                    self.audio_player.setPosition(self.player.position())
                    self.audio_player.play()
            self._maybe_media_ready()

    def _on_audio_error(self, *_args) -> None:
        if not self._split_audio:
            return
        # Video can still play silently if the separate audio stream fails.
        self._audio_failed = True
        self._audio_ready = True
        self._audio_held = False
        self._awaiting_seek_frame = False
        self.audio_sync_timer.stop()
        try:
            self.audio_player.stop()
        except Exception:  # noqa: BLE001
            pass
        self._maybe_media_ready()

    def _maybe_media_ready(self) -> None:
        if self._media_ready or not self._video_ready:
            return
        if self._split_audio and not (self._audio_ready or self._audio_failed):
            return
        self._media_ready = True
        self._playable = True
        self._loading = False
        if self._expect_video and not self._first_frame_seen:
            # Keep the overlay up until the first decoded frame is on screen,
            # so seeking in a long video never shows a silent black rectangle.
            self._set_loading(tr("player_loading"), visible=True)
        else:
            self._set_loading("", visible=False)
        if self._seek_target_ms > 0 and not self._seek_applied:
            self._seek_applied = True
            QTimer.singleShot(120, self._apply_seek)
        else:
            self._seek_applied = True
        if not self._autoplay_done:
            self._autoplay_done = True
            if self.db.get_setting("autoplay_on_open", True):
                if self._seek_target_ms > 0:
                    QTimer.singleShot(180, self._start_playing)
                else:
                    self._start_playing()
        self._update_controls()

    def _apply_seek(self) -> None:
        if self._seek_target_ms > 0 and (self.player.isSeekable() or self._media_ready):
            self.player.setPosition(self._seek_target_ms)
            if self._split_audio and not self._audio_failed:
                self.audio_player.setPosition(self._seek_target_ms)

    def _hold_audio_for_video(self) -> None:
        """Pause split audio while the video seeks/buffers so it cannot run ahead."""
        if not self._split_audio or self._audio_failed:
            return
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        if not self._audio_held:
            self._audio_held = True
            if self.audio_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.audio_player.pause()

    def _begin_seek_hold(self) -> None:
        if not self._split_audio or self._audio_failed:
            return
        self._hold_audio_for_video()
        if self._audio_held:
            self._awaiting_seek_frame = True
            self._seek_hold_started = time.monotonic()

    def _release_audio_hold(self) -> None:
        if not self._audio_held or not self._split_audio or self._audio_failed:
            self._audio_held = False
            self._awaiting_seek_frame = False
            return
        if self._awaiting_seek_frame:
            return
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        self._audio_held = False
        vpos = self.player.position()
        if vpos > 0 and abs(self.audio_player.position() - vpos) > 100:
            self.audio_player.setPosition(vpos)
        if self.audio_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.audio_player.play()
        self._audio_drift_ticks = 0
        self._last_sync_vpos = vpos

    def _start_playing(self) -> None:
        if not self._media_ready:
            return
        self.pause_indicator.setVisible(False)
        rate = float(self.speed_combo.currentData() or 1.0)
        self.player.setPlaybackRate(rate)
        self.player.play()
        if self._split_audio and not self._audio_failed:
            self._audio_held = False
            self._awaiting_seek_frame = False
            self.audio_player.setPlaybackRate(rate)
            if self._seek_target_ms > 0:
                self.audio_player.setPosition(self._seek_target_ms)
            elif abs(self.audio_player.position() - self.player.position()) > 150:
                self.audio_player.setPosition(self.player.position())
            self.audio_player.play()
            self._last_sync_vpos = self.player.position()
            self.audio_sync_timer.start()
        self._started = True

    def _sync_audio(self) -> None:
        if not self._split_audio or self._audio_failed or not self._media_ready:
            return
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._audio_drift_ticks = 0
            self._last_sync_vpos = -1
            return
        vpos = self.player.position()
        vstatus = self.player.mediaStatus()
        if self._audio_held:
            if self._awaiting_seek_frame:
                if time.monotonic() - self._seek_hold_started > 4.0:
                    # Safety net: never leave audio paused forever if no frame
                    # notification arrives after a seek.
                    self._awaiting_seek_frame = False
                    self._release_audio_hold()
                self._last_sync_vpos = vpos
                return
            progressing = self._last_sync_vpos >= 0 and vpos > self._last_sync_vpos + 50
            if progressing or vstatus not in (
                QMediaPlayer.MediaStatus.BufferingMedia,
                QMediaPlayer.MediaStatus.StalledMedia,
                QMediaPlayer.MediaStatus.LoadingMedia,
            ):
                self._release_audio_hold()
            self._last_sync_vpos = vpos
            return
        if vstatus in (
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.StalledMedia,
            QMediaPlayer.MediaStatus.LoadingMedia,
        ):
            # Hold audio only when the video position has actually stopped
            # advancing, so a short startup buffer does not skip audio.
            stalled = self._last_sync_vpos >= 0 and vpos <= self._last_sync_vpos + 20
            if stalled and self.audio_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self._audio_held = True
                self.audio_player.pause()
            self._audio_drift_ticks = 0
            self._last_sync_vpos = vpos
            return
        self._last_sync_vpos = vpos
        if self.audio_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._audio_drift_ticks = 0
            return
        if self.audio_player.mediaStatus() in (
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.StalledMedia,
            QMediaPlayer.MediaStatus.LoadingMedia,
        ):
            self._audio_drift_ticks = 0
            return
        apos = self.audio_player.position()
        if vpos <= 0 or apos <= 0:
            return
        if abs(vpos - apos) <= 600:
            self._audio_drift_ticks = 0
            return
        # Only correct drift that persists for several seconds and at most once
        # every few seconds. Seeking the audio player every tick made it replay
        # the same second over and over when a stream stalled.
        self._audio_drift_ticks += 1
        if self._audio_drift_ticks < 3:
            return
        now = time.monotonic()
        if now - self._last_audio_correction < 5.0:
            return
        self._last_audio_correction = now
        self._audio_drift_ticks = 0
        self.audio_player.setPosition(vpos)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if hasattr(self, "_surface_overlay"):
            self._surface_overlay.raise_()
        QTimer.singleShot(0, self._fit_video_item)

    def _fit_video_item(self) -> None:
        if not hasattr(self, "video_view") or not hasattr(self, "video_item"):
            return
        vr = self.video_view.viewport().rect()
        if vr.width() <= 0 or vr.height() <= 0:
            return
        self.video_scene.setSceneRect(QRectF(0, 0, vr.width(), vr.height()))
        self.video_item.setSize(QSizeF(vr.width(), vr.height()))
        self.video_item.setPos(0, 0)
        if hasattr(self, "subtitle_label") and self.subtitle_label.isVisible():
            self._adjust_subtitle_layout()

    def _adjust_subtitle_layout(self) -> None:
        if not hasattr(self, "subtitle_label"):
            return
        text = self.subtitle_label.text()
        if not text:
            return
        overlay_w = self._surface_overlay.width() if hasattr(self, "_surface_overlay") else 0
        overlay_h = self._surface_overlay.height() if hasattr(self, "_surface_overlay") else 0
        if overlay_w <= 0:
            overlay_w = self.surface.width() or 800
        if overlay_h <= 0:
            overlay_h = self.surface.height() or 600
        # Scale subtitle typography with the video surface so it stays readable
        # in windowed mode and grows proportionally in fullscreen.
        px = max(17, min(44, int(round(overlay_h * 0.034))))
        pad_v = max(5, int(round(px * 0.35)))
        pad_h = max(10, int(round(px * 0.65)))
        radius = max(6, int(round(px * 0.4)))
        if (px != self._subtitle_font_px or pad_v != self._subtitle_pad_v
                or pad_h != self._subtitle_pad_h):
            self._subtitle_font_px = px
            self._subtitle_pad_v = pad_v
            self._subtitle_pad_h = pad_h
            self.subtitle_label.setStyleSheet(
                "color: #ffffff; background: rgba(0,0,0,0.72);"
                f"border-radius: {radius}px; padding: {pad_v}px {pad_h}px;"
                f"font-size: {px}px; font-weight: 600;"
            )
        font = QFont(self.subtitle_label.font())
        font.setPixelSize(px)
        font.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        text_w = max(120, overlay_w - 36 - 2 * pad_h)
        rect = fm.boundingRect(
            QRect(0, 0, text_w, 100000), Qt.TextFlag.TextWordWrap, text
        )
        height = rect.height() + 2 * pad_v + 4
        max_height = max(80, int(overlay_h * 0.6))
        self.subtitle_label.setFixedHeight(min(height, max_height))

    def _on_playback_state(self, state) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._started = True
            self.progress_timer.start()
            if self._split_audio and not self._audio_failed:
                self.audio_sync_timer.start()
            if not self._expect_video or self._first_frame_seen:
                self._set_loading("", visible=False)
            self._release_audio_hold()
            self.pause_indicator.setVisible(False)
        else:
            self.progress_timer.stop()
            self.audio_sync_timer.stop()
            if self._started and state == QMediaPlayer.PlaybackState.PausedState:
                self.save_progress()
            self.pause_indicator.setVisible(
                state == QMediaPlayer.PlaybackState.PausedState and self._media_ready
            )
            if self.pause_indicator.isVisible():
                self._surface_overlay.raise_()
        self._update_play_button()
        self._mpris_sync_status()

    def _update_play_button(self) -> None:
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText(tr("player_pause") if playing else tr("player_play"))

    def _on_position(self, pos_ms: int) -> None:
        if not self._dragging:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int(pos_ms))
            self.seek_slider.blockSignals(False)
            self.time_current.setText(format_duration(pos_ms / 1000))
        if pos_ms > 1500:
            self._started = True
        self._update_subtitle(pos_ms)

    def _on_duration(self, dur_ms: int) -> None:
        self.seek_slider.blockSignals(True)
        self.seek_slider.setRange(0, max(0, int(dur_ms)))
        self.seek_slider.blockSignals(False)
        self.time_total.setText(format_duration(dur_ms / 1000))
        if self.current and dur_ms > 0 and not self.current.get("duration"):
            self.current["duration"] = int(dur_ms / 1000)
        if dur_ms > 0:
            self.mpris.update_state(length_us=int(dur_ms * 1000))

    def _on_player_error(self, *_args) -> None:
        if not self.current:
            return
        err = self.player.errorString() if hasattr(self.player, "errorString") else ""
        self._on_stream_failed(self._generation, err or "player error")

    def _on_seek_pressed(self) -> None:
        self._dragging = True

    def _on_seek_moved(self, value: int) -> None:
        self.time_current.setText(format_duration(value / 1000))

    def _on_seek_released(self) -> None:
        self._dragging = False
        value = int(self.seek_slider.value())
        if self.player.isSeekable() or self._media_ready:
            self._seek_target_ms = value
            if self._split_audio and not self._audio_failed:
                self._begin_seek_hold()
            self.player.setPosition(value)
            if self._split_audio and not self._audio_failed:
                self.audio_player.setPosition(value)
            if value <= 2000:
                self._clear_saved_resume()

    def _on_play_pause(self) -> None:
        state = self.player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._audio_held = False
            self._awaiting_seek_frame = False
            self.player.pause()
            if self._split_audio:
                self.audio_player.pause()
        else:
            if self._media_ready:
                if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                    self.player.setPosition(0)
                    if self._split_audio:
                        self.audio_player.setPosition(0)
                self._start_playing()
            elif self._loading:
                pass

    def _on_stop(self) -> None:
        self._clear_saved_resume()
        self._autoplay_done = True
        self._audio_held = False
        self._awaiting_seek_frame = False
        self.pause_indicator.setVisible(False)
        self.audio_sync_timer.stop()
        self.player.stop()
        if self._split_audio:
            self.audio_player.stop()
        # Start from the beginning next time instead of reusing the old seek target.
        self._seek_target_ms = 0
        self._started = False
        if self._media_ready:
            self.player.setPosition(0)
            if self._split_audio:
                self.audio_player.setPosition(0)
        self._update_play_button()
        self._mpris_sync_status()

    def _playback_pos_seconds(self) -> float:
        try:
            return max(0.0, self.player.position() / 1000.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def _playback_dur_seconds(self) -> float:
        try:
            d = self.player.duration() / 1000.0
            if d > 0:
                return d
        except Exception:  # noqa: BLE001
            pass
        if self.current:
            return float(self.current.get("duration") or 0)
        return 0.0

    def _clear_saved_resume(self) -> None:
        b = self.current
        if not b or not b.get("id"):
            return
        try:
            old_start = float(b.get("start_at") or 0)
        except (TypeError, ValueError):
            old_start = 0.0
        if old_start <= 0 and not b.get("watched"):
            return
        bid = int(b["id"])
        updated = self.db.update_bookmark(
            bid, start_at=0.0, watched=0, last_viewed_at=now_iso()
        )
        if updated:
            self.current = updated
        self.bookmark_updated.emit(bid)

    def save_progress(self) -> None:
        """Persist local watch progress. Never makes a network request."""
        b = self.current
        if not b or not b.get("id"):
            return
        if not (self._started or self._media_ready):
            return
        pos = self._playback_pos_seconds()
        dur = self._playback_dur_seconds()
        if pos <= 1.0 and not self._started:
            return
        bid = int(b["id"])
        fields: dict[str, Any] = {}
        if dur > 0 and not b.get("duration"):
            fields["duration"] = int(dur)
        watched = False
        if dur > 0 and pos >= max(dur - 15.0, dur * 0.95):
            watched = True
            fields["watched"] = 1
            fields["start_at"] = 0.0
        elif pos > 2.0:
            fields["start_at"] = round(pos, 2)
            if b.get("watched"):
                fields["watched"] = 0
        elif self._started:
            # Rewound to the beginning: clear the old resume point instead of
            # leaving the previous position saved in the database.
            try:
                old_start = float(b.get("start_at") or 0)
            except (TypeError, ValueError):
                old_start = 0.0
            if old_start > 0 or b.get("watched"):
                fields["start_at"] = 0.0
                if b.get("watched"):
                    fields["watched"] = 0
                fields["last_viewed_at"] = now_iso()
        if (pos > 1.0 or watched) and "last_viewed_at" not in fields:
            fields["last_viewed_at"] = now_iso()
        if fields:
            updated = self.db.update_bookmark(bid, **fields)
            if updated:
                self.current = updated
            self.bookmark_updated.emit(bid)

    def _mark_watched(self) -> None:
        b = self.current
        if not b:
            return
        self.db.update_bookmark(
            int(b["id"]), watched=1, start_at=0.0, last_viewed_at=now_iso(),
            duration=int(self._playback_dur_seconds() or b.get("duration") or 0),
        )
        self.current = self.db.get_bookmark(int(b["id"]))
        self.bookmark_updated.emit(int(b["id"]))

    # ---------------- speed / volume ----------------
    def _on_speed_changed(self) -> None:
        sp = float(self.speed_combo.currentData() or 1.0)
        self.player.setPlaybackRate(sp)
        self.audio_player.setPlaybackRate(sp)
        if self.db.get_setting("remember_volume", True):
            self.db.set_setting("speed", sp)

    def _on_volume_changed(self, value: int) -> None:
        vol = max(0.0, min(1.0, value / 100.0))
        self.audio.setVolume(vol)
        self.audio_out.setVolume(vol)
        if vol > 0:
            self._saved_volume = vol
        self._update_volume_icon()
        self.mpris.update_state(volume=vol)
        if self.db.get_setting("remember_volume", True):
            self.db.set_setting("volume", vol)

    def _adjust_volume_by_wheel(self, delta_y: int) -> None:
        if not delta_y:
            return
        change = int(round((delta_y / 120.0) * 5))
        if change == 0:
            change = 5 if delta_y > 0 else -5
        current = int(self.volume_slider.value())
        new_value = max(0, min(100, current + change))
        if new_value != current:
            self.volume_slider.setValue(new_value)
        self.volume_osd.setText(f"{self.mute_btn.text()}  {new_value}%")
        self.volume_osd.setVisible(True)
        self._volume_osd_timer.start()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.video and event.type() == QEvent.Type.Resize:
            self._fit_video_item()
            return False
        if obj in (self.video, self.video_view, self.surface):
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._on_play_pause()
                event.accept()
                return True
            if etype == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                # The first press of a double click already toggled playback.
                event.accept()
                return True
            if etype == QEvent.Type.Wheel:
                dy = event.angleDelta().y()
                if dy == 0:
                    dy = event.pixelDelta().y()
                self._adjust_volume_by_wheel(dy)
                event.accept()
                return True
        return super().eventFilter(obj, event)

    def _toggle_mute(self) -> None:
        muted = not (self.audio.isMuted() or self.audio_out.isMuted())
        self.audio.setMuted(muted)
        self.audio_out.setMuted(muted)
        self._update_volume_icon()

    def _update_volume_icon(self) -> None:
        muted = (
            (self.audio.isMuted() and self.audio_out.isMuted())
            or max(self.audio.volume(), self.audio_out.volume()) <= 0.001
        )
        self.mute_btn.setText("🔇" if muted else "🔊")

    # ---------------- chapters / timestamps tab ----------------
    def _render_chapters_tab(self) -> None:
        clear_layout(self.ch_lay)
        b = self.current
        if not b:
            return
        bid = int(b.get("id") or 0)
        ts_list = self.db.timestamps(bid) if bid else []

        lbl = QLabel(tr("personal_timestamps"), self.chapters_tab)
        lbl.setObjectName("SectionHeader")
        self.ch_lay.addWidget(lbl)
        if ts_list:
            for ts in ts_list:
                row = QHBoxLayout()
                row.setSpacing(2)
                btn = QPushButton(f"▶ {format_duration(ts['seconds'])}  {ts.get('label') or ''}", self.chapters_tab)
                btn.setProperty("flat", "true")
                btn.clicked.connect(lambda _=False, sec=float(ts["seconds"]): self.seek_to(sec))
                row.addWidget(btn, 1)
                del_btn = QToolButton(self.chapters_tab)
                del_btn.setText("✕")
                del_btn.setToolTip(tr("timestamp_delete"))
                del_btn.clicked.connect(lambda _=False, tid=int(ts["id"]): self._delete_timestamp(tid))
                row.addWidget(del_btn)
                self.ch_lay.addLayout(row)
        else:
            none_lbl = QLabel(tr("no_timestamps"), self.chapters_tab)
            none_lbl.setObjectName("MutedSmall")
            none_lbl.setWordWrap(True)
            self.ch_lay.addWidget(none_lbl)
        add_btn = QPushButton(" " + tr("add_current_position"), self.chapters_tab)
        add_btn.setIconSize(QSize(16, 16))
        add_btn.setIcon(theme.plus_icon("text"))
        add_btn.clicked.connect(self._add_current_timestamp)
        self.ch_lay.addWidget(add_btn)

        self.ch_lay.addSpacing(8)
        ch_lbl = QLabel(tr("chapters_from_description"), self.chapters_tab)
        ch_lbl.setObjectName("SectionHeader")
        self.ch_lay.addWidget(ch_lbl)
        chapters = parse_chapters(b.get("description") or "")
        if chapters:
            for ch in chapters[:60]:
                btn = QPushButton(f"▶ {format_duration(ch['seconds'])}  {ch['label']}", self.chapters_tab)
                btn.setProperty("flat", "true")
                btn.setStyleSheet("text-align: left;")
                btn.clicked.connect(lambda _=False, sec=float(ch["seconds"]): self.seek_to(sec))
                self.ch_lay.addWidget(btn)
        else:
            none2 = QLabel(tr("no_chapters"), self.chapters_tab)
            none2.setObjectName("MutedSmall")
            none2.setWordWrap(True)
            self.ch_lay.addWidget(none2)
        self.ch_lay.addStretch(1)

    def _add_current_timestamp(self) -> None:
        if not self.current or not self.current.get("id"):
            return
        pos = self._playback_pos_seconds()
        label, ok = QInputDialog.getText(
            self, tr("detail_add_timestamp"),
            tr("timestamp_prompt_label") + f" ({format_duration(pos)})",
        )
        if not ok:
            return
        label = (label or "").strip() or format_duration(pos)
        self.db.add_timestamp(int(self.current["id"]), pos, label)
        self._render_chapters_tab()
        self.bookmark_updated.emit(int(self.current["id"]))

    def _delete_timestamp(self, ts_id: int) -> None:
        self.db.delete_timestamp(int(ts_id))
        self._render_chapters_tab()
        if self.current:
            self.bookmark_updated.emit(int(self.current["id"]))

    def seek_to(self, seconds: float) -> None:
        if not self.current:
            return
        if seconds <= 2.0:
            self._clear_saved_resume()
        if not self._playable and not self._media_ready:
            # remember position; will apply once media loads
            self._seek_target_ms = int(max(0.0, seconds) * 1000)
            return
        ms = int(max(0.0, seconds) * 1000)
        if self._media_ready:
            self._seek_target_ms = ms
            if self._split_audio and not self._audio_failed:
                self._begin_seek_hold()
            self.player.setPosition(ms)
            if self._split_audio and not self._audio_failed:
                self.audio_player.setPosition(ms)
            if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self._start_playing()

    # ---------------- playlist tab / nav ----------------
    def _collect_nav_items(self) -> None:
        b = self.current
        self._nav_items = []
        if not b:
            return
        list_id = str(b.get("list_id") or "")
        if not list_id:
            return
        all_b = [
            x for x in self.db.list_bookmarks()
            if x.get("list_id") == list_id and x.get("video_id")
        ]
        all_b.sort(key=lambda x: (int(x.get("list_index") or 0), int(x.get("id") or 0)))
        by_video = {str(x.get("video_id") or ""): x for x in all_b}
        playlist_items: list[dict[str, Any]] = []
        if self._playlist_loaded and self._playlist_loaded.get("items"):
            playlist_items = list(self._playlist_loaded["items"])
        elif b.get("id"):
            playlist_items = self.db.playlist_items(int(b["id"]))
        seen_videos: set[str] = set()
        for i, it in enumerate(playlist_items):
            vid = str(it.get("video_id") or "")
            if not vid or vid in seen_videos:
                continue
            seen_videos.add(vid)
            existing = by_video.get(vid)
            if existing is not None:
                self._nav_items.append({
                    "type": "bookmark",
                    "bookmark_id": int(existing["id"]),
                    "video_id": vid,
                    "title": str(existing.get("title") or it.get("title") or ""),
                    "list_id": list_id,
                    "list_index": int(it.get("position", i) or i),
                })
            else:
                self._nav_items.append({
                    "type": "item",
                    "video_id": vid,
                    "title": str(it.get("title") or vid),
                    "thumb_url": str(it.get("thumb_url") or ""),
                    "channel_title": str(it.get("channel_title") or ""),
                    "list_id": list_id,
                    "position": int(it.get("position", i) or i),
                    "total": len(playlist_items),
                })
        for x in all_b:
            vid = str(x.get("video_id") or "")
            if vid and vid in seen_videos:
                continue
            self._nav_items.append({
                "type": "bookmark",
                "bookmark_id": int(x["id"]),
                "video_id": vid,
                "title": str(x.get("title") or ""),
                "list_id": list_id,
            })

    def _current_nav_index(self) -> int:
        if not self.current:
            return -1
        cur_vid = str(self.current.get("video_id") or "")
        cur_id = int(self.current.get("id") or 0)
        for i, it in enumerate(self._nav_items):
            if it.get("type") == "bookmark" and int(it.get("bookmark_id") or 0) == cur_id:
                return i
            if it.get("type") == "item" and cur_vid and it.get("video_id") == cur_vid:
                return i
        return -1

    def _render_playlist_tab(self) -> None:
        clear_layout(self.pl_lay)
        b = self.current
        if not b:
            return
        self._collect_nav_items()
        lbl = QLabel(tr("playlist_siblings"), self.playlist_tab)
        lbl.setObjectName("SectionHeader")
        self.pl_lay.addWidget(lbl)
        siblings_rows = [it for it in self._nav_items if it.get("type") == "bookmark"]
        if siblings_rows:
            cur_id = int(b.get("id") or 0)
            for i, it in enumerate(siblings_rows):
                prefix = "▶ " if it.get("bookmark_id") == cur_id else ""
                title = it.get("title") or it.get("video_id") or ""
                if len(title) > 46:
                    title = title[:45].rstrip() + "…"
                btn = QPushButton(f"{prefix}{i + 1}. {title}", self.playlist_tab)
                btn.setProperty("flat", "true")
                btn.setStyleSheet("text-align: left;")
                btn.setEnabled(it.get("bookmark_id") != cur_id)
                btn.clicked.connect(lambda _=False, bid=int(it["bookmark_id"]): self.open_bookmark(bid, None))
                self.pl_lay.addWidget(btn)
        else:
            none = QLabel(tr("playlist_tab_empty"), self.playlist_tab)
            none.setObjectName("MutedSmall")
            none.setWordWrap(True)
            self.pl_lay.addWidget(none)

        list_id = str(b.get("list_id") or "")
        if list_id:
            self.pl_lay.addSpacing(8)
            loaded = self.db.playlist_items(int(b.get("id") or 0))
            if loaded:
                self._render_loaded_playlist_items(loaded)
            load_btn = QPushButton(tr("playlist_load"), self.playlist_tab)
            load_btn.clicked.connect(self._on_load_playlist)
            if self._playlist_loading:
                load_btn.setEnabled(False)
                load_btn.setText(tr("playlist_loading"))
            load_btn.setVisible(not bool(loaded) or self._playlist_loading)
            self._playlist_load_btn = load_btn
            self.pl_lay.addWidget(load_btn)
        else:
            self._playlist_load_btn = None
        self.pl_lay.addStretch(1)
        self._update_controls()
        self._mpris_sync_nav()

    def _render_loaded_playlist_items(self, items: list[dict[str, Any]]) -> None:
        title_lbl = QLabel(tr("playlist_loaded", n=len(items)), self.playlist_tab)
        title_lbl.setObjectName("MutedSmall")
        title_lbl.setWordWrap(True)
        self.pl_lay.addWidget(title_lbl)
        cur_vid = str((self.current or {}).get("video_id") or "")
        for i, it in enumerate(items):
            prefix = "▶ " if it.get("video_id") == cur_vid else ""
            title = it.get("title") or it.get("video_id") or ""
            if len(title) > 46:
                title = title[:45].rstrip() + "…"
            btn = QPushButton(f"{prefix}{i + 1}. {title}", self.playlist_tab)
            btn.setProperty("flat", "true")
            btn.setStyleSheet("text-align: left;")
            btn.clicked.connect(lambda _=False, item=it, idx=i: self._open_playlist_item(item, idx))
            self.pl_lay.addWidget(btn)

    def _set_playlist_loading(self, loading: bool) -> None:
        self._playlist_loading = loading
        btn = self._playlist_load_btn
        if btn is None:
            return
        try:
            btn.setEnabled(not loading)
            btn.setText(tr("playlist_loading") if loading else tr("playlist_load"))
        except RuntimeError:
            self._playlist_load_btn = None

    def _on_load_playlist(self) -> None:
        if self._playlist_loading:
            return
        b = self.current
        if not b:
            return
        if not bool(self.db.get_setting("playlist_load", True)):
            QMessageBox.information(self, tr("info_title"), tr("playlist_load_disabled"))
            return
        list_id = str(b.get("list_id") or "")
        if not list_id:
            return
        max_pages = int(self.db.get_setting("playlist_max_pages", 1) or 1)
        bid = int(b["id"])
        gen = self._generation
        self._set_playlist_loading(True)

        def work(buf):
            try:
                return {"ok": True, "data": metadata.load_playlist_items(list_id, buf, max_pages)}
            except quota.ApiDisabledError as exc:
                return {"ok": False, "kind": "disabled", "message": str(exc)}
            except quota.QuotaError as exc:
                return {"ok": False, "kind": "quota", "code": exc.code, "message": exc.message, "data": exc.data}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "kind": "error", "message": str(exc)}

        def done(res: dict[str, Any]) -> None:
            self.quota_changed.emit()
            if gen != self._generation:
                return
            if not res.get("ok"):
                self._set_playlist_loading(False)
                if res.get("kind") == "disabled":
                    QMessageBox.information(self, tr("info_title"), tr("playlist_load_disabled"))
                else:
                    QMessageBox.warning(self, tr("error_title"), tr("playlist_load_failed", err=res.get("message", "")))
                return
            data = res["data"]
            self._playlist_loaded = data
            items = data.get("items") or []
            self.db.replace_playlist_items(bid, items, list_id)
            self.current = self.db.get_bookmark(bid)
            self._set_playlist_loading(False)
            self._render_playlist_tab()
            if data.get("source") == "keyless" and data.get("total") and len(items) < int(data["total"]):
                QMessageBox.information(
                    self, tr("info_title"),
                    tr("playlist_page_limit", shown=len(items), total=int(data["total"])),
                )

        def failed(err: str) -> None:
            if gen != self._generation:
                return
            self._set_playlist_loading(False)
            QMessageBox.warning(self, tr("error_title"), tr("playlist_load_failed", err=err))

        run_async_buffered(self.db, work, on_result=done, on_error=failed)

    def _open_playlist_item(self, item: dict[str, Any], idx: int) -> None:
        b = self.current
        if not b:
            return
        vid = str(item.get("video_id") or "")
        if not vid:
            return
        list_id = str(b.get("list_id") or "")
        existing = self.db.find_by_video_id(vid)
        if existing:
            self.open_bookmark(int(existing["id"]), None)
            return
        url = f"https://www.youtube.com/watch?v={vid}" + (f"&list={list_id}&index={idx + 1}" if list_id else "")
        data = {
            "kind": "video",
            "url": url,
            "title": str(item.get("title") or f"YouTube video {vid}"),
            "category": str(b.get("category") or ""),
            "video_id": vid,
            "list_id": list_id,
            "list_index": idx + 1,
            "list_items_count": int(b.get("list_items_count") or 0),
            "duration": int(item.get("duration") or 0),
            "thumb_url": str(item.get("thumb_url") or ""),
            "channel_title": str(item.get("channel_title") or ""),
            "description": "",
            "keywords": [],
            "source": "playlist",
        }
        bid, created = self.db.add_bookmark(data)
        if created:
            self.library_changed.emit()
        self.open_bookmark(bid, None)

    def _on_prev(self) -> None:
        self._nav_step(-1)

    def _on_next(self) -> None:
        self._nav_step(1)

    def _nav_step(self, delta: int) -> None:
        if not self.current:
            return
        if not self._nav_items:
            self._collect_nav_items()
        idx = self._current_nav_index()
        if idx < 0:
            return
        nidx = idx + delta
        if nidx < 0 or nidx >= len(self._nav_items):
            return
        it = self._nav_items[nidx]
        if it.get("type") == "bookmark":
            self.open_bookmark(int(it["bookmark_id"]), None)
        else:
            self._open_playlist_item(it, int(it.get("position") or nidx))

    def _youtube_video_id(self, bookmark: dict[str, Any] | None = None) -> str:
        b = bookmark if bookmark is not None else self.current
        if not b:
            return ""
        vid = str(b.get("video_id") or "")
        if not vid or is_rumble_video_id(vid):
            return ""
        return vid

    # ---------------- comments tab ----------------
    def _render_comments_tab(self) -> None:
        b = self.current
        if not b:
            return
        video_id = self._youtube_video_id(b)
        mode = str(self.db.get_setting("comments_mode", "off") or "off")
        allowed, reason = quota.comments_allowed(self.db)
        cached = self.db.get_comments(video_id) if video_id else []
        if mode == "off":
            self.comments_load_btn.setVisible(False)
            self.comments_status.setText(tr("comments_cached_only") if cached else tr("comments_off_hint"))
        elif not allowed:
            self.comments_load_btn.setVisible(False)
            self.comments_status.setText(tr(reason) if reason else tr("comments_off_hint"))
        else:
            self.comments_load_btn.setVisible(True)
            self.comments_status.setText(tr("comments_quota_units"))
        self._comments_next = ""
        if video_id:
            tok = self.db.cache_get(f"comments_next:{video_id}")
            if isinstance(tok, str):
                self._comments_next = tok
        self._rebuild_comments_list(cached)
        if mode == "auto" and allowed and video_id and not cached:
            gen = self._generation

            def auto_load() -> None:
                if gen == self._generation:
                    self._on_load_comments()

            QTimer.singleShot(250, auto_load)

    def _rebuild_comments_list(self, comments: list[dict[str, Any]] | None = None) -> None:
        clear_layout(self.comments_lay)
        b = self.current
        video_id = self._youtube_video_id(b)
        if comments is None:
            comments = self.db.get_comments(video_id) if video_id else []
        if not comments:
            if self.comments_status.text() == tr("comments_loading"):
                pass
            else:
                empty = QLabel(tr("comments_empty"), self.comments_inner)
                empty.setObjectName("MutedSmall")
                self.comments_lay.addWidget(empty)
                self.comments_lay.addStretch(1)
            return
        for c in comments[::]:
            card = QFrame(self.comments_inner)
            card.setObjectName("PanelCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(4)
            head = QLabel(f"{c.get('author') or '—'}  ·  ♥ {int(c.get('like_count') or 0)}", card)
            head.setObjectName("MutedSmall")
            cl.addWidget(head)
            body = QLabel(str(c.get("text") or ""), card)
            body.setWordWrap(True)
            body.setTextFormat(Qt.TextFormat.PlainText)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(body)
            cid = str(c.get("comment_id") or "")
            replies = self.db.get_comments(video_id, parent_id=cid, replies=True) if video_id else []
            reply_count = int(c.get("reply_count") or len(replies))
            if reply_count > 0 or replies:
                expanded = cid in self._expanded_comments
                rbtn = QPushButton(
                    tr("comments_hide_replies") if expanded else tr("comments_show_replies", n=reply_count),
                    card,
                )
                rbtn.setProperty("flat", "true")
                rbtn.clicked.connect(lambda _=False, ident=cid: self._toggle_replies(ident))
                cl.addWidget(rbtn)
                if expanded and replies:
                    for r in replies:
                        rh = QLabel(f"{r.get('author') or '—'}  ·  ♥ {int(r.get('like_count') or 0)}", card)
                        rh.setObjectName("MutedSmall")
                        cl.addWidget(rh)
                        rt = QLabel(str(r.get("text") or ""), card)
                        rt.setWordWrap(True)
                        rt.setTextFormat(Qt.TextFormat.PlainText)
                        cl.addWidget(rt)
            self.comments_lay.addWidget(card)
        allowed, _reason = quota.comments_allowed(self.db)
        if self._comments_next and allowed and str(self.db.get_setting("comments_mode", "off")) != "off":
            more = QPushButton(tr("comments_load_more"), self.comments_inner)
            more.clicked.connect(lambda _=False, tok=self._comments_next: self._load_comments_page(tok))
            self.comments_lay.addWidget(more)
        self.comments_lay.addStretch(1)

    def _toggle_replies(self, comment_id: str) -> None:
        if comment_id in self._expanded_comments:
            self._expanded_comments.discard(comment_id)
            self._rebuild_comments_list()
            return
        self._expanded_comments.add(comment_id)
        b = self.current
        video_id = self._youtube_video_id(b)
        cached = self.db.get_comments(video_id, parent_id=comment_id, replies=True)
        allowed, reason = quota.comments_allowed(self.db)
        pages_on_demand = bool(self.db.get_setting("comments_pages_on_demand", True))
        if not cached and allowed and pages_on_demand and video_id:
            self._load_replies_page(video_id, comment_id)
        else:
            if not cached and not allowed:
                self.comments_status.setText(tr(reason) if reason else tr("comments_cached_only"))
            self._rebuild_comments_list()

    def _on_load_comments(self) -> None:
        if not self._load_comments_page(""):
            return

    def _load_comments_page(self, page_token: str) -> bool:
        b = self.current
        if not b:
            return False
        video_id = self._youtube_video_id(b)
        if not video_id:
            return False
        allowed, reason = quota.comments_allowed(self.db)
        if not allowed:
            self.comments_status.setText(tr(reason))
            return False
        mode = str(self.db.get_setting("comments_mode", "off") or "off")
        if mode == "off":
            self.comments_status.setText(tr("comments_off_hint"))
            return False
        if self._comments_loading:
            return False
        self._comments_loading = True
        self.comments_load_btn.setEnabled(False)
        self.comments_status.setText(tr("comments_loading"))
        gen = self._generation

        def work(buf):
            return _api_wrap(metadata.fetch_comments_api, video_id, buf, page_token)

        def done(res: dict[str, Any]) -> None:
            self._comments_loading = False
            self.comments_load_btn.setEnabled(True)
            self.quota_changed.emit()
            if gen != self._generation:
                return
            if not res.get("ok"):
                self._handle_api_result_error(res)
                self.comments_status.setText("")
                return
            data = res.get("data") or {}
            self._comments_next = str(data.get("next_page_token") or "")
            self.comments_status.setText(tr("comments_quota_units"))
            self._rebuild_comments_list()

        def failed(err: str) -> None:
            self._comments_loading = False
            self.comments_load_btn.setEnabled(True)
            self.comments_status.setText("")
            QMessageBox.warning(self, tr("error_title"), tr("api_error", err=err))

        run_async_buffered(self.db, work, on_result=done, on_error=failed)
        return True

    def _load_replies_page(self, video_id: str, parent_id: str) -> None:
        gen = self._generation
        self.comments_status.setText(tr("comments_loading"))

        def work(buf):
            return _api_wrap(metadata.fetch_replies_api, video_id, parent_id, buf, "")

        def done(res: dict[str, Any]) -> None:
            self.quota_changed.emit()
            if gen != self._generation:
                return
            self.comments_status.setText(tr("comments_quota_units"))
            if not res.get("ok"):
                self._handle_api_result_error(res)
            self._rebuild_comments_list()

        run_async_buffered(
            self.db, work, on_result=done,
            on_error=lambda err: QMessageBox.warning(self, tr("error_title"), tr("api_error", err=err)),
        )

    # ---------------- related / channel / stats tab ----------------
    def _render_related_tab(self) -> None:
        clear_layout(self.rel_lay)
        b = self.current
        if not b:
            return
        video_id = self._youtube_video_id(b)
        channel_id = str(b.get("channel_id") or "")

        lbl = QLabel(tr("related_videos"), self.related_tab)
        lbl.setObjectName("SectionHeader")
        self.rel_lay.addWidget(lbl)
        warn = QLabel(tr("related_warning"), self.related_tab)
        pal = theme.current_palette()
        warn.setStyleSheet(f"color: {pal['text_muted']};")
        warn.setWordWrap(True)
        self.rel_lay.addWidget(warn)
        cached = self.db.cache_get(f"related:{video_id}") if video_id else None
        if isinstance(cached, dict) and cached.get("items"):
            for it in cached["items"]:
                btn = QPushButton(f"▶ {it.get('title', '')}", self.related_tab)
                btn.setProperty("flat", "true")
                btn.setStyleSheet("text-align: left;")
                btn.clicked.connect(lambda _=False, item=it: self._open_related_video(item))
                self.rel_lay.addWidget(btn)
        allowed, reason = quota.related_allowed(self.db)
        if allowed:
            btn = QPushButton(tr("related_load"), self.related_tab)
            btn.clicked.connect(self._on_load_related)
            self.rel_lay.addWidget(btn)
            note = QLabel(tr("related_quota_units"), self.related_tab)
            note.setObjectName("MutedSmall")
            self.rel_lay.addWidget(note)
        else:
            info = QLabel(tr(reason) if reason else tr("related_off_hint"), self.related_tab)
            info.setObjectName("MutedSmall")
            info.setWordWrap(True)
            self.rel_lay.addWidget(info)

        if channel_id:
            self.rel_lay.addSpacing(10)
            clbl = QLabel(tr("channel_playlists"), self.related_tab)
            clbl.setObjectName("SectionHeader")
            self.rel_lay.addWidget(clbl)
            cached_ch = self.db.cache_get(f"channel_playlists:{channel_id}")
            if isinstance(cached_ch, dict) and cached_ch.get("items"):
                for pl in cached_ch["items"]:
                    btn = QPushButton(f"▤ {pl.get('title', '')}  ({pl.get('item_count', 0)})", self.related_tab)
                    btn.setProperty("flat", "true")
                    btn.setStyleSheet("text-align: left;")
                    btn.clicked.connect(lambda _=False, item=pl: self._save_channel_playlist(item))
                    self.rel_lay.addWidget(btn)
            ch_allowed, ch_reason = quota.channel_playlists_allowed(self.db)
            if ch_allowed:
                btn = QPushButton(tr("channel_playlists_load"), self.related_tab)
                btn.clicked.connect(self._on_load_channel_playlists)
                self.rel_lay.addWidget(btn)
            else:
                info = QLabel(tr(ch_reason) if ch_reason else tr("channel_playlists_disabled"), self.related_tab)
                info.setObjectName("MutedSmall")
                info.setWordWrap(True)
                self.rel_lay.addWidget(info)

        # Manual stats refresh (never automatic)
        self.rel_lay.addSpacing(10)
        sh = QLabel(tr("refresh_stats"), self.related_tab)
        sh.setObjectName("SectionHeader")
        self.rel_lay.addWidget(sh)
        hint = QLabel(tr("stats_refresh_hint"), self.related_tab)
        hint.setObjectName("MutedSmall")
        hint.setWordWrap(True)
        self.rel_lay.addWidget(hint)
        refresh_btn = QPushButton(tr("refresh_stats"), self.related_tab)
        refresh_btn.clicked.connect(self._on_refresh_stats)
        self.rel_lay.addWidget(refresh_btn)
        self.rel_lay.addStretch(1)

    def _handle_api_result_error(self, res: dict[str, Any]) -> None:
        kind = res.get("kind")
        if kind == "quota":
            code = res.get("code")
            if code == "limit":
                data = res.get("data") or {}
                QMessageBox.warning(
                    self, tr("quota_blocked_title"),
                    tr("quota_blocked_text", cost=data.get("cost", 0), limit=data.get("limit", 0), used=data.get("used", 0)),
                )
            elif code == "exhausted":
                QMessageBox.warning(self, tr("quota_exceeded_title"), tr("quota_exceeded_text"))
            elif code == "key":
                QMessageBox.information(self, tr("info_title"), tr("missing_api_key"))
            elif code == "mode":
                QMessageBox.information(self, tr("info_title"), tr("api_disabled_mode"))
            else:
                QMessageBox.warning(self, tr("error_title"), tr("api_error", err=res.get("message", "")))
        elif kind == "disabled":
            QMessageBox.information(self, tr("info_title"), tr("api_disabled_mode"))
        else:
            QMessageBox.warning(self, tr("error_title"), tr("api_error", err=res.get("message", "")))

    def _on_load_related(self) -> None:
        b = self.current
        if not b:
            return
        video_id = self._youtube_video_id(b)
        if not video_id:
            return
        answer = QMessageBox.question(
            self, tr("related_videos"), tr("related_warning_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        gen = self._generation

        def work(buf):
            return _api_wrap(metadata.search_related_api, video_id, buf, str(b.get("title") or ""))

        def done(res: dict[str, Any]) -> None:
            self.quota_changed.emit()
            if gen != self._generation:
                return
            if not res.get("ok"):
                self._handle_api_result_error(res)
                return
            data = res.get("data") or {}
            if not data.get("items"):
                QMessageBox.information(self, tr("info_title"), tr("related_empty"))
            self._render_related_tab()

        run_async_buffered(
            self.db, work, on_result=done,
            on_error=lambda err: QMessageBox.warning(self, tr("error_title"), tr("api_error", err=err)),
        )

    def _open_related_video(self, item: dict[str, Any]) -> None:
        vid = str(item.get("video_id") or "")
        if not vid:
            return
        existing = self.db.find_by_video_id(vid)
        if existing:
            self.open_bookmark(int(existing["id"]), None)
            return
        b = self.current or {}
        data = {
            "kind": "video",
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": str(item.get("title") or vid),
            "category": str(b.get("category") or ""),
            "video_id": vid,
            "channel_title": str(item.get("channel_title") or ""),
            "description": str(item.get("description") or ""),
            "thumb_url": str(item.get("thumb_url") or ""),
            "publish_date": str(item.get("publish_date") or ""),
            "keywords": [],
            "source": "related",
        }
        bid, created = self.db.add_bookmark(data)
        if created:
            self.library_changed.emit()
        self.open_bookmark(bid, None)

    def _on_load_channel_playlists(self) -> None:
        b = self.current
        if not b:
            return
        channel_id = str(b.get("channel_id") or "")
        if not channel_id:
            return
        gen = self._generation

        def work(buf):
            return _api_wrap(metadata.fetch_channel_playlists_api, channel_id, buf)

        def done(res: dict[str, Any]) -> None:
            self.quota_changed.emit()
            if gen != self._generation:
                return
            if not res.get("ok"):
                self._handle_api_result_error(res)
                return
            data = res.get("data") or {}
            if not data.get("items"):
                QMessageBox.information(self, tr("info_title"), tr("channel_playlists_empty"))
            self._render_related_tab()

        run_async_buffered(
            self.db, work, on_result=done,
            on_error=lambda err: QMessageBox.warning(self, tr("error_title"), tr("api_error", err=err)),
        )

    def _save_channel_playlist(self, item: dict[str, Any]) -> None:
        pl_id = str(item.get("list_id") or "")
        if not pl_id:
            return
        url = f"https://www.youtube.com/playlist?list={pl_id}"
        existing = self.db.get_bookmark_by_url(url)
        if existing:
            self.library_changed.emit()
            return
        b = self.current or {}
        self.db.add_bookmark({
            "kind": "playlist",
            "url": url,
            "title": str(item.get("title") or pl_id),
            "category": str(b.get("category") or ""),
            "list_id": pl_id,
            "description": str(item.get("description") or ""),
            "thumb_url": str(item.get("thumb_url") or ""),
            "list_items_count": int(item.get("item_count") or 0),
            "keywords": [],
            "source": "channel_playlist",
        })
        self.library_changed.emit()
        QMessageBox.information(self, tr("info_title"), tr("status_added", n=1))

    def _on_refresh_stats(self) -> None:
        b = self.current
        if not b:
            return
        video_id = self._youtube_video_id(b)
        if not video_id:
            return
        try:
            quota.ensure_allowed(self.db, quota.COST_VIDEOS_LIST, "videos.list")
        except quota.QuotaError as exc:
            self._handle_api_result_error({"kind": "quota", "code": exc.code, "message": exc.message, "data": exc.data})
            return
        gen = self._generation

        def work(buf):
            return _api_wrap(metadata.refresh_video_stats_api, video_id, buf)

        def done(res: dict[str, Any]) -> None:
            self.quota_changed.emit()
            if gen != self._generation:
                return
            if not res.get("ok"):
                self._handle_api_result_error(res)
                return
            updates = res.get("data") or {}
            if updates and b.get("id"):
                self.db.update_bookmark(int(b["id"]), **updates)
                self.current = self.db.get_bookmark(int(b["id"]))
                self._update_header_meta()
                self.bookmark_updated.emit(int(b["id"]))
            QMessageBox.information(self, tr("info_title"), tr("stats_refreshed"))

        run_async_buffered(
            self.db, work, on_result=done,
            on_error=lambda err: QMessageBox.warning(self, tr("error_title"), tr("api_error", err=err)),
        )

    # ---------------- external / subtitles / fullscreen ----------------
    def _open_external(self) -> None:
        if self.current and self.current.get("url"):
            QDesktopServices.openUrl(QUrl(str(self.current["url"])))

    def _on_subtitles_clicked(self, checked: bool) -> None:
        if not checked:
            self._subs_enabled = False
            self._subs_loading = False
            self.subtitle_label.setVisible(False)
            self._update_subtitle_tooltip()
            return
        b = self.current
        if not b:
            self.subs_btn.setChecked(False)
            return
        video_id = self._youtube_video_id(b)
        key = video_id or f"bookmark:{b.get('id')}"
        if self._subs and self._subs_key == key:
            self._subs_enabled = True
            self._update_subtitle_tooltip()
            self._update_subtitle(self.player.position())
            return
        if not video_id:
            # Non-YouTube/local media still supports a local .srt/.vtt file.
            path, _ = QFileDialog.getOpenFileName(
                self, tr("player_subtitles"), str(Path.home()),
                tr("file_filter_srt") + ";;" + tr("file_filter_all"),
            )
            if not path:
                self.subs_btn.setChecked(False)
                return
            try:
                cues = parse_subtitles(path)
            except Exception:  # noqa: BLE001
                cues = []
            if not cues:
                self.subs_btn.setChecked(False)
                QMessageBox.warning(self, tr("error_title"), tr("player_subtitles_failed"))
                return
            self._subs_version += 1
            self._subs = cues
            self._subs_starts = [int(c[0]) for c in cues]
            self._subs_key = key
            self._subs_language = ""
            self._subs_source_lang = ""
            self._subs_translate_to = ""
            self._translated_cues = {}
            self._selected_track_key = None
            self._selected_translate_to = ""
            self._subs_enabled = True
            self._update_subtitle_tooltip()
            self._update_subtitle(self.player.position())
            return
        if paths.offline_mode():
            self.subs_btn.setChecked(False)
            QMessageBox.information(self, tr("info_title"), tr("player_subtitles_unavailable"))
            return
        self._subs_version += 1
        version = self._subs_version
        self.subs_btn.setEnabled(False)
        self.subs_btn.setText("CC…")
        self.subs_btn.setToolTip(tr("player_subtitles_loading"))
        self._subs_loading = True
        self.subtitle_label.setText(tr("player_subtitles_loading"))
        self.subtitle_label.setVisible(True)
        self._adjust_subtitle_layout()
        self._surface_overlay.raise_()
        gen = self._generation
        lang = get_language()

        def work():
            return metadata.fetch_youtube_captions(video_id, lang)

        def done(res) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._subs_loading = False
            self.subs_btn.setEnabled(True)
            self.subs_btn.setText("CC")
            self._update_subtitle_tooltip()
            cues = list(res.get("cues") or []) if isinstance(res, dict) else []
            if not cues:
                self.subs_btn.setChecked(False)
                self._subs_enabled = False
                self.subtitle_label.setVisible(False)
                QMessageBox.information(
                    self, tr("info_title"), tr("player_subtitles_unavailable")
                )
                return
            tracks = list(res.get("tracks") or [])
            translations = list(res.get("translations") or [])
            if tracks:
                self._caption_catalog = {"tracks": tracks, "translations": translations}
                self._caption_catalog_key = video_id
            track = res.get("track")
            if isinstance(track, dict):
                self._selected_track_key = self._track_key(track)
            else:
                self._selected_track_key = (
                    str(res.get("language") or ""),
                    str(res.get("kind") or ""),
                    str(res.get("label") or ""),
                )
            self._selected_translate_to = ""
            self._subs = cues
            self._subs_starts = [int(c[0]) for c in cues]
            self._subs_key = key
            self._subs_language = str(res.get("label") or res.get("language") or "")
            self._subs_source_lang = str(res.get("language") or "")
            self._subs_translate_to = ""
            self._translated_cues = {}
            self._translation_busy = False
            self._translation_retry_after = 0.0
            self._subs_enabled = True
            self._update_subtitle_tooltip()
            self._update_subtitle(self.player.position())

        def failed(_err: str) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._subs_loading = False
            self.subs_btn.setEnabled(True)
            self.subs_btn.setText("CC")
            self._update_subtitle_tooltip()
            self.subs_btn.setChecked(False)
            self._subs_enabled = False
            self.subtitle_label.setVisible(False)
            QMessageBox.warning(self, tr("error_title"), tr("player_subtitles_load_failed"))

        run_async(work, on_result=done, on_error=failed)

    # ---------------- subtitle track menu / auto-translate ----------------
    @staticmethod
    def _track_key(track: dict[str, Any]) -> tuple[str, str, str]:
        return (
            str(track.get("language") or ""),
            str(track.get("kind") or ""),
            str(track.get("name") or ""),
        )

    def _lang_display_name(self, code: str, fallback: str) -> str:
        if get_language() == "et":
            mapped = _SUBTITLE_LANG_ET.get(code)
            if mapped:
                return f"{mapped} [{code}]"
        return f"{fallback} [{code}]" if code not in fallback else fallback

    def _update_subtitle_tooltip(self) -> None:
        if self._subs_language:
            self.subs_btn.setToolTip(
                tr("player_subtitles_language", lang=self._subs_language)
            )
        else:
            self.subs_btn.setToolTip(tr("player_subtitles"))

    def _show_subtitle_menu(self) -> None:
        b = self.current
        video_id = self._youtube_video_id(b)
        if not video_id:
            return
        if self._caption_catalog is not None and self._caption_catalog_key == video_id:
            self._open_subtitle_menu()
            return
        if self._catalog_loading:
            return
        self._catalog_loading = True
        self.subs_menu_btn.setEnabled(False)
        gen = self._generation

        def done(cat) -> None:
            if gen != self._generation:
                return
            self._catalog_loading = False
            self.subs_menu_btn.setEnabled(True)
            if not isinstance(cat, dict) or not cat.get("tracks"):
                QMessageBox.information(
                    self, tr("info_title"), tr("player_subtitles_unavailable")
                )
                return
            self._caption_catalog = cat
            self._caption_catalog_key = video_id
            self._open_subtitle_menu()

        def failed(_err: str) -> None:
            if gen != self._generation:
                return
            self._catalog_loading = False
            self.subs_menu_btn.setEnabled(True)
            QMessageBox.warning(self, tr("error_title"), tr("player_subtitles_load_failed"))

        run_async(metadata.fetch_youtube_caption_catalog, video_id, on_result=done, on_error=failed)

    def _open_subtitle_menu(self) -> None:
        cat = self._caption_catalog or {}
        tracks = list(cat.get("tracks") or [])
        menu = QMenu(self)
        act_off = menu.addAction(tr("player_subtitles_off"))
        act_off.setCheckable(True)
        act_off.setChecked(not (self._subs_enabled and self.subs_btn.isChecked()))
        act_off.triggered.connect(lambda _=False: self._turn_subtitles_off_from_menu())
        if tracks:
            menu.addSeparator()
            header = menu.addAction(tr("player_subtitles_original"))
            header.setEnabled(False)
            for track in tracks:
                tk = self._track_key(track)
                lang = str(track.get("language") or "")
                label = str(track.get("name") or lang)
                if lang and lang not in label:
                    label = f"{label} [{lang}]"
                act = menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(bool(
                    self._subs_enabled and not self._selected_translate_to
                    and self._selected_track_key == tk
                ))
                act.triggered.connect(
                    lambda _=False, t=track: self._apply_subtitle_track(t)
                )
        translations = list(cat.get("translations") or [])
        if not translations:
            translations = [{"language": c, "name": c} for c in ("et", "en", "ru", "fi")]
        trans_menu = menu.addMenu(tr("player_autotranslate"))
        pref_order = [
            get_language(), "en", "ru", "fi", "sv", "de", "fr", "es", "it", "pt",
            "nl", "pl", "uk", "lv", "lt", "no", "da", "cs",
        ]

        def sort_key(item: dict[str, Any]) -> tuple[int, str]:
            code = str(item.get("language") or "")
            try:
                idx = pref_order.index(code)
            except ValueError:
                idx = len(pref_order)
            return (idx, self._lang_display_name(code, str(item.get("name") or code)).lower())

        for item in sorted(translations, key=sort_key):
            code = str(item.get("language") or "")
            if not code:
                continue
            display = self._lang_display_name(code, str(item.get("name") or code))
            act = trans_menu.addAction(display)
            act.setCheckable(True)
            act.setChecked(bool(
                self._subs_enabled and self._selected_translate_to == code
            ))
            act.triggered.connect(
                lambda _=False, c=code, d=display: self._select_autotranslate(c, d)
            )
        pos = self.subs_menu_btn.mapToGlobal(self.subs_menu_btn.rect().bottomLeft())
        menu.exec(pos)

    def _turn_subtitles_off_from_menu(self) -> None:
        self.subs_btn.setChecked(False)
        self._subs_enabled = False
        self._subs_loading = False
        self.subtitle_label.setVisible(False)
        self._update_subtitle_tooltip()

    def _select_autotranslate(self, code: str, label: str) -> None:
        cat = self._caption_catalog or {}
        source = metadata.pick_caption_source_track(list(cat.get("tracks") or []), get_language())
        if source is None:
            return
        self._apply_subtitle_track(source, translate_to=code, translation_label=label)

    def _apply_subtitle_track(self, track: dict[str, Any], translate_to: str = "",
                              translation_label: str = "") -> None:
        b = self.current
        if not b:
            return
        video_id = self._youtube_video_id(b)
        key = video_id or f"bookmark:{b.get('id')}"
        translate_to = str(translate_to or "")
        src_lang = str(track.get("language") or "")
        if translate_to and src_lang and (
            src_lang.split("-")[0].lower() == translate_to.split("-")[0].lower()
        ):
            translate_to = ""
        tk = self._track_key(track)
        if (self._subs and self._subs_key == key and self._selected_track_key == tk
                and self._selected_translate_to == translate_to):
            self._subs_enabled = True
            self._subs_loading = False
            self.subs_btn.setChecked(True)
            self._update_subtitle_tooltip()
            self._update_subtitle(self.player.position())
            return
        self._subs_version += 1
        version = self._subs_version
        gen = self._generation
        self._subs_loading = True
        self.subs_btn.setChecked(True)
        self.subs_btn.setEnabled(False)
        self.subs_btn.setText("CC…")
        self.subs_btn.setToolTip(tr("player_subtitles_loading"))
        self.subtitle_label.setText(tr("player_subtitles_loading"))
        self.subtitle_label.setVisible(True)
        self._adjust_subtitle_layout()
        self._surface_overlay.raise_()

        def work():
            return metadata.fetch_caption_track_cues(track)

        def done(cues) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._subs_loading = False
            self.subs_btn.setEnabled(True)
            self.subs_btn.setText("CC")
            if not cues:
                self.subs_btn.setChecked(False)
                self._subs_enabled = False
                self.subtitle_label.setVisible(False)
                self._update_subtitle_tooltip()
                QMessageBox.information(
                    self, tr("info_title"), tr("player_subtitles_unavailable")
                )
                return
            self._subs = list(cues)
            self._subs_starts = [int(c[0]) for c in cues]
            self._subs_key = key
            self._selected_track_key = tk
            self._selected_translate_to = translate_to
            self._subs_source_lang = src_lang
            self._subs_translate_to = translate_to
            self._translated_cues = {}
            self._translation_busy = False
            self._translation_retry_after = 0.0
            base_label = str(track.get("name") or src_lang)
            if translate_to:
                lang_label = translation_label or translate_to
                self._subs_language = f"{base_label} → {lang_label}"
            else:
                self._subs_language = base_label
            self._subs_enabled = True
            self.subs_btn.setChecked(True)
            self._update_subtitle_tooltip()
            self._update_subtitle(self.player.position())

        def failed(_err: str) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._subs_loading = False
            self.subs_btn.setEnabled(True)
            self.subs_btn.setText("CC")
            self.subs_btn.setChecked(False)
            self._subs_enabled = False
            self.subtitle_label.setVisible(False)
            self._update_subtitle_tooltip()
            QMessageBox.warning(self, tr("error_title"), tr("player_subtitles_load_failed"))

        run_async(work, on_result=done, on_error=failed)

    def _current_subtitle_index(self, pos_ms: int) -> int | None:
        if not self._subs:
            return None
        if len(self._subs_starts) != len(self._subs):
            self._subs_starts = [int(c[0]) for c in self._subs]
        idx = bisect.bisect_right(self._subs_starts, int(pos_ms)) - 1
        checked = 0
        while idx >= 0 and checked < 4:
            start, end, _body = self._subs[idx]
            if start <= pos_ms <= end:
                return idx
            idx -= 1
            checked += 1
        return None

    def _prefetch_translations(self, current_idx: int) -> None:
        if not self._subs_translate_to or self._translation_busy:
            return
        if time.monotonic() < self._translation_retry_after:
            return
        if current_idx < 0 or current_idx >= len(self._subs):
            return
        start_idx: int | None = None
        if current_idx not in self._translated_cues:
            start_idx = current_idx
        else:
            for j in range(current_idx + 1, min(len(self._subs), current_idx + 5)):
                if j not in self._translated_cues:
                    start_idx = j
                    break
        if start_idx is None:
            return
        indices: list[int] = []
        texts: list[str] = []
        chars = 0
        j = start_idx
        while j < len(self._subs) and len(indices) < 12:
            if j not in self._translated_cues:
                body = self._subs[j][2]
                if body:
                    if indices and chars + len(body) > 1400:
                        break
                    indices.append(j)
                    texts.append(body)
                    chars += len(body)
            j += 1
        if not texts:
            return
        self._translation_busy = True
        gen = self._generation
        version = self._subs_version
        src = self._subs_source_lang or "en"
        dst = self._subs_translate_to

        def done(result) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._translation_busy = False
            if not isinstance(result, list) or len(result) != len(texts):
                self._translation_retry_after = time.monotonic() + 15.0
                return
            for idx, translated in zip(indices, result):
                if translated:
                    self._translated_cues[idx] = str(translated)
            if self._subs_enabled:
                self._update_subtitle(self.player.position())

        def failed(_err: str) -> None:
            if gen != self._generation or version != self._subs_version:
                return
            self._translation_busy = False
            self._translation_retry_after = time.monotonic() + 15.0

        run_async(metadata.translate_texts, texts, src, dst, on_result=done, on_error=failed)

    def _update_subtitle(self, pos_ms: int) -> None:
        if self._subs_loading:
            return
        if not self._subs or not self._subs_enabled:
            self.subtitle_label.setVisible(False)
            return
        idx = self._current_subtitle_index(pos_ms)
        if idx is None:
            self.subtitle_label.setVisible(False)
            return
        text = self._subs[idx][2]
        translate_to = self._subs_translate_to
        if translate_to and (
            translate_to.split("-")[0].lower()
            != (self._subs_source_lang or "").split("-")[0].lower()
        ):
            translated = self._translated_cues.get(idx)
            if translated:
                text = translated
            self._prefetch_translations(idx)
        self.subtitle_label.setText(text)
        self._adjust_subtitle_layout()
        self.subtitle_label.setVisible(True)
        self._surface_overlay.raise_()

    def _enter_os_fullscreen(self) -> None:
        if not self.isFullScreen():
            # Remember whether the window was maximized via the window manager
            # so exiting fullscreen returns there instead of shrinking.
            self._pre_fullscreen_maximized = bool(self.isMaximized())
            self.showFullScreen()

    def _leave_os_fullscreen(self) -> None:
        if getattr(self, "_pre_fullscreen_maximized", False):
            # On Wayland a direct FullScreen -> Maximized transition is ignored;
            # normalise the window state first, then maximize.
            self.showNormal()
            self.showMaximized()
        else:
            self.showNormal()

    def _toggle_fullscreen(self) -> None:
        if self._video_fullscreen:
            self._toggle_video_fullscreen()
            return
        self._fullscreen = not self._fullscreen
        if self._fullscreen:
            self._saved_right_visible = self.tabs.isVisible()
            self.tabs.setVisible(False)
            self.header_label.setVisible(False)
            self.fullscreen_btn.setToolTip(tr("player_exit_fullscreen"))
            self._enter_os_fullscreen()
        else:
            self.tabs.setVisible(self._saved_right_visible)
            self.header_label.setVisible(True)
            self.fullscreen_btn.setToolTip(tr("player_fullscreen"))
            self._leave_os_fullscreen()
        QTimer.singleShot(0, self._fit_video_item)

    def _toggle_video_fullscreen(self) -> None:
        """F shortcut: true fullscreen with only the video image visible."""
        self._video_fullscreen = not self._video_fullscreen
        if self._video_fullscreen:
            if self._fullscreen:
                # Switch directly from the controls-fullscreen mode without
                # losing the pre-fullscreen maximized/normal window state.
                self._fullscreen = False
                self.fullscreen_btn.setToolTip(tr("player_fullscreen"))
            else:
                self._saved_right_visible = self.tabs.isVisible()
                self._saved_header_visible = self.header_label.isVisible()
            self._saved_controls_visible = {w: w.isVisible() for w in self._control_widgets}
            self.tabs.setVisible(False)
            self.header_label.setVisible(False)
            for widget in self._control_widgets:
                widget.setVisible(False)
            self.layout().setContentsMargins(0, 0, 0, 0)
            self._left_layout.setSpacing(0)
            self.surface.setStyleSheet("QFrame#PlayerSurface { background: #000000; border-radius: 0px; }")
            self._enter_os_fullscreen()
        else:
            self.tabs.setVisible(self._saved_right_visible)
            self.header_label.setVisible(self._saved_header_visible)
            for widget, visible in self._saved_controls_visible.items():
                widget.setVisible(visible)
            self.layout().setContentsMargins(12, 10, 12, 12)
            self._left_layout.setSpacing(8)
            self.surface.setStyleSheet("")
            self._leave_os_fullscreen()
        QTimer.singleShot(0, self._fit_video_item)

    def _on_escape(self) -> None:
        if self._video_fullscreen:
            self._toggle_video_fullscreen()
        elif self._fullscreen:
            self._toggle_fullscreen()
        else:
            self.close()

    def _seek_backward(self) -> None:
        self.seek_to(max(0.0, self._playback_pos_seconds() - 5.0))

    def _seek_forward(self) -> None:
        self.seek_to(self._playback_pos_seconds() + 10.0)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Space:
            self._on_play_pause()
            event.accept()
            return
        if key == Qt.Key.Key_Left:
            self._seek_backward()
            event.accept()
            return
        if key == Qt.Key.Key_Right:
            self._seek_forward()
            event.accept()
            return
        if key == Qt.Key.Key_MediaTogglePlayPause:
            self._on_play_pause()
            return
        if key == Qt.Key.Key_MediaNext:
            self._on_next()
            return
        if key == Qt.Key.Key_MediaPrevious:
            self._on_prev()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_player_window_state()
        self.save_progress()
        self.progress_timer.stop()
        self.audio_sync_timer.stop()
        try:
            self.player.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.audio_player.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.player.setSource(QUrl())
        except Exception:  # noqa: BLE001
            pass
        try:
            self.audio_player.setSource(QUrl())
        except Exception:  # noqa: BLE001
            pass
        if self._proxy is not None:
            try:
                self._proxy.shutdown()
            except Exception:  # noqa: BLE001
                pass
            self._proxy = None
            self._proxy_urls = []
        if self._video_fullscreen:
            self._toggle_video_fullscreen()
        elif self._fullscreen:
            self._toggle_fullscreen()
        try:
            self.mpris.update_state(status="Stopped")
            self.mpris.stop()
        except Exception:  # noqa: BLE001
            pass
        self.closed.emit()
        super().closeEvent(event)
