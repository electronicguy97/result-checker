"""Every color, text style and picture of the window, by name. The size of the texts and the contrast theme come from
Windows; both are only read."""

import ctypes
import os
import re
import winreg
from ctypes import wintypes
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
    "row_on": ("#E6E9EE", "#2E3846"),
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
    "ok": ("#0B6B3A", "#63CE92"),
    "bad": ("#B42318", "#FF9A8F"),
    "bad_bg": ("#FDEEEC", "#3A1D1D"),
    "unknown": ("#8A4B00", "#F5BE5B"),
    "unknown_bg": ("#FFF3DC", "#35280F"),
    "on_status": ("#FFFFFF", "#12161D"),
}
# With a contrast theme of Windows the names stand for these colors of Windows instead (the numbers of GetSysColor).
_WINDOW, _WINDOWTEXT, _HIGHLIGHT, _HIGHLIGHTTEXT, _GRAYTEXT = 5, 8, 13, 14, 17
_SYSTEM = {**dict.fromkeys(COLORS, _WINDOW), **dict.fromkeys(
    ("text", "sub", "line", "edge", "focus", "scroll", "ok", "bad", "unknown"), _WINDOWTEXT), **dict.fromkeys(
    ("primary", "primary_hover", "primary_press", "row_on", "selection"), _HIGHLIGHT),
    "on_primary": _HIGHLIGHTTEXT, "on_disabled": _GRAYTEXT}
STYLES = {  # name: (size, line height, weight), before the text size of Windows
    "title": (18, 24, 700),
    "name": (16, 22, 600),
    "body": (14, 20, 400),
    "strong": (14, 20, 600),
    "name_row": (14, 20, 700),
    "small": (13, 20, 400),
}
FAMILY = "Pretendard"  # Qt takes missing letters from Windows fonts; naming one here costs half a second at the start
_SVG_COLORS = {"#4A5568": "sub", "#0B6B3A": "ok", "#B42318": "bad", "#8A4B00": "unknown", "#fff": "on_status"}

_now = {"theme": LIGHT, "scale": 100, "contrast": None}


# --- what Windows says ---------------------------------------------------------

