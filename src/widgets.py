"""The building blocks of the window. They paint themselves with the current colors and sizes of theme.py, so a new theme or
text size only needs a repaint and an arrangement."""

import ctypes
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QAbstractTableModel, QEvent, QItemSelectionModel, QModelIndex, QPoint, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QBoxLayout, QCheckBox, QComboBox, QHeaderView, QLabel,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy, QStyledItemDelegate, QTableView,
                               QVBoxLayout, QWidget)
from shiboken6 import isValid

import theme
import words as W
from theme import color, draw_icon, high, metrics, px

SIDE = 16  # the margin of the list
LONGEST = 30_000  # letters of a text that are shown: a file may have any number of them in one line
NARROW = 560  # below this width, in letters of the usual size, things go under each other


def control_high():
    """The height of a button, a field and a line of a form."""
    return high() + 12


def is_narrow(width, limit=NARROW):
    return width / theme.scale() < limit


def announce(widget, text):
    """Have a screen reader say this once."""
    QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


# --- text ------------------------------------------------------------------

def width_of(text, style):
    return ceil(metrics(style).horizontalAdvance(text))


def wrap(runs, width):
    """Lines of [(x, number of the run, text)] no wider than width. runs: ((text, style, gap before it), ...).
    Breaks at spaces only (Qt would break inside Korean words), except in longer words."""
    return _wrap(runs, width, theme.scale())


def _fitting(text, begin, room, measure, guess):
    """How many letters of the text from begin on are no wider than room. Measures little more than those."""
    fits, over, tries = 0, len(text) - begin + 1, 0
    while over - fits > 1:
        n = min(max(guess, fits + 1), over - 1)
        size, tries = measure(text[begin:begin + n]), tries + 1
        if size <= room:
            fits = n
        else:
            over = n
        guess = int(n * room / size) + (size <= room) if size > 0 and tries < 5 else min((fits + over) // 2, 2 * fits + 1)
    # Korean in parts (NFD): the first letter of a syllable alone is wider than the whole one, which may still fit.
    while "\u1100" <= text[begin + fits:begin + fits + 1] <= "\u115f" and (more := next(
            (n for n in (3, 2) if begin + fits + n <= len(text) and measure(text[begin:begin + fits + n]) <= room), 0)):
        fits += more
    return fits


@lru_cache(4096)
def _wrap(runs, width, _):
    lines, line, end = [], [], 0
    for number, (text, style, gap) in enumerate(runs):
        measure, start = metrics(style).horizontalAdvance, end + gap if line else 0
        guess = int(width / metrics(style).averageCharWidth()) + 1
        for i, part in enumerate(text.split("\n")):
            if i:
                lines.append([*line, (start, number, piece)])
                line, start = [], 0
            begin = 0
            while True:
                fits = _fitting(part, begin, width - start, measure, guess)
                if begin + fits == len(part) and (fits or not line or start <= width):
                    break
                space = part.rfind(" ", begin, begin + fits + 1) if start <= width else -1
                if space < 0 and not line:  # a word longer than the line
                    # Before a syllable of which the first letter alone did not fit.
                    fits = next((n - 1 for n in range(max(fits - 2, 2), fits) if measure(part[begin:begin + n]) > width), fits)
                    space = begin + max(fits, 1)
                    if space == len(part):
                        break
                if space >= 0:
                    line.append((start, number, part[begin:space]))
                    begin = space + (part[space] == " ")
                lines.append(line)
                line, start = [], 0
            piece = part[begin:]
        line.append((start, number, piece))
        end = start + measure(piece)
    return [*lines, line]


def draw_text(painter, text, style, ink, x, y, line_high=0):
    """One line of text in the middle of a line of this height."""
    size = metrics(style)
    painter.setFont(theme.font(style))
    painter.setPen(color(ink))
    painter.drawText(QPointF(x, y + ((line_high or high(style)) - size.height()) / 2 + size.ascent()), text)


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
    """A text that wraps at spaces. bold is a first part in bold, word a last one; mark is the color of either.
    single keeps it on one line."""

    def __init__(self, text="", style="body", ink="text", single=False):
        super().__init__(text)
        self.style_name, self.ink, self.single = style, ink, single
        self.bold = self.word = ""
        self.mark = "text"
        self.setTextFormat(Qt.PlainText)
        if single:
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        else:
            self.setWordWrap(True)  # without it QLabel drops the height-for-width policy
            grows_with_text(self)

    def show_text(self, text, ink=None, bold="", word="", mark="text"):
        """Set the text; without one the label takes no room."""
        self.bold, self.word, self.mark, self.ink = bold, word, mark, ink or self.ink
        self.setText(text)
        self.setAccessibleName(f"{bold} {text}" if bold else f"{text}, {word}" if word else "")
        self.setVisible(bool(text))
        self.updateGeometry()
        self.update()

    def runs(self):
        text = self.text()
        if len(text) > LONGEST:
            text = text[:LONGEST] + W.CUT.format(n=len(text) - LONGEST)
        return (*(((self.bold, "strong", 0),) if self.bold else ()), (text, self.style_name, px(4)),
                *(((self.word, "strong", px(12)),) if self.word else ()))

    def lines(self, width):
        return wrap(self.runs(), 1 << 24 if self.single else width)

    def sizeHint(self):
        runs, lines = self.runs(), wrap(self.runs(), 1 << 24)
        widest = max(x + width_of(text, runs[n][1]) for line in lines for x, n, text in line)
        return QSize(ceil(widest) + 1, len(lines) * high(self.style_name))

    def minimumSizeHint(self):
        full = self.sizeHint()
        return full if self.single else QSize(min(full.width(), px(60)), high(self.style_name))

    def heightForWidth(self, width):
        return len(self.lines(width)) * high(self.style_name)

    def paintEvent(self, _):
        painter, lines, runs = painter_for(self), self.lines(self.width()), self.runs()
        marked = 0 if self.bold else len(runs) - 1 if self.word else None
        y = max(self.height() - len(lines) * high(self.style_name), 0) / 2  # beside something higher
        for line in lines:
            for x, n, text in line:
                draw_text(painter, text, runs[n][1], self.mark if n == marked else self.ink, x, y, high(self.style_name))
            y += high(self.style_name)


class Icon(QWidget):
    def __init__(self, name, size=18):
        super().__init__()
        self.name, self.size_ = name, size
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(px(self.size_), max(px(self.size_), high()))

    def paintEvent(self, _):
        size = px(self.size_)
        draw_icon(painter_for(self), self.name, 0, (self.height() - size) / 2, size)


class Line(QWidget):
    def __init__(self, ink="line"):
        super().__init__()
        self.ink = ink
        self.setFixedHeight(1)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), color(self.ink))


