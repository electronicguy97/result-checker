"""The building blocks of the window. They paint themselves with the current theme, so a new theme only needs a repaint."""

import ctypes
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QRadioButton, QSizePolicy, QWidget
from shiboken6 import isValid

import theme
import words as W
from theme import STYLES, color, draw_icon, metrics


# --- text ------------------------------------------------------------------

def width_of(text, style):
    return ceil(metrics(style).horizontalAdvance(text))


@lru_cache(4096)
def wrap(text, style, width):
    """Lines no wider than width. Breaks at spaces only (Qt would break inside Korean words), except in longer words."""
    measure = metrics(style).horizontalAdvance
    lines = []
    for part in text.split("\n"):
        line = None
        for word in part.split(" "):
            trial = word if line is None else f"{line} {word}"
            if measure(trial) <= width:
                line = trial
                continue
            if line is not None:
                lines.append(line)
            while measure(word) > width and len(word) > 1:
                fits = 1
                while measure(word[:fits + 1]) <= width:
                    fits += 1
                lines.append(word[:fits])
                word = word[fits:]
            line = word
        lines.append(line)
    return lines


def draw_lines(painter, lines, style, ink, x, y, width=0, right=False):
    """Returns the y below the last line."""
    height, size = STYLES[style][1], metrics(style)
    painter.setFont(theme.font(style))
    painter.setPen(color(ink))
    for line in lines:
        left = x + width - size.horizontalAdvance(line) if right else x
        painter.drawText(QPointF(left, y + (height - size.height()) / 2 + size.ascent()), line)
        y += height
    return y


def painter_for(widget):
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.Antialiasing)
    return painter


def rounded(painter, rect, radius, fill, line=None, width=1.0):
    """A rounded rectangle; the line lies inside rect."""
    painter.setBrush(color(fill) if fill else Qt.NoBrush)
    painter.setPen(QPen(color(line), width) if line else Qt.NoPen)
    inset = width / 2 if line else 0
    painter.drawRoundedRect(QRectF(rect).adjusted(inset, inset, -inset, -inset), radius, radius)


def grows_with_text(widget):
    policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)


class Text(QLabel):
    """A text that wraps at spaces. bold is an optional first part in bold. single keeps it on one line."""

    def __init__(self, text="", style="body", ink="text", bold="", single=False, right=False):
        super().__init__(text)
        self.style_name, self.ink, self.bold, self.single, self.right = style, ink, bold, single, right
        self.setTextFormat(Qt.PlainText)
        if bold:
            self.setAccessibleName(f"{bold} {text}")
        if single:
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        else:
            self.setWordWrap(True)  # without it QLabel drops the height-for-width policy
            grows_with_text(self)

    def show_text(self, text):
        """Set the text; without one the label takes no room."""
        self.setText(text)
        self.setVisible(bool(text))

    def _indent(self):
        return width_of(self.bold, "strong") + 8 if self.bold else 0

    def lines(self, width):
        return [self.text()] if self.single else wrap(self.text(), self.style_name, width - self._indent())

    def sizeHint(self):
        widest = max(width_of(line, self.style_name) for line in self.text().split("\n"))
        return QSize(widest + self._indent() + 1, len(self.text().split("\n")) * STYLES[self.style_name][1])

    def minimumSizeHint(self):
        full = self.sizeHint()
        return full if self.single else QSize(min(full.width(), 60 + self._indent()), STYLES[self.style_name][1])

    def heightForWidth(self, width):
        return len(self.lines(width)) * STYLES[self.style_name][1]

    def paintEvent(self, _):
        painter, lines = painter_for(self), self.lines(self.width())
        top = max(self.height() - len(lines) * STYLES[self.style_name][1], 0) / 2  # beside something higher
        if self.bold:
            draw_lines(painter, [self.bold], "strong", self.ink, 0, top)
        draw_lines(painter, lines, self.style_name, self.ink, self._indent(), top,
                   self.width() - self._indent(), self.right)


class Icon(QWidget):
    def __init__(self, name, size=20):
        super().__init__()
        self.name = name
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        draw_icon(painter_for(self), self.name, 0, 0, self.width())


class Line(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), color("line"))


class Panel(QWidget):
    """A rounded area. shadow draws the light theme's shadow around it, and a thin line in the dark theme."""

    def __init__(self, fill="soft", radius=14, line=None, shadow=False):
        super().__init__()
        self.fill, self.radius, self.line, self.shadow = fill, radius, line, shadow

    def paintEvent(self, _):
        painter, area, line = painter_for(self), QRectF(self.rect()), self.line
        if self.shadow:
            area.adjust(8, 8, -8, -8)
            if theme.current() == theme.DARK:
                line = "line"
            else:
                shade = color("text")
                shade.setAlphaF(0.018)
                painter.setPen(Qt.NoPen)
                painter.setBrush(shade)
                for grow in range(1, 8):
                    painter.drawRoundedRect(area.adjusted(-grow, 2 - grow, grow, 2 + min(grow, 6)),
                                            self.radius + grow, self.radius + grow)
        rounded(painter, area, self.radius, self.fill, line)


