"""Every color, text style and picture of the window, by name. The values come from design/design.md, section 5."""

import os
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from windows import APP_DIR

LIGHT, DARK = "light", "dark"
COLORS = {  # name: (light, dark)
    "bg": ("#FFFFFF", "#12161D"),
    "soft": ("#F2F4F7", "#1C222C"),
    "toast": ("#FFFFFF", "#262E3A"),
    "text": ("#14213D", "#ECF0F6"),
    "sub": ("#4A5568", "#AAB4C3"),
    "line": ("#DDE1E8", "#303947"),
    "edge": ("#7C8798", "#7D8BA1"),
    "field": ("#FFFFFF", "#171C25"),
    "primary": ("#14213D", "#E6ECF5"),
    "primary_hover": ("#24365E", "#FFFFFF"),
    "primary_press": ("#0C1529", "#C6D0DF"),
    "on_primary": ("#FFFFFF", "#12161D"),
    "button": ("#FFFFFF", "#232B37"),
    "button_hover": ("#F2F4F7", "#2E3846"),
    "button_press": ("#E6E9EE", "#3A4656"),
    "disabled": ("#E6E9EE", "#262D38"),
    "on_disabled": ("#6B7686", "#8591A3"),
    "focus": ("#14213D", "#FFFFFF"),
    "selection": ("#14213D", "#E6ECF5"),
    "scroll": ("#7C8798", "#7D8BA1"),
    "band": ("#14213D", "#2B3A57"),
    "band_line": ("#14213D", "#7D8BA1"),
    "on_band": ("#FFFFFF", "#FFFFFF"),
    "on_band_sub": ("#D5DBE6", "#C9D3E3"),
    "band_button": ("#FFFFFF", "#E6ECF5"),
    "on_band_button": ("#14213D", "#12161D"),
    "ok": ("#0B6B3A", "#63CE92"),
    "bad": ("#B42318", "#FF9A8F"),
    "bad_bg": ("#FDEEEC", "#3A1D1D"),
    "unknown": ("#8A4B00", "#F5BE5B"),
    "unknown_bg": ("#FFF3DC", "#35280F"),
    "on_status": ("#FFFFFF", "#12161D"),
}
STYLES = {  # name: (size, line height, weight)
    "hero": (36, 47, 700),
    "title": (30, 39, 700),
    "section": (18, 25, 700),
    "number": (20, 28, 600),
    "lead": (17, 26, 400),
    "big": (17, 26, 600),
    "body": (15, 23, 400),
    "button": (15, 23, 600),
    "strong": (15, 23, 700),
    "state": (14, 21, 700),
    "small_button": (14, 21, 600),
    "small": (13, 20, 400),
    "small_strong": (13, 20, 700),
}
FAMILY = "Pretendard"  # Qt takes missing letters from Windows fonts; naming one here costs half a second at the start
_SVG_COLORS = {"#4A5568": "sub", "#0B6B3A": "ok", "#B42318": "bad", "#8A4B00": "unknown", "#fff": "on_status"}

_now = {"theme": LIGHT}


def current():
    return _now["theme"]


def hex_of(name):
    return COLORS[name][current() == DARK]


def color(name):
    return QColor(hex_of(name))


def _asset(*parts):
    """A picture or font: next to the code in the built program, in design/ when run from source."""
    built = os.path.join(APP_DIR, *parts)
    return built if os.path.exists(built) else os.path.join(APP_DIR, "..", "design", *parts)


def load_fonts():
    for weight in ("Regular", "SemiBold", "Bold"):
        QFontDatabase.addApplicationFont(_asset("fonts", f"Pretendard-{weight}.ttf"))


@lru_cache(None)
def font(style):
    size, _, weight = STYLES[style]
    made = QFont(FAMILY)
    made.setPixelSize(size)
    made.setWeight(QFont.Weight(weight))
    if size >= 30:
        made.setLetterSpacing(QFont.PercentageSpacing, 98)
    return made


@lru_cache(None)
def metrics(style):
    return QFontMetricsF(font(style))


@lru_cache(None)
def _svg(name):
    with open(_asset("icons", name + ".svg"), encoding="utf-8") as f:
        return f.read()


@lru_cache(None)
def _renderer(name, theme, ink):
    text = _svg(name).replace("#14213D", hex_of(ink))
    for old, new in _SVG_COLORS.items():
        text = text.replace(old, hex_of(new))
    return QSvgRenderer(QByteArray(text.encode()))


def draw_icon(painter, name, x, y, size, ink="text"):
    _renderer(name, current(), ink).render(painter, QRectF(x, y, size, size))


def use(name):
    """Show the whole program in this theme, title bar and message boxes included."""
    _now["theme"] = name if name == DARK else LIGHT
    app = QApplication.instance()
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if name == DARK else Qt.ColorScheme.Light)
    palette = QPalette()
    for role, token in (
            (QPalette.Window, "bg"), (QPalette.WindowText, "text"), (QPalette.Base, "field"), (QPalette.Text, "text"),
            (QPalette.Button, "button"), (QPalette.ButtonText, "text"), (QPalette.Highlight, "selection"),
            (QPalette.HighlightedText, "on_primary"), (QPalette.PlaceholderText, "sub")):
        palette.setColor(role, color(token))
    app.setPalette(palette)
    app.setStyleSheet(_SHEET.format(**{token: hex_of(token) for token in COLORS}))


# Only for what Qt draws itself: typing fields, lists, scroll bars and message boxes. widgets.py paints the rest.
_SHEET = """
* {{ font-family: Pretendard; font-size: 15px; }}
QLineEdit, QPlainTextEdit {{
  color: {text}; background: {field}; border: 1px solid {edge}; border-radius: 8px; padding: 0 10px;
  selection-background-color: {selection}; selection-color: {on_primary}; }}
QLineEdit {{ height: 38px; }}
QPlainTextEdit {{ padding: 6px 6px; }}
QListWidget {{ color: {text}; background: {soft}; border: 0; border-radius: 8px; padding: 6px; outline: 0; }}
QListWidget::item {{ height: 26px; }}
QListWidget::item:selected {{ color: {text}; background: {button_press}; }}
QComboBox {{ combobox-popup: 0; }}
QComboBox QAbstractItemView {{
  color: {text}; background: {toast}; border: 1px solid {edge}; outline: 0; padding: 4px;
  selection-background-color: {primary}; selection-color: {on_primary}; }}
QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 0 8px; }}
QScrollArea, QScrollArea > QWidget > QWidget#body {{ background: transparent; border: 0; }}
QScrollBar {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ width: 12px; }}
QScrollBar:horizontal {{ height: 12px; }}
QScrollBar::handle {{ background: {scroll}; border-radius: 3px; margin: 3px; }}
QScrollBar::handle:vertical {{ min-height: 36px; }}
QScrollBar::handle:horizontal {{ min-width: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMessageBox {{ background: {bg}; }}
QMessageBox QLabel {{ color: {text}; }}
QMessageBox QPushButton {{
  color: {text}; background: {button}; border: 1px solid {edge}; border-radius: 8px;
  min-height: 34px; min-width: 60px; padding: 0 14px; font-weight: 600; }}
QMessageBox QPushButton:hover {{ background: {button_hover}; }}
QMessageBox QPushButton:pressed {{ background: {button_press}; }}
QMessageBox QPushButton:focus {{ border: 2px solid {focus}; }}
"""