class Fill(QWidget):
    """A part of the window with a color of its own. line: "top" or "bottom"."""

    def __init__(self, fill="bg", line=""):
        super().__init__()
        self.fill, self.line = fill, line

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), color(self.fill))
        if self.line:
            painter.fillRect(0, 0 if self.line == "top" else self.height() - 1, self.width(), 1, color("line"))


class Band(Fill):
    """Something to know, across the whole window: a text and perhaps a button."""

    def __init__(self, fill="soft", picture=None):
        super().__init__(fill, "bottom")
        self.text, self.button = Text(), Button("")
        self.across = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.across.setSpacing(8)
        self.across.setContentsMargins(SIDE, 6, SIDE, 6)
        if picture:
            self.across.addWidget(Icon(picture))
        self.across.addWidget(self.text, 1)
        self.across.addWidget(self.button)
        self.button.hide()
        self.hide()

    def show_text(self, text, bold="", button="", ink="text", mark="text"):
        self.text.show_text(text, ink, bold, mark=mark)
        self.button.setText(button)
        self.button.updateGeometry()
        self.button.setVisible(bool(button))
        self.setVisible(bool(text))

    def arrange(self, width):
        """Put the button beside the text or, in a narrow window, under it. Returns the height."""
        below = is_narrow(width) and not self.button.isHidden()
        self.across.setDirection(QBoxLayout.TopToBottom if below else QBoxLayout.LeftToRight)
        self.setMinimumHeight(control_high() + 12)
        return max(self.layout().totalHeightForWidth(width), control_high() + 12)


# --- buttons ------------------------------------------------------------------

class Button(QPushButton):
    """kind: primary, secondary, alert (secondary, about a problem), quiet (without a border), danger or link."""
    FILLS = {"primary": ("primary", "primary_hover", "primary_press"),
             "secondary": ("button", "button_hover", "button_press"), "alert": ("button", "button_hover", "button_press"),
             "quiet": (None, "button_hover", "button_press"), "danger": (None, "button_hover", "button_press"),
             "link": (None, None, None)}
    INKS = {"primary": "on_primary", "danger": "bad", "alert": "bad"}

    def __init__(self, text, kind="secondary", big=False):
        super().__init__(text)
        self.kind, self.big = kind, big
        self.busy = False  # at work: it keeps the focus, but there is nothing to press
        self.target = self.aim = None  # what it acts on now, and when it was pressed: see acts_on_target
        self.held = self.down = False  # with the mouse, which may leave it and come back; and in whichever way
        ready(self)

    def set_kind(self, kind):
        self.kind = kind
        self.update()

    def _style(self):
        return "body" if self.kind == "link" else "strong"

    def _pad(self):
        return 12 if self.kind != "link" else 6 if theme.contrast() else 0

    def sizeHint(self):
        above = 8 if self.kind == "link" else 16 if self.big else 12
        return QSize(width_of(self.text(), self._style()) + 2 * self._pad() * (2 if self.big else 1) + 1, high() + above)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        painter, area = painter_for(self), self.rect()
        state = 0 if self.busy else 2 if self.isDown() else 1 if self.underMouse() else 0
        fill, ink = self.FILLS[self.kind][state], "sub" if self.busy else self.INKS.get(self.kind, "text")
        line = "edge" if self.kind in ("secondary", "alert") or theme.contrast() else None
        if not self.isEnabled():
            fill, ink, line = "disabled" if self.kind != "link" else None, "on_disabled", "on_disabled" if theme.contrast() else None
        if fill or line:
            rounded(painter, area, 4, fill, line, 2 if theme.contrast() else 1)
        width = width_of(self.text(), self._style())
        x, y = (area.width() - width) / 2, (area.height() - high()) / 2
        draw_text(painter, self.text(), self._style(), ink, x, y)
        if self.kind == "link" and not theme.contrast():
            painter.fillRect(QRectF(x, y + high() - 1, width, 2 if state else 1), color(ink))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        left = event.button() == Qt.LeftButton
        self.held = self.held and not left
        super().mousePressEvent(event)
        self.held = self.held or left

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.held = self.held and event.button() != Qt.LeftButton


