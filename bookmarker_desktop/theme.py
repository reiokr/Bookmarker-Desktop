"""Theme palettes, QSS stylesheet and programmatic app icon."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QRectF, QPointF
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication

PALETTES: dict[str, dict[str, str]] = {
    "nocturne": {
        "deep": "#0b0d12", "bg": "#11141b", "elevated": "#181c25", "surface": "#1e2430",
        "hover": "#262d3c", "active": "#2e3648", "border": "rgba(255,255,255,0.08)",
        "border_strong": "rgba(255,255,255,0.15)", "accent": "#f0a030", "accent_hover": "#ffb84d",
        "accent_dark": "#d4891a", "accent_muted": "rgba(240,160,48,0.16)", "text": "#e8eaef",
        "text_secondary": "#9aa3b5", "text_muted": "#6b7385", "on_accent": "#0b0d12",
        "danger": "#ef4444", "success": "#22c55e", "selection": "#2e3648", "overlay": "rgba(11,13,18,0.82)",
    },
    "ocean": {
        "deep": "#060d14", "bg": "#0a1520", "elevated": "#0f1c2a", "surface": "#152636",
        "hover": "#1c3348", "active": "#24405a", "border": "rgba(125,211,252,0.10)",
        "border_strong": "rgba(125,211,252,0.20)", "accent": "#38bdf8", "accent_hover": "#7dd3fc",
        "accent_dark": "#0ea5e9", "accent_muted": "rgba(56,189,248,0.15)", "text": "#e0f2fe",
        "text_secondary": "#7dd3fc", "text_muted": "#5b8fad", "on_accent": "#062033",
        "danger": "#ef4444", "success": "#22c55e", "selection": "#24405a", "overlay": "rgba(6,13,20,0.82)",
    },
    "violet": {
        "deep": "#0c0a12", "bg": "#12101a", "elevated": "#1a1625", "surface": "#221c30",
        "hover": "#2c2440", "active": "#372c50", "border": "rgba(196,181,253,0.10)",
        "border_strong": "rgba(196,181,253,0.20)", "accent": "#a78bfa", "accent_hover": "#c4b5fd",
        "accent_dark": "#8b5cf6", "accent_muted": "rgba(167,139,250,0.16)", "text": "#f3f0ff",
        "text_secondary": "#b8a9d9", "text_muted": "#7c6fa0", "on_accent": "#120a24",
        "danger": "#f87171", "success": "#34d399", "selection": "#372c50", "overlay": "rgba(12,10,18,0.82)",
    },
    "light": {
        "deep": "#f1f3f7", "bg": "#f7f8fb", "elevated": "#ffffff", "surface": "#eef0f5",
        "hover": "#e4e7ef", "active": "#d8dde8", "border": "rgba(15,23,42,0.10)",
        "border_strong": "rgba(15,23,42,0.20)", "accent": "#d97706", "accent_hover": "#f59e0b",
        "accent_dark": "#b45309", "accent_muted": "rgba(217,119,6,0.12)", "text": "#1e2430",
        "text_secondary": "#5a6478", "text_muted": "#8a93a6", "on_accent": "#ffffff",
        "danger": "#dc2626", "success": "#16a34a", "selection": "#d8dde8", "overlay": "rgba(241,243,247,0.85)",
    },
    "aurora": {
        "deep": "#050810", "bg": "#070b14", "elevated": "#0c1320", "surface": "#111a2b",
        "hover": "#16223a", "active": "#1d2d4a", "border": "rgba(148,220,255,0.10)",
        "border_strong": "rgba(148,220,255,0.20)", "accent": "#22d3ee", "accent_hover": "#67e8f9",
        "accent_dark": "#06b6d4", "accent_muted": "rgba(34,211,238,0.14)", "text": "#e8f4f8",
        "text_secondary": "#8aa8b5", "text_muted": "#5c7b88", "on_accent": "#04141a",
        "danger": "#fb7185", "success": "#2dd4bf", "selection": "#1d2d4a", "overlay": "rgba(5,8,16,0.82)",
    },
}

THEME_KEYS = ["system", "nocturne", "ocean", "violet", "light", "aurora"]

_CURRENT_KEY = "nocturne"


def current_key() -> str:
    return _CURRENT_KEY


def current_palette() -> dict[str, str]:
    return palette_for(_CURRENT_KEY)


def resolve_theme(theme_key: str) -> str:
    key = (theme_key or "system").lower()
    if key in PALETTES:
        return key
    # system theme
    try:
        scheme = QApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Light:
            return "light"
        if scheme == Qt.ColorScheme.Dark:
            return "nocturne"
        pal = QApplication.palette()
        if pal.window().color().lightness() > 150:
            return "light"
    except Exception:  # noqa: BLE001
        pass
    return "nocturne"


def palette_for(theme_key: str) -> dict[str, str]:
    return PALETTES.get(resolve_theme(theme_key), PALETTES["nocturne"])


def build_qss(theme_key: str) -> str:
    p = palette_for(theme_key)
    assets = Path(__file__).resolve().parent / "assets"
    arrow_down = (assets / "chevron-down.svg").as_posix()
    arrow_up = (assets / "chevron-up.svg").as_posix()
    return f"""