# --- buttons ------------------------------------------------------------------

class Button(QPushButton):
    """kind: primary, secondary, quiet, danger, link, or band (on the dark band)."""
    FILLS = {"primary": ("primary", "primary_hover", "primary_press"),
             "secondary": ("button", "button_hover", "button_press"),
             "quiet": (None, "button_hover", "button_press"), "danger": (None, "button_hover", "button_press"),
             "band": ("band_button", "band_button", "band_button"), "link": (None, None, None)}
    INKS = {"primary": "on_primary", "danger": "bad", "band": "on_band_button"}

    def __init__(self, text, kind="secondary", picture=None, size="normal"):
        super().__init__(text)
        self.kind, self.picture = kind, picture
        self.high, self.pad, self.style_name, self.radius = {
            "normal": (40, 18, "button", 8), "small": (36, 14, "small_button", 8), "big": (52, 26, "big", 10)}[size]
        if kind in ("quiet", "danger"):
            self.pad = 10
        elif kind == "link":
            self.high, self.pad, self.style_name = 28, 0, "body" if size == "normal" else "small"
        ready(self)

    def set_kind(self, kind):
        self.kind = kind
        self.update()

    def sizeHint(self):
        picture = 28 if self.picture else 0
        return QSize(width_of(self.text(), self.style_name) + 2 * self.pad + picture + 1, self.high)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        painter, area = painter_for(self), self.rect()
        state = 2 if self.isDown() else 1 if self.underMouse() else 0
        fill, ink = self.FILLS[self.kind][state], self.INKS.get(self.kind, "text")
        line = "edge" if self.kind == "secondary" else None
        if not self.isEnabled():
            fill, ink, line = "disabled", "on_disabled", None
        if fill:
            rounded(painter, area, self.radius, fill, line)
        width = width_of(self.text(), self.style_name)
        x = (area.width() - width - (28 if self.picture else 0)) / 2
        if self.picture:
            draw_icon(painter, self.picture, x, (area.height() - 20) / 2, 20, ink)
            x += 28
        top = (area.height() - STYLES[self.style_name][1]) / 2
        bottom = draw_lines(painter, [self.text()], self.style_name, ink, x, top)
        if self.kind == "link":
            painter.fillRect(QRectF(x, bottom - 2, width, 2 if state else 1), color(ink))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


def ready(control):
    """The keyboard reaches it, a click does not leave a focus ring, and it repaints under the pointer."""
    control.setFocusPolicy(Qt.TabFocus)
    control.setAttribute(Qt.WA_Hover)
    control.setCursor(Qt.PointingHandCursor)
    if isinstance(control, (Button, Day, Switch, ThemeChoice)):
        control.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)


class Day(QCheckBox):
    def __init__(self, name):
        super().__init__(name)
        self.setAccessibleName(W.DAY.format(name=name))
        ready(self)

    def sizeHint(self):
        return QSize(48, 48)

    minimumSizeHint = sizeHint

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        state = "_press" if self.isDown() else "_hover" if self.underMouse() else ""
        fill = "primary" + state if on else "button" + state if state else "field"
        rounded(painter, self.rect(), 24, fill, None if on else "edge")
        draw_lines(painter, [self.text()], "button", "on_primary" if on else "text",
                   (48 - width_of(self.text(), "button")) / 2, 12.5)


class ThemeChoice(QRadioButton):
    """One of the two joined words that pick the theme."""

    def __init__(self, text):
        super().__init__(text)
        ready(self)

    def sizeHint(self):
        return QSize(width_of(self.text(), "small_strong") + 24, 32)

    minimumSizeHint = sizeHint

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        if on:
            rounded(painter, self.rect(), 8, None, "text", 1.5)
        elif self.isDown() or self.underMouse():
            rounded(painter, self.rect(), 8, "button_press" if self.isDown() else "button_hover")
        style = "small_strong" if on else "small"
        draw_lines(painter, [self.text()], style, "text" if on else "sub",
                   (self.width() - width_of(self.text(), style)) / 2, 6)


def _windows_animates():
    on = ctypes.c_int(1)
    ctypes.WinDLL("user32").SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(on.value)