def acts_on_target(button, action):
    """Call action(*target) for a click, unless the button came to stand for something else since it was first pressed.
    Qt says pressed again when a mouse that holds the button comes back to it."""
    def pressed():
        if not button.down and not (button.held and QApplication.mouseButtons() & Qt.LeftButton):
            button.aim = button.target
        button.down = True

    def clicked():
        if button.target is not None and button.target == button.aim:
            action(*button.target)
    button.pressed.connect(pressed)
    button.released.connect(lambda: setattr(button, "down", False))
    button.clicked.connect(lambda *_: clicked())


def ready(control):
    """The keyboard reaches it, a click does not leave a focus ring, and it repaints under the pointer."""
    control.setFocusPolicy(Qt.TabFocus)
    control.setAttribute(Qt.WA_Hover)
    control.setCursor(Qt.PointingHandCursor)
    if isinstance(control, (Button, Switch)):
        control.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)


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
        return QSize(36 + 8 + width_of(self.text(), "small") + 1, max(high("small"), 20) + 4)

    minimumSizeHint = sizeHint

    def hitButton(self, point):
        return self.rect().contains(point)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        draw_text(painter, self.text(), "small", "text", 44, (self.height() - high("small")) / 2)
        track = QRectF(0, (self.height() - 20) / 2, 36, 20)
        if not self.isEnabled():
            rounded(painter, track, 10, "disabled", "on_disabled" if theme.contrast() else None)
        elif on:
            rounded(painter, track, 10, "primary_hover" if self.underMouse() else "primary")
        else:
            rounded(painter, track, 10, "button_hover" if self.underMouse() else "field", "edge", 1.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color("on_disabled" if not self.isEnabled() else "on_primary" if on else "edge"))
        painter.drawEllipse(QPointF(10 + 16 * self.at, track.center().y()), 6, 6)


class _Choice:
    """A check box or radio button whose text wraps."""
    GAP = 26

    def _prepare(self, name):
        ready(self)
        grows_with_text(self)
        if name:
            self.setAccessibleName(name)

    def _lines(self, width):
        return wrap(((self.text(), "body", 0),), width - self.GAP)

    def sizeHint(self):
        return QSize(width_of(self.text(), "body") + self.GAP + 1, high() + 10)

    def minimumSizeHint(self):
        return QSize(min(self.sizeHint().width(), self.GAP + px(90)), high() + 10)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return len(self._lines(width)) * high() + 10

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter, on = painter_for(self), self.isChecked()
        painter.translate(0, max(self.height() - self.heightForWidth(self.width()), 0) / 2)
        top, square = 5 + (high() - 18) / 2, isinstance(self, QCheckBox)
        box = QRectF(0, top, 18, 18)
        state = "_press" if self.isDown() else "_hover" if self.underMouse() else ""
        fill, mark, line = "primary" + state if on else "button" + state if state else "field", "on_primary", None if on else "edge"
        if not self.isEnabled():
            fill, mark, line = "disabled", "on_disabled", "on_disabled"
        rounded(painter, box, 3 if square else 9, fill, line)
        if on and square:
            draw_icon(painter, "check", 1, top + 1, 16, mark)
        elif on:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color(mark))
            painter.drawEllipse(box.center(), 4, 4)
        for i, [(_, _, text)] in enumerate(self._lines(self.width())):
            draw_text(painter, text, "body", "text" if self.isEnabled() else "on_disabled", self.GAP, 5 + i * high())


class Check(_Choice, QCheckBox):
    def __init__(self, text, on=False, name=""):
        QCheckBox.__init__(self, text)
        self.setChecked(on)
        self._prepare(name)