* {{
    font-family: "Inter", "Noto Sans", "Cantarell", "DejaVu Sans", sans-serif;
    font-size: 13px;
    color: {p['text']};
    outline: none;
}}
QMainWindow, QDialog, QWidget {{
    background: {p['bg']};
}}
QToolTip {{
    background: {p['elevated']};
    color: {p['text']};
    border: 1px solid {p['border_strong']};
    padding: 5px 8px;
    border-radius: 6px;
}}
QMenuBar {{
    background: {p['deep']};
    border-bottom: 1px solid {p['border']};
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 6px 12px;
    border-radius: 6px;
    background: transparent;
}}
QMenuBar::item:selected, QMenuBar::item:pressed {{
    background: {p['hover']};
}}
QMenu {{
    background: {p['elevated']};
    border: 1px solid {p['border_strong']};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 26px 7px 12px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['border']};
    margin: 5px 8px;
}}
QFrame#TopBar {{
    background: {p['deep']};
    border-bottom: 1px solid {p['border']};
}}
QFrame#Sidebar {{
    background: {p['deep']};
    border-right: 1px solid {p['border']};
}}
QFrame#DetailPanel {{
    background: {p['elevated']};
    border-left: 1px solid {p['border']};
}}
QFrame#Card, QFrame#PanelCard {{
    background: {p['elevated']};
    border: 1px solid {p['border']};
    border-radius: 12px;
}}
QFrame#Card:hover {{
    border: 1px solid {p['border_strong']};
    background: {p['surface']};
}}
QFrame#Card[selected="true"] {{
    border: 1px solid {p['accent']};
    background: {p['surface']};
}}
QFrame#ClipBar {{
    background: {p['accent_muted']};
    border: 1px solid {p['accent']};
    border-radius: 10px;
}}
QLabel {{
    background: transparent;
}}
QLabel#AppTitle {{
    font-size: 17px;
    font-weight: 700;
    color: {p['text']};
}}
QLabel#SectionHeader {{
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.9px;
    color: {p['text_secondary']};
    padding: 4px 2px;
}}
QWidget#DetailContent QLabel#SectionHeader {{
    font-size: 14px;
    letter-spacing: 0.2px;
    color: {p['text']};
    padding: 8px 0 3px;
}}
QLabel#PageTitle {{
    font-size: 18px;
    font-weight: 700;
}}
QLabel#DetailTitle {{
    font-size: 17px;
    font-weight: 700;
}}
QLabel#Muted {{
    color: {p['text_secondary']};
}}
QLabel#MutedSmall {{
    color: {p['text_secondary']};
    font-size: 12px;
}}
QLabel#Badge {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#BadgeMuted {{
    background: {p['surface']};
    color: {p['text_secondary']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#BadgePlaylist {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
    border: 1px solid {p['accent']};
    border-radius: 6px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#BadgeSuccess {{
    background: rgba(34,197,94,0.16);
    color: {p['success']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#BadgeDanger {{
    background: rgba(239,68,68,0.16);
    color: {p['danger']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#EmptyTitle {{
    font-size: 18px;
    font-weight: 700;
    color: {p['text_secondary']};
}}
QLabel#EmptyText {{
    color: {p['text_muted']};
    font-size: 13px;
}}
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QSpinBox, QComboBox {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 7px 10px;
    selection-background-color: {p['accent']};
    selection-color: {p['on_accent']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QTextBrowser:focus, QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {p['accent']};
}}
QLineEdit#SearchInput {{
    padding: 8px 12px;
    border-radius: 10px;
    background: {p['elevated']};
}}
QComboBox {{
    padding-right: 30px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    border: none;
    width: 28px;
}}
QComboBox::down-arrow {{
    image: url("{arrow_down}");
    width: 12px;
    height: 12px;
}}
QComboBox::down-arrow:disabled {{
    image: none;
}}
QSpinBox {{
    padding-right: 26px;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 20px;
    border: none;
    background: transparent;
}}
QSpinBox::up-button {{
    subcontrol-position: top right;
    margin: 3px 4px 0 0;
}}
QSpinBox::down-button {{
    subcontrol-position: bottom right;
    margin: 0 4px 3px 0;
}}
QSpinBox::up-arrow {{
    image: url("{arrow_up}");
    width: 10px;
    height: 10px;
}}
QSpinBox::down-arrow {{
    image: url("{arrow_down}");
    width: 10px;
    height: 10px;
}}
QComboBox QAbstractItemView {{
    background: {p['elevated']};
    border: 1px solid {p['border_strong']};
    selection-background-color: {p['accent_muted']};
    selection-color: {p['accent_hover']};
    padding: 4px;
    border-radius: 8px;
}}
QPushButton {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: {p['hover']};
    border-color: {p['border_strong']};
}}
QPushButton:pressed {{
    background: {p['active']};
}}
QPushButton:disabled {{
    color: {p['text_muted']};
    background: {p['surface']};
    border-color: {p['border']};
}}
QPushButton[accent="true"] {{
    background: {p['accent']};
    color: {p['on_accent']};
    border: 1px solid {p['accent']};
}}
QPushButton[accent="true"]:hover {{
    background: {p['accent_hover']};
    border-color: {p['accent_hover']};
}}
QPushButton[danger="true"] {{
    color: {p['danger']};
    border-color: rgba(239,68,68,0.35);
}}
QPushButton[danger="true"]:hover {{
    background: rgba(239,68,68,0.14);
}}
QPushButton[flat="true"] {{
    background: transparent;
    border: none;
    padding: 5px 8px;
}}
QPushButton[flat="true"]:hover {{
    background: {p['hover']};
}}
QPushButton[flat="true"]:checked {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
}}
QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 10px;
    font-weight: 600;
}}
QToolButton:hover {{
    background: {p['hover']};
}}
QToolButton:checked {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
    border-color: {p['border']};
}}
QToolButton#SidebarAddButton {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
    border: 1px solid {p['accent']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QToolButton#SidebarAddButton:hover {{
    background: {p['accent']};
    color: {p['on_accent']};
    border-color: {p['accent']};
}}
QToolButton#SettingsButton {{
    font-size: 21px;
    padding: 1px;
    border-radius: 18px;
}}
QToolButton#SettingsButton:hover {{
    background: {p['hover']};
}}
QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    border-radius: 8px;
    padding: 7px 9px;
    margin: 1px 4px;
    color: {p['text_secondary']};
}}
QListWidget::item:hover {{
    background: {p['hover']};
    color: {p['text']};
}}
QListWidget::item:selected {{
    background: {p['accent_muted']};
    color: {p['accent_hover']};
}}
QListWidget#PlainList {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 4px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['border_strong']};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p['accent_dark']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {p['border_strong']};
    border-radius: 4px;
    min-width: 30px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QSplitter::handle {{
    background: transparent;
}}
QTabWidget::pane {{
    border: 1px solid {p['border']};
    border-radius: 10px;
    background: {p['surface']};
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {p['text_secondary']};
    padding: 8px 14px;
    margin-right: 2px;
    border-bottom: 2px solid transparent;
    font-weight: 600;
}}
QTabBar::tab:hover {{
    color: {p['text']};
}}
QTabBar::tab:selected {{
    color: {p['accent_hover']};
    border-bottom: 2px solid {p['accent']};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {p['surface']};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {p['accent']};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {p['accent_hover']};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}
QProgressBar {{
    background: {p['surface']};
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {p['accent']};
    border-radius: 4px;
}}
QCheckBox, QRadioButton {{
    spacing: 8px;
    color: {p['text']};
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {p['border_strong']};
    background: {p['surface']};
}}
QCheckBox::indicator {{
    border-radius: 4px;
}}
QRadioButton::indicator {{
    border-radius: 8px;
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background: {p['accent']};
    border: 1px solid {p['accent']};
}}
QStatusBar {{
    background: {p['deep']};
    color: {p['text_secondary']};
    border-top: 1px solid {p['border']};
}}
QGroupBox {{
    border: 1px solid {p['border']};
    border-radius: 10px;
    margin-top: 14px;
    padding: 12px 10px 10px 10px;
    font-weight: 700;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: {p['text_secondary']};
}}
QFrame#Separator {{
    background: {p['border']};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#PlayerSurface {{
    background: #000000;
    border-radius: 10px;
}}
"""


def apply_theme(app: QApplication, theme_key: str) -> str:
    """Apply palette, Fusion style and QSS; returns resolved theme name."""
    resolved = resolve_theme(theme_key)
    p = PALETTES[resolved]
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p["bg"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(p["surface"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p["elevated"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["elevated"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(p["surface"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["accent"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["on_accent"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p["text_muted"]))
    app.setPalette(pal)
    app.setStyleSheet(build_qss(resolved))
    global _CURRENT_KEY
    _CURRENT_KEY = resolved
    return resolved


_SERVICE_ICON_FILES = {
    "youtube": "youtube.svg",
    "rumble": "rumble.svg",
    "external": "external.svg",
}
_SERVICE_ICONS: dict[str, QIcon] = {}


def service_icon(service: str) -> QIcon:
    """Load the bundled logo/icon for an external-open button."""
    key = service if service in _SERVICE_ICON_FILES else "external"
    cached = _SERVICE_ICONS.get(key)
    if cached is not None:
        return cached
    path = Path(__file__).resolve().parent / "assets" / _SERVICE_ICON_FILES[key]
    icon = QIcon(str(path))
    _SERVICE_ICONS[key] = icon
    return icon


_VIEW_ICON_FILES = {
    "cards": "view-cards.svg",
    "list": "view-list.svg",
}
_VIEW_ICONS: dict[tuple[str, str], QIcon] = {}
_TOGGLE_ICON_FILES = {
    ("favorite", False): "heart-outline.svg",
    ("favorite", True): "heart-filled.svg",
    ("watched", False): "watched-off.svg",
    ("watched", True): "watched-on.svg",
}
_TOGGLE_ICONS: dict[tuple[str, bool, str], QIcon] = {}
_PLUS_ICONS: dict[tuple[str, str, str, str], QIcon] = {}


def _render_color_icon(filename: str, color: str, active_color: str = "") -> QIcon:
    svg_path = Path(__file__).resolve().parent / "assets" / filename
    if QApplication.instance() is None:
        return QIcon(str(svg_path))
    try:
        raw_svg = svg_path.read_text(encoding="utf-8")
        from PySide6.QtSvg import QSvgRenderer

        variants: list[tuple[str, QIcon.Mode]] = [(color, QIcon.Mode.Normal)]
        if active_color:
            variants.append((active_color, QIcon.Mode.Active))
        icon = QIcon()
        for variant_color, mode in variants:
            svg = raw_svg.replace("currentColor", variant_color)
            renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            for size in (16, 18, 20, 24, 32, 40, 64):
                pm = QPixmap(size, size)
                pm.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pm)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                renderer.render(painter)
                painter.end()
                icon.addPixmap(pm, mode)
    except Exception:  # noqa: BLE001
        icon = QIcon(str(svg_path))
    return icon


def view_icon(mode: str) -> QIcon:
    """Crisp palette-colored cards/list icon rendered from bundled SVGs."""
    key = mode if mode in _VIEW_ICON_FILES else "cards"
    color = str(current_palette().get("text") or "#e8eaef")
    cache_key = (key, color)
    cached = _VIEW_ICONS.get(cache_key)
    if cached is not None:
        return cached
    icon = _render_color_icon(_VIEW_ICON_FILES[key], color)
    _VIEW_ICONS[cache_key] = icon
    return icon


def toggle_icon(kind: str, active: bool) -> QIcon:
    """Palette-colored heart/watched toggle icon (active uses accent-contrast)."""
    key = kind if kind in ("favorite", "watched") else "favorite"
    state = bool(active)
    palette = current_palette()
    color = str(
        (palette.get("on_accent") if state else palette.get("text"))
        or ("#0b0d12" if state else "#e8eaef")
    )
    cache_key = (key, state, color)
    cached = _TOGGLE_ICONS.get(cache_key)
    if cached is not None:
        return cached
    icon = _render_color_icon(_TOGGLE_ICON_FILES[(key, state)], color)
    _TOGGLE_ICONS[cache_key] = icon
    return icon


def plus_icon(color_key: str = "text", active_key: str = "") -> QIcon:
    """Palette-colored plus icon for add buttons (optional hover color)."""
    palette = current_palette()
    color = str(palette.get(color_key) or palette.get("text") or "#e8eaef")
    active_color = str(palette.get(active_key) or "") if active_key else ""
    cache_key = (color_key, active_key, color, active_color)
    cached = _PLUS_ICONS.get(cache_key)
    if cached is not None:
        return cached
    icon = _render_color_icon("plus.svg", color, active_color)
    _PLUS_ICONS[cache_key] = icon
    return icon


def make_app_icon(size: int = 256) -> QIcon:
    """Draw a simple bookmark-ribbon icon programmatically (no external assets)."""
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1, 1, s - 2, s - 2)
        radius = s * 0.22
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor("#ffb84d"))
        grad.setColorAt(0.55, QColor("#f0a030"))
        grad.setColorAt(1.0, QColor("#d4891a"))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, grad)
        # subtle inner highlight
        pen = QPen(QColor(255, 255, 255, 50))
        pen.setWidthF(max(1.0, s * 0.015))
        painter.setPen(pen)
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
        # bookmark ribbon
        ribbon = QPainterPath()
        w = s * 0.42
        h = s * 0.58
        x = (s - w) / 2
        y = s * 0.20
        notch = s * 0.13
        ribbon.moveTo(x, y)
        ribbon.lineTo(x + w, y)
        ribbon.lineTo(x + w, y + h)
        ribbon.lineTo(x + w / 2, y + h - notch)
        ribbon.lineTo(x, y + h)
        ribbon.closeSubpath()
        painter.fillPath(ribbon, QColor("#0b0d12"))
        # small light notch line
        pen2 = QPen(QColor(255, 255, 255, 190))
        pen2.setWidthF(max(1.0, s * 0.045))
        painter.setPen(pen2)
        painter.drawLine(
            QPointF(x + w * 0.28, y + h * 0.24),
            QPointF(x + w * 0.28, y + h * 0.52),
        )
        painter.end()
        icon.addPixmap(pm)
    return icon


APP_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#ffb84d"/>
      <stop offset="0.55" stop-color="#f0a030"/>
      <stop offset="1" stop-color="#d4891a"/>
    </linearGradient>
  </defs>
  <rect x="4" y="4" width="248" height="248" rx="56" fill="url(#g)"/>
  <path d="M74 52 H182 V200 L128 167 L74 200 Z" fill="#0b0d12"/>
  <line x1="102" y1="86" x2="102" y2="142" stroke="rgba(255,255,255,0.78)" stroke-width="11" stroke-linecap="round"/>
</svg>
"""