class Switch(QCheckBox):
    """The only switch in the program: automatic checking. Its words are part of what can be pressed."""

    def __init__(self):
        super().__init__()
        ready(self)
        self.at = 0.0
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(120)
        self.slide.valueChanged.connect(self._moved)

    def _moved(self, at):
        self.at = at
        self.update()

    def set_on(self, on):
        self.setChecked(on)
        self.setText(W.SWITCH_ON if on else W.SWITCH_OFF)
        self.updateGeometry()
        goal = float(on)
        if self.isVisible() and _windows_animates():
            self.slide.stop()
            self.slide.setStartValue(self.at)
            self.slide.setEndValue(goal)
            self.slide.start()
        else:
            self._moved(goal)

    def sizeHint(self):
        return QSize(width_of(self.text(), "strong") + 12 + 44 + 1, 32)

    minimumSizeHint = sizeHint

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        draw_lines(painter, [self.text()], "strong", "text", 0, 4.5)
        track = QRectF(self.width() - 44, 4, 44, 24)
        if not self.isEnabled():
            rounded(painter, track, 12, "disabled")
        elif on:
            rounded(painter, track, 12, "primary_hover" if self.underMouse() else "primary")
        else:
            rounded(painter, track, 12, "button_hover" if self.underMouse() else "field", "edge", 2)
        size = 12 + 2 * self.at
        middle = track.left() + 12 - 2 * (1 - self.at) + 20 * self.at
        painter.setPen(Qt.NoPen)
        painter.setBrush(color("on_disabled" if not self.isEnabled() else "on_primary" if on else "edge"))
        painter.drawEllipse(QPointF(middle, 16), size / 2, size / 2)


class _Choice:
    """A check box or radio button whose text wraps."""
    GAP = 30

    def _prepare(self):
        ready(self)
        grows_with_text(self)

    def sizeHint(self):
        return QSize(width_of(self.text(), "body") + self.GAP + 1, 31)

    def minimumSizeHint(self):
        return QSize(min(self.sizeHint().width(), 120), 31)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return len(wrap(self.text(), "body", width - self.GAP)) * 23 + 8

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        painter.translate(0, max(self.height() - self.heightForWidth(self.width()), 0) / 2)
        box, radius = QRectF(1, 5.5, 20, 20), 5 if isinstance(self, QCheckBox) else 10
        state = "_press" if self.isDown() else "_hover" if self.underMouse() else ""
        fill = "primary" + state if on else "button" + state if state else "field"
        rounded(painter, box, radius, fill, None if on else "edge", 1.5)
        if on and radius == 5:
            draw_icon(painter, "check", 2, 6.5, 18, "on_primary")
        elif on:
            painter.setBrush(color("on_primary"))
            painter.drawEllipse(box.center(), 4, 4)
        draw_lines(painter, wrap(self.text(), "body", self.width() - self.GAP), "body", "text", self.GAP, 4)


class Check(_Choice, QCheckBox):
    def __init__(self, text, on=False):
        QCheckBox.__init__(self, text)
        self.setChecked(on)
        self._prepare()


class Radio(_Choice, QRadioButton):
    def __init__(self, text, on=False):
        QRadioButton.__init__(self, text)
        self.setChecked(on)
        self._prepare()


class Combo(QComboBox):
    def __init__(self, values, value, name, big=False):
        super().__init__()
        self.big = big
        self.addItems(values)
        self.setCurrentText(value)
        self.setAccessibleName(name)
        self.setMaxVisibleItems(10)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        ready(self)

    def sizeHint(self):
        widest = max((width_of(self.itemText(i), "number" if self.big else "body") for i in range(self.count())), default=0)
        return QSize(min(widest, 300) + (62 if self.big else 58), 48 if self.big else 40)

    minimumSizeHint = sizeHint

    def wheelEvent(self, event):
        event.ignore()  # scrolling the page must not change a deadline

    def paintEvent(self, _):
        painter, area = painter_for(self), self.rect()
        rounded(painter, area, 8, "button_hover" if self.underMouse() else "field", "edge")
        style = "number" if self.big else "body"
        text = metrics(style).elidedText(self.currentText(), Qt.ElideMiddle, area.width() - 50)
        draw_lines(painter, [text], style, "text", 14, (area.height() - STYLES[style][1]) / 2)
        draw_icon(painter, "chevron-down", area.width() - 34, (area.height() - 20) / 2, 20)