class Radio(_Choice, QRadioButton):
    def __init__(self, text, on=False, name=""):
        QRadioButton.__init__(self, text)
        self.setChecked(on)
        self._prepare(name)


class Combo(QComboBox):
    """What is chosen is the value of an item, never its text: a name from outside may look like one of ours."""

    def __init__(self, items, value, name):
        """items: {value: text}, or the values where they are the texts."""
        super().__init__()
        self.show_items(items, value)
        self.setAccessibleName(name)
        self.setMaxVisibleItems(10)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        ready(self)

    def _size(self, most):
        widest = max((width_of(self.itemText(i), "body") for i in range(self.count())), default=0)
        return QSize(min(widest, px(most)) + 42, control_high())

    def sizeHint(self):
        return self._size(300)

    def minimumSizeHint(self):
        return self._size(60)  # a long name gives way to the window; the open list shows all of it

    def show_items(self, items, value):
        self.clear()
        for one, text in items.items() if isinstance(items, dict) else zip(items, items):
            self.addItem(text, one)
        self.choose(value)
        self.updateGeometry()

    def value(self):
        return self.currentData()

    def choose(self, value):
        self.setCurrentIndex(max(self.findData(value), 0))

    def wheelEvent(self, event):
        event.ignore()  # scrolling the page must not change a deadline

    def showPopup(self):
        view = self.view()
        view.setMinimumWidth(view.sizeHintForColumn(0) + view.verticalScrollBar().sizeHint().width() + 2 * view.frameWidth() + 8)
        super().showPopup()

    def paintEvent(self, _):
        painter, area = painter_for(self), self.rect()
        rounded(painter, area, 4, "button_hover" if self.underMouse() else "field", "edge", 2 if theme.contrast() else 1)
        text = metrics("body").elidedText(self.currentText(), Qt.ElideMiddle, area.width() - 40)
        draw_text(painter, text, "body", "text", 11, (area.height() - high()) / 2)
        draw_icon(painter, "chevron-down", area.width() - 26, (area.height() - 16) / 2, 16)


# --- the table of rules ---------------------------------------------------------

class Rules(QAbstractTableModel):
    """rows: objects with id, picture, style, ink, name, result, due, word (the state) and spoken (the whole row)."""
    HEAD = ("", W.RULE, W.RESULT, W.NEXT_DEADLINE)

    def __init__(self):
        super().__init__()
        self.rows = []

    def take(self, rows):
        """Take over new rows without a reset, which would lose the place of the user."""
        before, now = len(self.rows), len(rows)
        if now > before:
            self.beginInsertRows(QModelIndex(), before, now - 1)
            self.rows = rows
            self.endInsertRows()
        elif now < before:
            self.beginRemoveRows(QModelIndex(), now, before - 1)
            self.rows = rows
            self.endRemoveRows()
        changed = self.rows != rows
        self.rows = rows
        if rows and (changed or now != before):
            self.dataChanged.emit(self.index(0, 0), self.index(now - 1, 3))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, way, role=Qt.DisplayRole):
        if way == Qt.Horizontal and role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return self.HEAD[section] or (W.STATE if role == Qt.AccessibleTextRole else "")

    def data(self, index, role=Qt.DisplayRole):
        row, column = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            return ("", row.name, row.result, row.due)[column]
        if role == Qt.AccessibleTextRole and column < 2:
            return row.spoken if column else row.word


class _Cell(QStyledItemDelegate):
    """Paints the texts itself: a name from outside is never taken for anything but letters."""

    def paint(self, painter, option, index):
        table, area = self.parent(), option.rect
        row, column = table.model().rows[index.row()], index.column()
        chosen = row.id == table.chosen
        painter.save()
        if chosen:
            painter.fillRect(area, color("row_on"))
        painter.fillRect(area.x(), area.bottom(), area.width(), 1, color("line"))
        painter.setRenderHint(QPainter.Antialiasing)  # only now: it would leave seams between the cells
        if column == 0:
            size = px(18)
            draw_icon(painter, row.picture, area.x() + SIDE, area.y() + (area.height() - 1 - size) / 2, size, chosen=chosen)
        else:
            style = row.style if column == 1 else "body"
            ink = "on_primary" if chosen and theme.contrast() else row.ink if column == 2 else "text"
            room = min(area.right() + 1, table.viewport().width()) - area.x() - 16
            text = metrics(style).elidedText(index.data()[:max(room, 0) + 1], Qt.ElideRight, room)
            draw_text(painter, text, style, ink, area.x() + 8, area.y(), area.height() - 1)
        painter.restore()