def windows_text_size():
    """The text size of Windows' accessibility settings in percent."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Accessibility") as key:
            value = winreg.QueryValueEx(key, "TextScaleFactor")[0]
    except OSError:
        return 100
    return min(max(value, 100), 225) if isinstance(value, int) else 100


class _HighContrast(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("lpszDefaultScheme", wintypes.LPWSTR)]


def windows_contrast():
    """{number of GetSysColor: color} of the contrast theme, or None when there is none."""
    user32, found = ctypes.WinDLL("user32"), _HighContrast(cbSize=ctypes.sizeof(_HighContrast))
    if not user32.SystemParametersInfoW(0x42, found.cbSize, ctypes.byref(found), 0) or not found.dwFlags & 1:
        return None
    user32.GetSysColor.restype = wintypes.DWORD
    colors = {}
    for number in (_WINDOW, _WINDOWTEXT, _HIGHLIGHT, _HIGHLIGHTTEXT, _GRAYTEXT):
        value = user32.GetSysColor(number)
        colors[number] = QColor(value & 255, value >> 8 & 255, value >> 16 & 255).name()
    return colors


# --- now ------------------------------------------------------------------------

def current():
    return _now["theme"]


def contrast():
    """Whether the colors are those of a contrast theme of Windows."""
    return _now["contrast"] is not None


def scale():
    """How many times larger than usual the texts are."""
    return _now["scale"] / 100


def px(size):
    """A size that grows with the texts."""
    return round(size * scale())


def high(style="body"):
    """The height of one line."""
    return px(STYLES[style][1])


def hex_of(name):
    return _now["contrast"][_SYSTEM[name]] if contrast() else COLORS[name][current() == DARK]


def color(name):
    return QColor(hex_of(name))


def _asset(*parts):
    """A picture or font: next to the code in the built program, in design/ when run from source."""
    built = os.path.join(APP_DIR, *parts)
    return built if os.path.exists(built) else os.path.join(APP_DIR, "..", "design", *parts)


def load_fonts():
    for weight in ("Regular", "SemiBold", "Bold"):
        QFontDatabase.addApplicationFont(_asset("fonts", f"Pretendard-{weight}.ttf"))


def font(style):
    return _font(style, _now["scale"])


def metrics(style):
    return _metrics(style, _now["scale"])


@lru_cache(None)
def _font(style, _):
    size, _, weight = STYLES[style]
    made = QFont(FAMILY)
    made.setPixelSize(px(size))
    made.setWeight(QFont.Weight(weight))
    return made


@lru_cache(None)
def _metrics(style, scale):
    return QFontMetricsF(_font(style, scale))


@lru_cache(None)
def _svg(name):
    with open(_asset("icons", name + ".svg"), encoding="utf-8") as f:
        return f.read()


@lru_cache(256)
def _renderer(name, colors):
    new = dict(colors)
    return QSvgRenderer(QByteArray(re.sub("#[0-9A-Za-z]+", lambda old: new[old[0]], _svg(name)).encode()))


def draw_icon(painter, name, x, y, size, ink="text", chosen=False):
    """ink is for the plain pictures; those of the states have their own colors. chosen: in the chosen row of the table,
    where a contrast theme has only two colors."""
    names = {**_SVG_COLORS, "#14213D": ink}
    if chosen and contrast():
        names = {old: "row_on" if new == "on_status" else "on_primary" for old, new in names.items()}
    _renderer(name, tuple((old, hex_of(new)) for old, new in names.items())).render(painter, QRectF(x, y, size, size))


def use(name):
    """Show the whole program in this theme, title bar and message boxes included."""
    _now["theme"] = name if name == DARK else LIGHT
    _apply()


def follow_windows():
    """Take over the text size and the contrast theme of Windows. Returns whether one of them changed."""
    now = {"scale": windows_text_size(), "contrast": windows_contrast()}
    if all(_now[key] == value for key, value in now.items()):
        return False
    _now.update(now)
    _apply()
    return True


def _apply():
    app = QApplication.instance()
    app.styleHints().setColorScheme(Qt.ColorScheme.Unknown if contrast() else
                                    Qt.ColorScheme.Dark if current() == DARK else Qt.ColorScheme.Light)
    palette = QPalette()
    for role, token in (
            (QPalette.Window, "bg"), (QPalette.WindowText, "text"), (QPalette.Base, "field"), (QPalette.Text, "text"),
            (QPalette.Button, "button"), (QPalette.ButtonText, "text"), (QPalette.Highlight, "selection"),
            (QPalette.HighlightedText, "on_primary"), (QPalette.PlaceholderText, "sub")):
        palette.setColor(role, color(token))
    app.setPalette(palette)
    app.setStyleSheet(_SHEET.format(**{token: hex_of(token) for token in COLORS}, size=px(STYLES["body"][0]),
                                    field_high=high() + 10, item=high() + 6))


# Only for what Qt draws itself: typing fields, lists, scroll bars and message boxes. widgets.py paints the rest.
# A field and a button are 32 high: one line, 5 above and below it and the border.
_SHEET = """
* {{ font-family: Pretendard; font-size: {size}px; }}
QLineEdit, QPlainTextEdit {{
  color: {text}; background: {field}; border: 1px solid {edge}; border-radius: 4px; padding: 0 10px;
  selection-background-color: {selection}; selection-color: {on_primary}; }}
QLineEdit {{ height: {field_high}px; }}
QPlainTextEdit {{ padding: 6px 6px; }}
QListWidget {{ color: {text}; background: {field}; border: 1px solid {edge}; border-radius: 4px; padding: 5px; outline: 0; }}
QListWidget::item {{ height: {item}px; }}
QListWidget::item:selected {{ color: {text}; background: {field}; }}
QComboBox {{ combobox-popup: 0; }}
QComboBox QAbstractItemView {{
  color: {text}; background: {toast}; border: 1px solid {edge}; outline: 0; padding: 4px;
  selection-background-color: {primary}; selection-color: {on_primary}; }}
QComboBox QAbstractItemView::item {{ min-height: {field_high}px; padding: 0 8px; }}
QTableView {{ background: transparent; border: 0; outline: 0; }}
QHeaderView {{ background: transparent; border: 0; }}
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
  color: {text}; background: {button}; border: 1px solid {edge}; border-radius: 4px;
  min-height: {field_high}px; min-width: 60px; padding: 0 12px; font-weight: 600; }}
QMessageBox QPushButton:hover {{ background: {button_hover}; }}
QMessageBox QPushButton:pressed {{ background: {button_press}; }}
QMessageBox QPushButton:focus {{ border: 2px solid {focus}; }}
"""