class FoldRow(QPushButton):
    """The line that opens and closes a part. The note says what the part is set to while it is closed."""

    def __init__(self, title, line=True):
        super().__init__(title)
        self.note, self.opened, self.line = "", False, line
        self.setAutoDefault(False)
        ready(self)
        grows_with_text(self)

    def show_state(self, opened, note):
        self.opened, self.note = opened, "" if opened else note
        self.setAccessibleName(f"{self.text()}, {W.OPENED if opened else W.CLOSED + '. ' + note}")
        self.updateGeometry()
        self.update()

    def _room(self, width):
        return max(width - 28 - width_of(self.text(), "button") - 16, 60)

    def sizeHint(self):
        return QSize(300, 51)

    minimumSizeHint = sizeHint

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return max(51, len(wrap(self.note, "small", self._room(width))) * 20 + 31)

    def paintEvent(self, _):
        painter, width = painter_for(self), self.width()
        if self.isDown() or self.underMouse():
            rounded(painter, self.rect().adjusted(0, 4, 0, -3), 8, "button_press" if self.isDown() else "button_hover")
        if self.line:
            painter.fillRect(QRectF(0, 0, width, 1), color("line"))
        draw_icon(painter, "chevron-down" if self.opened else "chevron-right", 0, 16, 20)
        draw_lines(painter, [self.text()], "button", "text", 28, 14.5)
        draw_lines(painter, wrap(self.note, "small", self._room(width)), "small", "sub",
                   width - self._room(width), 16, self._room(width) - 4, right=True)


class ResultRow(QPushButton):
    """One rule that needs nothing from the user, on one line that opens."""
    LEFT, SIDE = 70, 22

    def __init__(self, picture, ink, name, summary, word, next_check):
        super().__init__(name)
        self.picture, self.ink, self.summary, self.word, self.next_check = picture, ink, summary, word, next_check
        self.opened = self.loud = False  # loud: the summary asks for a look
        ready(self)
        grows_with_text(self)
        self.set_opened(False)

    def set_opened(self, opened):
        self.opened = opened
        self.setAccessibleName(". ".join((self.text(), self.word, self.summary, self.next_check,
                                          W.OPENED if opened else W.CLOSED)))
        self.update()

    def _right(self):
        return max(width_of(self.word, "state"), width_of(self.next_check, "small"))

    def _lines(self, width):
        room = max(width - self.LEFT - self._right() - self.SIDE - 36 - 16, 60)
        return wrap(self.text(), "strong", room), wrap(self.summary, "small", room)

    def sizeHint(self):
        return QSize(420, 71)

    minimumSizeHint = sizeHint

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        name, summary = self._lines(width)
        return max(len(name) * 23 + len(summary) * 20, 41) + 29

    def paintEvent(self, _):
        painter, width, height = painter_for(self), self.width(), self.height()
        if self.isDown() or self.underMouse():
            painter.fillRect(self.rect(), color("button_press" if self.isDown() else "button_hover"))
        name, summary = self._lines(width)
        draw_icon(painter, self.picture, 26, (height - 24) / 2, 24)
        y = draw_lines(painter, name, "strong", "text", self.LEFT, 14)
        draw_lines(painter, summary, "small", self.ink if self.loud else "sub", self.LEFT, y)
        right = width - self.SIDE - 36
        draw_lines(painter, [self.word], "state", self.ink, 0, (height - 41) / 2, right, right=True)
        draw_lines(painter, [self.next_check], "small", "sub", 0, (height - 41) / 2 + 21, right, right=True)
        draw_icon(painter, "chevron-down" if self.opened else "chevron-right",
                  width - self.SIDE - 20, (height - 20) / 2, 20)


# --- keyboard focus ------------------------------------------------------------

class FocusRing(QWidget):
    """A ring 2 px outside the control that has the keyboard focus. host is a page part that holds controls."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.target, self.watched = None, []

    def follow(self, target, host):
        for widget in filter(isValid, self.watched):
            widget.removeEventFilter(self)
        self.target, self.watched = target, []
        if target is None:
            self.hide()
            return
        self.on_band, widget = False, target
        while widget is not host:
            self.watched.append(widget)
            widget.installEventFilter(self)
            widget = widget.parentWidget()
            self.on_band = self.on_band or getattr(widget, "fill", "") == "band"
        self.setParent(host)
        self._place()
        self.show()

    def _place(self):
        corner = self.target.mapTo(self.parentWidget(), self.target.rect().topLeft())
        self.setGeometry(corner.x() - 4, corner.y() - 4, self.target.width() + 8, self.target.height() + 8)
        self.raise_()
        self.update()

    def eventFilter(self, _, event):
        if event.type() in (QEvent.Move, QEvent.Resize):
            self._place()
        return False

    def paintEvent(self, _):
        radius = 28 if isinstance(self.target, Day) else 12
        rounded(painter_for(self), self.rect(), radius, None, "on_band" if self.on_band else "focus", 2)