class _Head(QHeaderView):
    def __init__(self, table):
        super().__init__(Qt.Horizontal, table)
        self.setSectionsClickable(False)
        self.setHighlightSections(False)
        self.setSectionResizeMode(QHeaderView.Fixed)
        self.setMinimumSectionSize(0)

    def sizeHint(self):
        return QSize(100, high("small") + 8)

    def paintEvent(self, _):
        painter = painter_for(self.viewport())
        for i in range(self.count()):
            if not self.isSectionHidden(i):
                draw_text(painter, self.model().headerData(i, Qt.Horizontal), "small", "sub", self.sectionViewportPosition(i) + 8, 3)
        painter.fillRect(0, self.height() - 1, self.width(), 1, color("edge"))


class Table(QTableView):
    """One stop of the Tab key. The chosen row is the one under the list; without one the keyboard still has a place."""
    picked = Signal(object, bool)  # the id of a row that the user chose; whether with the mouse
    entered = Signal()  # Enter in the chosen row
    reached = Signal()  # the keyboard comes here, or stays on its row

    def __init__(self):
        super().__init__()
        self.chosen = None
        self.setModel(Rules())
        self.setItemDelegate(_Cell(self))
        self.setHorizontalHeader(_Head(self))
        self.setAccessibleName(W.RULE)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setTabKeyNavigation(False)  # Tab leaves the table
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.setCornerButtonEnabled(False)
        self.setAutoScroll(False)  # ListPage says when
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(1)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)

    @staticmethod
    def row_high():
        return high() + 14

    def high_for(self, rows):
        return int(self.horizontalHeader().sizeHint().height() + rows * self.row_high())

    def arrange(self, narrow):
        """The columns. narrow: without the next deadline, which the part under the list then says."""
        self.verticalHeader().setDefaultSectionSize(self.row_high())
        self.verticalScrollBar().setSingleStep(self.row_high())
        self.setColumnHidden(3, narrow)
        state, name, due = 26 + px(18), max(130, self.width() * 22 // 100), 0 if narrow else px(158)
        for column, width in enumerate((state, name, max(self.width() - state - name - due, 0), due)):
            if width:
                self.setColumnWidth(column, width)
        self.updateGeometries()

    def ids(self):
        return [row.id for row in self.model().rows]

    def take(self, rows, chosen):
        """New rows, and which of them is chosen. Returns whether that is another one, or in another place."""
        before = self.chosen, self.currentIndex().row()
        self.model().take(rows)
        marks, self.chosen = self.selectionModel(), chosen
        if chosen is None:
            marks.clearSelection()
            if not self.hasFocus():
                marks.setCurrentIndex(QModelIndex(), QItemSelectionModel.NoUpdate)
        else:
            marks.setCurrentIndex(self.model().index(self.ids().index(chosen), 1),
                                  QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        self.viewport().update()
        return chosen is not None and (chosen, self.currentIndex().row()) != before

    def row_seen(self):
        return self.viewport().rect().intersects(self.visualRect(self.currentIndex()))

    def place(self):
        """The rectangle of the row that has the keyboard, inside this widget, or None."""
        index = self.currentIndex()
        if not index.isValid():
            return None
        area = self.visualRect(index)
        return QRectF(0, area.y() + self.viewport().y(), self.width(), area.height()).toRect()

    def currentChanged(self, now, before):
        super().currentChanged(now, before)
        if now.isValid() and now.column() != 1:  # the name is the cell that is read aloud
            self.selectionModel().setCurrentIndex(now.siblingAtColumn(1), QItemSelectionModel.NoUpdate)

    def _pick(self, row, mouse=False):
        if 0 <= row < len(self.model().rows):
            self.picked.emit(self.model().rows[row].id, mouse)

    def keyPressEvent(self, event):
        key, now, last = event.key(), self.currentIndex().row(), len(self.model().rows) - 1
        page = max(self.viewport().height() // self.row_high() - 1, 1)
        steps = {Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_PageUp: -page, Qt.Key_PageDown: page}
        if key in (Qt.Key_Return, Qt.Key_Enter) and self.chosen is not None:
            self.entered.emit()
        elif key in steps and self.chosen is not None:
            self._pick(min(max(now + steps[key], 0), last))
        elif key in (Qt.Key_Home, Qt.Key_End):
            self._pick(0 if key == Qt.Key_Home else last)
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, *steps):
            self._pick(max(now, 0))
        elif key in (Qt.Key_Left, Qt.Key_Right):  # one stop for a row
            self.reached.emit()
        else:
            event.ignore()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pick(self.rowAt(event.position().toPoint().y()), True)

    def mouseMoveEvent(self, event):
        pass

    def mouseReleaseEvent(self, event):
        pass

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if not self.currentIndex().isValid():
            self.selectionModel().setCurrentIndex(self.model().index(0, 1), QItemSelectionModel.NoUpdate)
        if event.reason() != Qt.MouseFocusReason:
            self.reached.emit()
        self.viewport().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:  # Qt would read a name from outside as a formatted text
            return True
        return super().viewportEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus() and self.currentIndex().isValid():
            area = self.visualRect(self.currentIndex())
            painter = QPainter(self.viewport())
            painter.setPen(QPen(color("on_primary" if theme.contrast() and self.chosen is not None else "focus"), 2))
            painter.drawRect(1, area.y() + 1, self.viewport().width() - 2, area.height() - 3)


# --- the list ---------------------------------------------------------------------

class TitleRow(Fill):
    """The answer of the list. It stays where it is while the rest scrolls."""

    def __init__(self):
        super().__init__()
        self.title, self.detail = Text(style="title", single=True), Text(ink="sub")
        self.show_new = Button("", "alert")
        for part in (self.title, self.detail, self.show_new):
            part.setParent(self)
        self.show_new.hide()

    def high_for(self, width, new):
        return self._places(width, new)[0]

    def arrange(self, width, new):
        """Put everything in its place and return the height. new: with the button for new problems."""
        height, *places = self._places(width, new)
        for part, place in zip((self.title, self.detail, self.show_new), places):
            part.setVisible(place is not None)
            if place:
                part.setGeometry(*place)
        return height

    def _places(self, width, new):
        """(height, place of the title, of the detail, of the button), the last two None where they are not shown."""
        room, button = width - 2 * SIDE, self.show_new.sizeHint()
        title, detail = self.title.sizeHint(), self.detail.sizeHint()
        first = max(button.height(), title.height()) if new else title.height()
        left = room - button.width() - 12 if new else room
        beside = title.width() + px(12) + detail.width() <= left
        top, bottom = 12 + (first - title.height()) // 2, 12 + first
        detailed = pressed = None
        if not self.detail.text():
            pass
        elif beside:
            low = [(high(s) - metrics(s).height()) / 2 + metrics(s).ascent() for s in ("title", "body")]
            detailed = SIDE + title.width() + px(12), round(top + low[0] - low[1]), detail.width(), detail.height()
        elif not new:
            detailed = SIDE, bottom + 2, room, self.detail.heightForWidth(room)
            bottom += 2 + detailed[3]
        if new and title.width() <= left:
            pressed = width - SIDE - button.width(), 12 + (first - button.height()) // 2, button.width(), button.height()
        elif new:
            pressed = SIDE, bottom + 4, button.width(), button.height()
            bottom += 4 + button.height()
        return bottom + 8, (SIDE, top, title.width(), title.height()), detailed, pressed


class Facts(QWidget):
    """Names at the left, texts at the right. They only change; none is made anew."""
    GAP = 3

    def __init__(self, count):
        super().__init__()
        self.setObjectName("body")
        self.facts = []
        self.pairs = [(Text(ink="sub", single=True), Text()) for _ in range(count)]
        for pair in self.pairs:
            for part in pair:
                part.setParent(self)
                part.hide()

    def show_facts(self, facts):
        """facts: [(name, text, color, whether only for a table without the next deadline)]"""
        self.facts = facts

    def arrange(self, width, narrow):
        facts = [fact for fact in self.facts if narrow or not fact[3]]
        for i, (name, text) in enumerate(self.pairs):
            fact = facts[i] if i < len(facts) else ("", "", "text")
            if (name.text(), text.text(), text.ink) != fact[:3]:
                name.show_text(fact[0])
                text.show_text(fact[1], fact[2])
        shown = self.pairs[:len(facts)]
        left, y = max((name.sizeHint().width() for name, _ in shown), default=0) + 15, 0
        for name, text in shown:
            name.setGeometry(0, y, left, high())
            text.setGeometry(left, y, width - left, text.heightForWidth(width - left))
            y = text.geometry().bottom() + 1 + self.GAP
        self.resize(width, max(y - self.GAP, 0))
        return self.height()


class Pane(QWidget):
    """Everything about the chosen rule, under the table."""

    def __init__(self):
        super().__init__()
        self.name, self.count, self.next = Text(style="name"), Text(style="small", ink="sub", single=True), Button("")
        self.facts, self.view = Facts(8), QScrollArea()
        self.folder, self.edit, self.mark = self.aimed = Button(W.OPEN_FOLDER), Button(W.EDIT), Button("", "quiet")
        self.view.setWidget(self.facts)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.viewport().setAutoFillBackground(False)
        self.facts.setAutoFillBackground(False)
        for part in (self.name, self.count, self.next, self.view, self.folder, self.edit, self.mark):
            part.setParent(self)
        self.narrow = False  # whether the table has no room for the next deadline
        self.step = 0, None, True

    def show_step(self, many, place, confirmed):
        """The way to the next rule that needs a look: how many there are, and the place of this one among them, if any."""
        self.step = many, place, confirmed

    def _show_step(self, narrow):
        many, place, confirmed = self.step
        shown = many > 0 and (many, place) != (1, 1)
        name = W.NEXT_PROBLEM if confirmed else W.NEXT_ITEM
        of, all_ = (W.PROBLEM_OF, W.LOOK) if confirmed else (W.ITEM_OF, W.ITEMS)
        count = of.format(n=many, i=place) if place else all_.format(n=many)
        self.count.show_text(count if shown and not narrow else "")
        self.next.setText(name + ("" if not narrow else W.ONE_OF.format(i=place, n=many) if place else W.ALL_OF.format(n=many)))
        self.next.setAccessibleName(f"{name}, {count}")
        self.next.setVisible(shown)

    def _parts(self, width):
        """(height of the first line, of the facts, of the buttons), with the first line in its place."""
        self._show_step(is_narrow(width))
        room, right = width - 2 * SIDE, 0
        for part in (self.next, self.count):
            if not part.isHidden():
                size = part.sizeHint()
                part.setGeometry(width - SIDE - right - size.width(), 13 + (control_high() - size.height()) // 2, size.width(), size.height())
                right += size.width() + 12
        name = self.name.heightForWidth(room - right)
        above = max((control_high() - high("name")) // 2, 0)
        self.name.setGeometry(SIDE, 13 + above, min(room - right, self.name.sizeHint().width()), name)
        x, rows = 0, [[]]
        for button in (self.folder, self.edit, self.mark):
            if not button.isHidden():
                size = button.sizeHint()
                if x and x + size.width() > room:
                    x = 0
                    rows.append([])
                rows[-1].append((button, x, size))
                x += size.width() + 8
        self.rows = rows
        return max(name + 2 * above, control_high()), self.facts.arrange(room, self.narrow), len(rows) * (control_high() + 8) - 8

    def high_for(self, width):
        """(the height for everything, the least one: two lines of the facts)"""
        first, facts, buttons = self._parts(width)
        rest = 13 + first + 6 + 10 + buttons + 14
        return rest + facts, rest + min(facts, 2 * high() + Facts.GAP)

    def arrange(self, width, height):
        first, facts, buttons = self._parts(width)
        self.setGeometry(0, self.y(), width, height)
        top, room = 13 + first + 6, height - (13 + first + 6 + 10 + buttons + 14)
        self.view.setGeometry(SIDE, top, width - SIDE - 2, min(room, facts))
        self.view.setFocusPolicy(Qt.TabFocus if facts > room else Qt.NoFocus)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if facts > room else Qt.ScrollBarAlwaysOff)
        self.view.verticalScrollBar().setSingleStep(high())
        for i, row in enumerate(self.rows):
            for button, x, size in row:
                button.setGeometry(SIDE + x, top + min(room, facts) + 10 + i * (control_high() + 8), size.width(), size.height())

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), color("bg"))
        painter.fillRect(0, 0, self.width(), 1, color("edge"))


class ListPage(QWidget):
    """The bands, the title, the table and the part under it. Where they do not fit, all but the title scroll together."""
    ROWS = 2.5  # so much of the table is always there

    def __init__(self):
        super().__init__()
        self.title, self.table, self.pane = TitleRow(), Table(), Pane()
        self.state, self.new, self.notices, self.saved = Band(), Band("bad_bg"), Band("unknown_bg"), Band(picture="check")
        self.bands = (self.state, self.new, self.notices, self.saved)
        self.has_new = False  # problems that the user has not seen yet
        self.one = False  # whether everything scrolls together
        self.outer, self.content = QScrollArea(self), QWidget()
        self.content.setObjectName("body")
        self.outer.setWidget(self.content)
        self.outer.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.outer.setFocusPolicy(Qt.NoFocus)
        self.outer.viewport().setAutoFillBackground(False)
        self.content.setAutoFillBackground(False)
        self.empty = QWidget(self.content)
        self.pick = Button(W.PICK_FILE, "primary", big=True)
        inside = QVBoxLayout(self.empty)
        inside.setContentsMargins(SIDE, 22, SIDE, SIDE)
        inside.setSpacing(0)
        for part in (Text(W.HERO_DETAIL), 12, self.pick, 12, Text(W.WHICH_FILES), Text(W.WRONG_FILES), 12, Text(W.READ_ONLY, "small", "sub")):
            inside.addSpacing(part) if isinstance(part, int) else inside.addWidget(part)
        inside.addStretch(1)
        for part in (*self.bands, self.table, self.pane):
            part.setParent(self.content)
        self.title.setParent(self)
        self.pane.hide()

    def order(self):
        """What the Tab key goes through, from the top."""
        return [self.title.show_new, *(band.button for band in self.bands), self.pick, self.table, self.pane.name, self.pane.next,
                self.pane.view, self.pane.folder, self.pane.edit, self.pane.mark]

    def take(self, rows, chosen):
        """New rows. The table follows the chosen one, but not from where the user had scrolled it out of sight."""
        seen = self.table.row_seen()
        moved = self.table.take(rows, chosen)
        self.arrange()
        if moved and seen:
            self.table.scrollTo(self.table.currentIndex())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        table = self.table
        seen = table.row_seen()
        self.arrange()
        if seen:
            table.scrollTo(table.currentIndex())

    def _bands(self, width, new):
        """Put the bands under each other. Returns the height."""
        y = 0
        self.new.setVisible(new)
        for band in self.bands:
            if not band.isHidden():
                height = band.arrange(width)
                band.setGeometry(0, y, width, height)
                y += height
        return y

    def _shows(self, control):
        area = control.rect().translated(control.mapTo(self.outer.viewport(), QPoint(0, 0)))
        return control.isVisible() and self.outer.viewport().rect().contains(area)

    def arrange(self):
        """Everything in its place. A button with the keyboard that could be seen stays in view."""
        focus = self.window().focusWidget()
        focus = focus if isinstance(focus, Button) and self.content.isAncestorOf(focus) and self._shows(focus) else None
        self._arrange()
        if focus and self.one:
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
            self.outer.ensureWidgetVisible(focus, 0, 12)

    def _arrange(self):
        width, height, table, pane = self.width(), self.height(), self.table, self.pane
        rows = len(table.model().rows)
        self.empty.setVisible(not rows)
        table.setVisible(bool(rows))
        if not rows:
            self.one = False
            top = self.title.arrange(width, False)
            self._bands(width, False)
            self.title.setGeometry(0, 0, width, top)
            self.outer.setGeometry(0, top, width, height - top)
            inside = self.empty.layout()
            if inside.totalHeightForWidth(width) > height - top:
                width -= self.outer.verticalScrollBar().sizeHint().width()
            self.content.resize(width, max(inside.totalHeightForWidth(width), height - top))
            self.empty.setGeometry(self.content.rect())
            return
        least = table.high_for(min(rows, self.ROWS))
        bands, title = self._bands(width, self.has_new), self.title.high_for(width, False)
        # Without the next deadline in the table the part under it says when that is.
        pane.narrow = theme.scale() >= 1.5 and is_narrow(width, 640)
        whole, short = (0, 0) if pane.isHidden() else pane.high_for(width)
        room = height - bands - title
        self.one = room < least + short
        if not self.one:
            high_now = room - min(whole, room - least)
            seen, cut = divmod(high_now - table.high_for(0), table.row_high())
            if whole and table.high_for(rows) > high_now and not 0.2 < cut / table.row_high() < 0.8:
                # More rows below, but the last one seems to be the end: show it cut in half.
                high_now = max(table.high_for(seen + (0.5 if cut / table.row_high() >= 0.8 else -0.5)), least)
            self.outer.setGeometry(0, 0, width, height)
            self.content.resize(width, height)
            self.title.arrange(width, False)
            self.title.setGeometry(0, bands, width, title)
            table.setGeometry(0, bands + title, width, high_now)
            pane.move(0, bands + title + high_now)
            pane.arrange(width, room - high_now)
        else:
            before = self.pane.y() if self.outer.y() else None  # the scrolling goes on where it was
            title = self.title.arrange(width, self.has_new)
            self.title.setGeometry(0, 0, width, title)
            self.outer.setGeometry(0, title, width, height - title)
            inner = width - self.outer.verticalScrollBar().sizeHint().width()
            bands = self._bands(inner, False)
            table.setGeometry(0, bands, inner, least)
            pane.move(0, bands + least)
            whole = 0 if pane.isHidden() else pane.high_for(inner)[0]
            pane.arrange(inner, whole)
            # So much that the name of the rule can go to the top.
            self.content.resize(inner, bands + least + (max(whole, height - title) if whole else 0))
            bar = self.outer.verticalScrollBar()
            if before is not None and bar.value():
                bar.setValue(bar.value() + pane.y() - before)
        pane.name.setFocusPolicy(Qt.ClickFocus if self.one else Qt.NoFocus)
        table.arrange(pane.narrow)
        self.title.raise_()
        if not self.one and self.window().focusWidget() is pane.name:  # no place for the keyboard any more
            table.setFocus(Qt.OtherFocusReason)

    def show_pane(self):
        """Where everything scrolls together: the name of the chosen rule goes to the top."""
        if self.one:
            self.outer.verticalScrollBar().setValue(self.pane.y())

    def show_row(self):
        """The row that has the keyboard comes into view, in the table and where everything scrolls together."""
        self.table.scrollTo(self.table.currentIndex())
        if self.one and (area := self.table.place()):
            area.translate(self.table.pos())
            self.outer.ensureVisible(0, area.top(), 0, 0)
            self.outer.ensureVisible(0, area.bottom(), 0, 0)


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
        widget = target
        while widget is not host:
            self.watched.append(widget)
            widget.installEventFilter(self)
            widget = widget.parentWidget()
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
        rounded(painter_for(self), self.rect(), 7, None, "focus", 2)
