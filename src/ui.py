"""The single window: the list of rules, making and changing a rule, and the settings."""

import os
import sys
import threading
from dataclasses import dataclass, replace
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QFileDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QScrollArea, QScrollBar, QVBoxLayout, QWidget)
from shiboken6 import isValid

import engine
import files
import flow
import summary
import theme
import windows
import words as W
from engine import NORMAL, PROBLEM, UNKNOWN, when
from flow import LATE_HOURS, Mistake, deadline_text
from store import DEFAULT_BANNED, Store
from theme import high, px
from widgets import (Band, Button, Check, Combo, Fill, FocusRing, Icon, Line, ListPage, Radio, Switch, Text,
                     acts_on_target, announce, control_high, is_narrow, width_of)

NAME = "결과 확인 도구"
# The groups of summary.py: picture, style of the name, color of the result, color of the state
LOOKS = {PROBLEM: ("state-problem", "name_row", "bad", "bad"), UNKNOWN: ("state-unknown", "name_row", "unknown", "unknown"),
         "early": ("state-early", "name_row", "unknown", "unknown"), "odd": ("state-unknown", "name_row", "unknown", "unknown"),
         "marked": ("check", "body", "text", "text"), "waiting": ("state-waiting", "body", "text", "text"),
         "normal": ("state-normal", "body", "text", "ok")}
KINDS = {"file": "일반 파일", "csv": "CSV", "excel": "엑셀"}
FIRST_SHEET = "(첫 번째 시트)"
NOTHING_READ = {"error": "", "sheets": [], "header": [], "rows": None, "opaque": False, "modified": None}  # of an example
REFRESH_MS, WATCH_MS = 30_000, 5_000
SMALLEST = 720, 489
EDGE = 24  # the margin of a form
LABEL, PART_LABEL, VALUE = 116, 96, 760  # widths in a form, for letters of the usual size
NOTICE_SETTINGS = "ms-settings:notifications"


def sheet_text(name):
    """The name of a sheet, "" for the first one. The first one and a sheet that is really called so look different."""
    return f"'{name}'" if name == FIRST_SHEET else name or FIRST_SHEET


def sheet_items(names):
    return {name: sheet_text(name) for name in ("", *names)}


def column(parent=None, margins=(0, 0, 0, 0)):
    layout = QVBoxLayout(parent)
    layout.setSpacing(0)
    layout.setContentsMargins(*margins)
    return layout


def line_of(*items, gap=8, parent=None, margins=(0, 0, 0, 0)):
    """Items side by side. None is free room; (widget, 1) takes the free room."""
    layout = QHBoxLayout(parent)
    layout.setSpacing(gap)
    layout.setContentsMargins(*margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def stack(layout, *items):
    """Put widgets, layouts and gaps (numbers) under each other."""
    for item in items:
        if isinstance(item, int):
            layout.addSpacing(item)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def texts(*parts):
    """Texts under each other, as high as a button when it is one line."""
    return stack(column(margins=(0, 6, 0, 6)), *parts)


def beside(text, link):
    """A text, or a layout of some, with its link right after it."""
    last = column(margins=(0, 2, 0, 2))
    last.addStretch(1)
    last.addWidget(link)
    return line_of(texts(text), last, None)


def empty(layout):
    while item := layout.takeAt(0):
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            empty(item.layout())


def controls(layout):
    """What the Tab key can reach in a layout, in the order in which it is laid out."""
    for i in range(layout.count()):
        item = layout.itemAt(i)
        widget, inside = item.widget(), item.layout() or item.widget() and item.widget().layout()
        if widget and widget.focusPolicy() & Qt.TabFocus:
            yield widget
        elif inside:
            yield from controls(inside)


def on_click(button, action):
    button.clicked.connect(lambda *_: action())
    return button


@dataclass(frozen=True)
class Row:
    """One line of the table, ready to show."""
    id: int
    picture: str
    style: str
    ink: str
    name: str
    result: str
    due: str
    word: str
    spoken: str


class _Mail(QObject):
    """Brings work from another thread back to the window's thread."""
    arrived = Signal(object)

    def __init__(self):
        super().__init__()
        self.arrived.connect(self.act, Qt.QueuedConnection)

    @Slot(object)
    def act(self, work):
        work()


class App(QWidget):
    def __init__(self, data_dir, task_name, task_args, clock=engine.Clock, shortcut=None):
        super().__init__()
        self.data_dir, self.clock = data_dir, clock
        self.store = Store(data_dir)
        theme.load_fonts()
        theme.follow_windows()
        theme.use(self.store.get("theme", theme.LIGHT))
        self.mail = _Mail()
        self.checking = self.saving = False
        self.auto = flow.AutoCheck(self.store, task_name, task_args, clock, shortcut)
        self.draft = self.example = None
        # What the form shows belongs to self.draft and self.example, and its answers go only there. Another file that is
        # being read gets a draft of its own, which takes their place together with the form.
        self.reading = None  # stands for the reading of the example until the form shows what was read
        self.new_file = False  # whether that is another file than the one of the form
        self.unread = False  # whether the example could not be read the last time
        self.unfolded = set()
        self.doubt = ""  # why the user should look at the name condition first
        self.folds, self.when_sized = {}, []
        self.notice, self.page = "", ""
        self.keep_notice = False  # whether something new could not be shown yet, because the user was choosing something
        self.notices_off = self.asking = False  # whether Windows hides our notifications, and whether we are asking
        self.chosen = None  # the rule under the table
        self.by_user = self.looked = False  # whether it stays there, being used, and whether the user looked at it
        self.items = {}  # {id: (rule, status, next deadline)} of the list
        self.away = False  # whether the window was minimized, or on another page, since the list was filled
        self.looking = None  # the rules that needed a look when the list was filled the last time
        self.unseen, self.told = set(), set()  # those that came since then, until they are looked at; those read aloud
        self.said = ""  # the title that was read aloud
        self.last_when = None  # the last check, for the bottom line

        self.setWindowTitle(f"{NAME} {W.VERSION}")
        self.setWindowIcon(QIcon(windows.ICON))
        room = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(SMALLEST[0], room.width()), min(SMALLEST[1], room.height() - 40))
        self.resize(min(960, room.width()), min(689, room.height() - 40))
        self.move(room.center() - self.rect().center())
        self._frame()

        self.refresh_timer = QTimer(self, singleShot=True, timeout=self._refresh)
        self.watch_timer = QTimer(self, interval=WATCH_MS, timeout=self._watch_auto)
        self.watch_timer.start()
        QApplication.instance().focusChanged.connect(self._focus_moved)
        self.show_list(first=True)
        if self.auto.on and shortcut:  # switched on by a version that made no shortcut
            self.in_background(self.auto.add_shortcut, self._shortcut_made)

    # --- the frame of every page --------------------------------------------

    def _frame(self):
        self.head = Fill(line="bottom")
        self.back_button = on_click(Button(W.TO_LIST, "quiet"), self.show_list)
        self.add_button = on_click(Button(W.ADD_RULE, "quiet"), self.add_rule)
        self.check_button = on_click(Button(W.CHECK_NOW, "quiet"), self.check_now)
        self.settings_button = on_click(Button(W.SETTINGS, "quiet"), self.show_settings)
        line_of(self.back_button, self.add_button, self.check_button, None, self.settings_button,
                gap=4, parent=self.head, margins=(4, 8, 4, 9))

        self.listing = listing = ListPage()
        on_click(listing.state.button, self.turn_on)
        on_click(listing.new.button, self.show_new)
        on_click(listing.title.show_new, self.show_new)
        on_click(listing.notices.button, self.open_notices)
        on_click(listing.pick, self.add_rule)
        on_click(listing.pane.next, self.show_next)
        for button, action in ((listing.pane.folder, lambda rule_id: self.open_folder(self.items[rule_id][0].folder)),
                               (listing.pane.edit, lambda rule_id: self.edit(self.items[rule_id][0])),
                               (listing.pane.mark, self.false_alarm)):
            acts_on_target(button, self._looking_at_it(action))
        for button in listing.pane.aimed:
            button.pressed.connect(self._pin)  # the mouse does not bring the keyboard along
        listing.table.picked.connect(self.pick)
        listing.table.entered.connect(lambda: listing.pane.folder.setFocus(Qt.TabFocusReason))
        listing.table.reached.connect(listing.show_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.body = None
        # A bar of its own in the page margin, so the text does not move when it appears.
        self.bar, inner = QScrollBar(Qt.Vertical, self), self.scroll.verticalScrollBar()
        self.bar.hide()
        inner.rangeChanged.connect(self._range_changed)
        inner.valueChanged.connect(self.bar.setValue)
        self.bar.valueChanged.connect(inner.setValue)

        self.foot = Fill()
        self.foot_line = line_of(gap=8)
        stack(column(self.foot), Line(), self.foot_line)
        self.foot_line.setContentsMargins(EDGE - 12, 10, EDGE, 10)
        self.next_buttons = []

        self.status = Fill("soft", "top")
        self.switch = on_click(Switch(), self._switched)
        self.auto_hint, self.last_check = Text(style="small", ink="sub", single=True), Text(style="small", single=True)
        line_of(self.switch, self.auto_hint, None, self.last_check, gap=16, parent=self.status, margins=(16, 1, 16, 0))

        frame = stack(column(self), self.head)
        frame.addWidget(self.listing, 1)
        frame.addWidget(self.scroll, 1)
        stack(frame, self.foot, self.status)
        self.ring = FocusRing()
        self.ring.setParent(self)
        self.join_tabs()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), theme.color("bg"))

    def _range_changed(self, low, high_):
        inner = self.scroll.verticalScrollBar()
        self.bar.setRange(low, high_)
        self.bar.setPageStep(inner.pageStep())
        self.bar.setSingleStep(inner.singleStep())
        self.bar.setValue(inner.value())
        self.bar.setVisible(high_ > low and not self.scroll.isHidden())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        """Everything that depends on the size of the window or of the texts."""
        self.head.setFixedHeight(control_high() + 17)
        self.foot.setFixedHeight(control_high() + 21)
        self.status.setFixedHeight(high("small") + 12)
        self._fit_status()
        for arrange in self.when_sized:
            arrange(is_narrow(self.width()))
        self.layout().activate()
        self.bar.setGeometry(self.width() - 14, self.scroll.y() + 2, 12, self.scroll.height() - 4)
        self.bar.raise_()

    def event(self, event):
        # The user may have been to the settings of Windows.
        if event.type() in (QEvent.WindowActivate, QEvent.ApplicationPaletteChange) and getattr(self, "page", "") and theme.follow_windows():
            self.restyle()
        if event.type() == QEvent.WindowStateChange and getattr(self, "page", ""):
            if self.isMinimized():
                self.away = True
                self.refresh_timer.stop()
            elif event.oldState() & Qt.WindowMinimized:
                self.update_page()
        return super().event(event)

    def restyle(self):
        """Other colors and sizes for what is there. Nothing is made anew, so that all answers and places stay."""
        for widget in self.findChildren(QWidget):
            widget.updateGeometry()
            widget.update()
        self._fit()
        self.listing.arrange()
        if self.page == "settings":
            self._show_theme()

    def _open(self, page):
        """Show the parts of the window that belong to this page."""
        if page != self.page:  # what was asked for on the other page is not wanted any more
            self.reading = None
            self.unsetCursor()
            self.away = self.away or self.page == "list"
        self.refresh_timer.stop()
        self.ring.follow(None, self)
        self.ring.setParent(self)
        self.page = page
        listing, form = page == "list", page in ("setup", "confirm")
        self.head.setVisible(not form)
        self.back_button.setVisible(page == "settings")
        for button in (self.add_button, self.check_button):
            button.setVisible(listing)
        self.settings_button.setVisible(listing)
        self.listing.setVisible(listing)
        self.scroll.setVisible(not listing)
        self.foot.setVisible(form)
        self.status.setVisible(not form)
        if listing:
            self.bar.hide()
        self.show_auto()

    def clear(self, page, title):
        """Begin a form."""
        self._open(page)
        self.folds, self.when_sized = {}, []
        self.body = QWidget()
        self.body.setObjectName("body")
        whole = column(self.body)
        self.above, self.column = column(), column(margins=(EDGE, 15, EDGE, EDGE))
        stack(whole, self.above, self.column)
        whole.addStretch(1)
        stack(self.column, Text(title, "title"), 12)
        empty(self.foot_line)
        self.next_buttons = []

    def ready(self):
        """Show the form that was just built."""
        old = self.scroll.takeWidget()
        self.scroll.setWidget(self.body)
        self.body.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        if old:
            self.ring.follow(None, self)
            self.ring.setParent(self)  # the keyboard may have passed through the old one meanwhile
            old.deleteLater()
        self._fit()
        self.body.layout().activate()
        self.scroll.verticalScrollBar().setValue(0)
        self.join_tabs()
        self.body.setFocus(Qt.OtherFocusReason)

    def join_tabs(self):
        """The Tab key goes through the window from the top to the bottom."""
        order = [self.back_button, self.add_button, self.check_button, self.settings_button, *self.listing.order(),
                 *(controls(self.body.layout()) if self.body else ()), *controls(self.foot_line), self.switch]
        for one, other in zip(order, order[1:]):
            QWidget.setTabOrder(one, other)

    def _focus_moved(self, _, now):
        listing = self.listing
        if not isValid(self.ring):  # the window is going
            return
        if now is None or not self.isAncestorOf(now) or now in (self.body, listing, listing.table):
            self.ring.follow(None, self)
            return
        if listing.pane.isAncestorOf(now) and now is not listing.pane.name:  # about to do something with this rule
            self._pin()
        host = next((h for h in (self.body, listing.content) if h and h.isAncestorOf(now)), self)
        self.ring.follow(now, host)
        if host is self.body:
            self.scroll.ensureWidgetVisible(now, 0, 40)
        elif host is listing.content and listing.one and now is not listing.pane.name:
            listing.outer.ensureWidgetVisible(now, 0, 12)

    def use_theme(self, name):
        self.store.set("theme", name)
        theme.use(name)

    # --- plumbing ---------------------------------------------------------------

    def report(self, _, error, trace=None):
        """Whatever goes wrong is said, never swallowed. Also installed as sys.excepthook."""
        if not self.reading:
            self.unsetCursor()
        box = QMessageBox(QMessageBox.Critical, NAME, W.ERROR.format(error=error), parent=self)
        box.setTextFormat(Qt.PlainText)
        box.addButton(W.OK, QMessageBox.AcceptRole)
        box.exec()

    def ask(self, text, detail, yes):
        """A question whose safe answer, cancel, is the default."""
        box = QMessageBox(QMessageBox.Warning, NAME, text, parent=self)
        box.setInformativeText(detail)
        box.setTextFormat(Qt.PlainText)  # of both; names are shown as they are
        accept = box.addButton(yes, QMessageBox.DestructiveRole)
        cancel = box.addButton(W.CANCEL, QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def in_background(self, work, then, failed=None):
        def fail(error):
            if failed:
                failed()
            self.report(type(error), error)

        def run():
            try:
                result = work()
            except Exception as e:
                act = lambda error=e: fail(error)  # noqa: E731
            else:
                act = lambda: then(result)  # noqa: E731
            if isValid(self.mail):  # the window may be gone
                self.mail.arrived.emit(act)
        threading.Thread(target=run, daemon=True).start()

    def _watch_auto(self):
        """Notice when automatic checking is switched on or off outside this window."""
        def look():
            seen = self.auto.look()
            if isValid(self.mail):
                self.mail.arrived.emit(lambda: self.auto.seen(seen) and self._auto_changed())
            if self.asking:  # Windows is slow to answer
                return
            self.asking = True
            try:
                off = self.auto.notices_off()
            finally:
                self.asking = False
            if isValid(self.mail):
                self.mail.arrived.emit(lambda: self._notices_seen(off))
        if not self.isMinimized():
            threading.Thread(target=look, daemon=True).start()

    def _notices_seen(self, off):
        if off != self.notices_off:
            self.notices_off = off
            self.update_page()

    # --- parts of a form --------------------------------------------------------------

    def row(self, place, name, *items, label=LABEL):
        """A name at the left and what belongs to it at the right, or under it in a narrow window."""
        row, inside = QWidget(), QWidget()
        row.name = Text(name, ink="sub")
        side = QBoxLayout(QBoxLayout.LeftToRight, row)
        side.setContentsMargins(0, 0, 0, 0)
        named = stack(column(), row.name)
        named.addStretch(1)
        side.addLayout(named)
        side.addWidget(inside, 1000)
        side.addStretch(1)
        stack(column(inside), *items)

        def arrange(narrow):
            side.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
            side.setSpacing(0 if narrow else 12)
            row.name.setMinimumSize(0 if narrow else px(label), high() if narrow else control_high())
            row.name.setMaximumWidth(16777215 if narrow else px(label))
            inside.setMaximumWidth(px(VALUE))
        self.when_sized.append(arrange)
        place.addWidget(row)
        return row

    def sized(self, widget, width=0, lines=0, more=0, most=0):
        """A field whose size grows with its text: a width in letters of the usual size, or a height in lines."""
        def arrange(_):
            if width:
                widget.setFixedWidth(px(width))
            if most:
                widget.setMaximumWidth(px(most))
            if lines:
                widget.setFixedHeight(lines * high() + more)
        self.when_sized.append(arrange)
        arrange(False)
        return widget

    def band(self, fill, text, bold="", button="", action=None, ink="text"):
        """A band across the form, above its title."""
        band = Band(fill)
        band.show_text(text, bold, button, ink)
        if action:
            on_click(band.button, action)
        self.when_sized.append(lambda _: band.arrange(self.width()))
        self.above.addWidget(band)
        return band

    def fold(self, place, key, note):
        """A part that says what it is set to and opens where it is. Returns the column inside."""
        title, said = flow.FOLDED[key][0], Text()
        link, inside = Button("", "link"), QWidget()
        link.setObjectName("fold-" + key)
        content = column(inside, (0, 4, 0, 8))
        self.row(place, title, beside(said, link), inside)

        def show():
            opened = key in self.unfolded
            said.show_text("" if opened else note())
            link.setText(W.FOLD if opened else W.CHANGE)
            link.setAccessibleName(f"{title} {link.text()}, {W.OPENED if opened else W.CLOSED}")
            link.updateGeometry()
            inside.setVisible(opened)

        def toggle():
            self.unfolded ^= {key}
            show()
        on_click(link, toggle)
        self.folds[key] = show  # the page calls it once everything the note needs is there
        return content

    def setting_fold(self, place, part, keep, note=None):
        def text():
            try:
                keep()
            except Mistake as e:
                if part != "names" or not self.pattern.text().strip():  # the name of the rule is asked elsewhere
                    return str(e)
            return note() if note else flow.folded_summary(part, self.draft)
        return self.fold(place, part, text)

    def error_text(self, key):
        """The place under a field that says what is wrong with it."""
        text = self.errors[key] = Text(ink="bad")
        text.hide()
        return text

    # --- a rule: pick a file ----------------------------------------------------------

    def add_rule(self):
        self.draft = self.reading = None
        self.unsetCursor()
        self.pick_example()

    def pick_example(self):
        path, _ = QFileDialog.getOpenFileName(self, W.PICK_FILE)
        if path:
            self.use_example(os.path.normpath(path))

    def use_example(self, path):
        if self.page == "setup":
            self.keep_what_is_valid()
        if self.draft is None:
            self.unfolded = set()
        same = self.draft is not None and os.path.normcase(path) == os.path.normcase(self.draft.example)
        self.load_example(None if same else flow.new_draft(path, self.draft))

    def load_example(self, new=None, go_on=False):
        """Read the example file, then show the form. All answers given meanwhile stay, unless another file was picked:
        new is the draft for it. go_on: leave the form at once, unless there were any."""
        rule, page = new or self.draft, self.page
        self.reading, self.new_file = reading, _ = object(), new is not None
        self.setCursor(Qt.WaitCursor)

        def work():
            info = dict(NOTHING_READ)
            try:
                data, (_, mtime) = files.read_bytes(rule.example)
                info["modified"] = datetime.fromtimestamp(mtime / 1e9)
                info["opaque"] = rule.kind == "file" and bool(data) and files.is_opaque(rule.example, data)
                if rule.kind == "excel":
                    info["sheets"] = files.sheet_names(data)
                if not info["opaque"]:
                    content = files.parse(data, rule.kind, rule.sheet)
                    info["header"], info["rows"] = [h for h in content.header if h], content.rows
            except (files.Busy, files.Unreadable) as e:
                info["error"] = str(e)
            except files.MissingSheet as e:
                info["error"] = W.MISSING_SHEET.format(name=e)
            return info

        def then(info):
            if self.reading is not reading:  # another one was asked for, or the page was left
                return
            self.unsetCursor()
            if new:
                if page == "setup":
                    self.keep_what_is_valid()
                self.draft = flow.take_along(new, self.draft) if self.draft else new
                self.doubt = flow.name_doubt(self.draft)
                if self.doubt:
                    self.unfolded.add("names")
            elif page == "setup":
                try:
                    self.keep_all()
                except Mistake as e:  # half typed; "next" reads again
                    self.show_mistake(e)
                    return
            changed = self.draft != rule
            self.reading, self.new_file, self.example, self.unread = None, False, info, bool(info["error"])
            if not info["error"]:
                self.draft.opaque = info["opaque"]
            self.show_setup()
            if go_on and flow.needs_example(self.store, self.draft, self.unread):
                self.show_unread(flow.unread_example(self.draft, info["error"]))
            elif go_on and not changed:
                self.show_confirm()

        def failed():
            if page == "setup" and new:
                then({**NOTHING_READ, "error": W.NOT_READ})
            elif self.reading is reading:
                self.reading, self.unread = None, True  # "next" goes on without it, unless flow.needs_example
        self.in_background(work, then, failed)

    def step_buttons(self, *buttons, back):
        """The bottom row. buttons: (text, command, kind), rightmost last."""
        empty(self.foot_line)
        self.next_buttons = [on_click(Button(text, kind), command) for text, command, kind in buttons]
        self.foot_line.addWidget(on_click(Button(W.CANCEL, "quiet"), self.cancel))
        if self.page == "setup" and self.draft.id:
            self.foot_line.addWidget(on_click(Button(W.DELETE_RULE, "danger"), self.delete_rule))
        self.foot_line.addStretch(1)
        if back:
            self.foot_line.addWidget(on_click(Button(W.BACK), back))
        for button in self.next_buttons:
            self.foot_line.addWidget(button)

    def cancel(self):
        if self.draft and self.draft.id:
            self._choose_by_user(self.draft.id)
        self.draft = self.reading = None
        self.show_list()

    # --- a rule: the form ---------------------------------------------------------------

    def show_setup(self, go_to=None):
        """go_to: the field to go to, one of the keys below."""
        rule, info = self.draft, self.example
        self.clear("setup", W.EDIT_TITLE if rule.id else W.SETUP_TITLE)
        self.step_buttons((W.NEXT, self.leave_setup, "primary"), back=None if rule.id else self.pick_example)
        self.errors = {}
        if part := {"pattern": "names", "sheet": "names", "conditions": "conditions", "min_rows": "conditions"}.get(go_to):
            self.unfolded.add(part)
        page = self.column

        self.one_off = self.band("unknown_bg", "", action=self.pick_example)
        self.other_file = on_click(Button(W.OTHER_FILE, "link"), self.pick_example)
        self.unread_text = Text(ink="bad")
        self.unread_text.show_text(info["error"])
        if info["error"]:
            read = ""
        elif info["opaque"]:
            read = W.OPAQUE_FILE
        elif info["rows"] is None:
            read = W.TEXT_FILE
        else:
            read = W.TABLE_FILE.format(rows=info["rows"], columns=flow.listed(info["header"]) or W.NONE)
        self.row(page, W.FILE_ROW, 2, line_of(Text(os.path.basename(rule.example)), self.other_file, None),
                 Text(rule.folder, "small", "sub"), *([Text(read, "small", "sub")] if read else []), self.unread_text)
        if self.doubt:
            self.row(page, "", texts(Text(W.NAME_CHECK, "strong", "unknown"), Text(W.NAME_DOUBTS[self.doubt])))
            self._names_fold(page)
        self.name = self.sized(QLineEdit(rule.name), 280)
        self.name.setAccessibleName(W.RULE_NAME)
        stack(page, 10)
        self.row(page, W.RULE_NAME, line_of(self.name, None), self.error_text("name"))
        stack(page, 10, Line(), 10)
        self._when_part(page)
        stack(page, 10, Line(), 10)
        if not self.doubt:
            self._names_fold(page)
            stack(page, 10)
        self._conditions_fold(page)
        stack(page, 10)
        self._since_fold(page)

        self.name.textChanged.connect(lambda _: self.folds["names"]())
        self.list_matches()
        self.preview_when()
        for show in self.folds.values():
            show()
        self.ready()
        if go_to:
            self._go_to({"name": self.name, "days": self.days[0], "pattern": self.pattern,
                         "sheet": self.sheet if self.sheet.parentWidget() else self.pattern,
                         "conditions": self.vars["check_new"], "min_rows": self.min_rows}[go_to])

    def _go_to(self, field):
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # a part may just have opened
        field.setFocus(Qt.TabFocusReason)
        self.scroll.ensureWidgetVisible(field, 0, 80)

    def _when_part(self, page):
        rule = self.draft
        self.days = [Check(name, name=W.DAY.format(name=name)) for name in engine.DAY_NAMES]

        def choose(days):
            for i, day in enumerate(self.days):
                day.setChecked(i in days)
            self.preview_when()
        links = [on_click(Button(text, "link"), lambda days=days: choose(days))
                 for text, days in ((W.EVERY_DAY, range(7)), (W.WEEKDAYS, range(5)))]
        for i, day in enumerate(self.days):
            day.setChecked(i in rule.days)
            on_click(day, self.preview_when)
        hour, minute = rule.time.split(":")
        self.hour = Combo([f"{v:02}" for v in range(24)], hour, W.HOUR)
        self.minute = Combo([f"{v:02}" for v in range(0, 60, 5)], minute, W.MINUTE)
        for combo in (self.hour, self.minute):
            combo.currentTextChanged.connect(lambda _: self.preview_when())
        self.time_help, self.late_hint = Text(style="small", ink="sub"), Text(style="strong", ink="unknown")
        which = QBoxLayout(QBoxLayout.LeftToRight)
        which.setSpacing(12)
        which.addLayout(line_of(*self.days, None, gap=12))
        which.addLayout(line_of(*links, None, gap=20))
        which.addStretch(1)
        self.when_sized.append(lambda narrow: which.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight))
        self.row(page, W.DAYS, which, self.error_text("days"))
        stack(page, 10)
        self.row(page, W.TIME, line_of(self.hour, Text(W.HOUR, single=True), self.minute, Text(W.UNTIL, single=True), None),
                 2, self.time_help, self.late_hint)
        self.recent, self.first_when = Text(), Text()
        self.recent_row = self.row(page, " ", texts(self.recent))
        self.first_row = self.row(page, " ", texts(self.first_when))
        for row in (self.recent_row, self.first_row):
            row.layout().setContentsMargins(0, 10, 0, 0)

    def _names_fold(self, page):
        rule, info = self.draft, self.example
        # A sheet that cannot be seen in the file now is still the answer.
        sheets = info["sheets"] + [rule.sheet] * bool(rule.sheet and rule.sheet not in info["sheets"])
        box = self.setting_fold(page, "names", self.keep_names, lambda: self.names_note)
        self.pattern = QLineEdit(rule.pattern)
        self.pattern.setAccessibleName(W.FILE_NAME)
        self.kind = Combo(KINDS, rule.kind, W.KIND)
        self.sheet = Combo(sheet_items(sheets), rule.sheet, W.SHEET)
        self.found = self.sized(QListWidget(), lines=5, more=42)
        self.found.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.found.setAccessibleName(W.MATCHES)
        self.found.setFocusPolicy(Qt.TabFocus)
        self.row(box, W.FILE_NAME, self.sized(self.pattern, most=480), 2, Text(W.FILE_NAME_HELP, "small", "sub"),
                 self.error_text("pattern"), label=PART_LABEL)
        stack(box, 10)
        self.row(box, W.KIND, line_of(self.kind, None), label=PART_LABEL)
        if sheets:
            stack(box, 10)
            self.row(box, W.SHEET, line_of(self.sheet, None), label=PART_LABEL)
        stack(box, 10)
        self.found_title = self.row(box, W.MATCHES, self.found, label=PART_LABEL).name
        self.kind.activated.connect(lambda _: self.kind_changed())
        self.sheet.activated.connect(lambda _: self.kind_changed())
        self.pattern.textChanged.connect(lambda _: self.list_matches())

    def _since_fold(self, page):
        rule = self.draft
        box = self.setting_fold(page, "since", self.keep_when)
        usual = Radio(W.INTERVAL_USUAL.format(hours=LATE_HOURS), not rule.hours)
        self.limited = Radio(W.INTERVAL_OWN, bool(rule.hours))
        self.hours = self.sized(QLineEdit(str(rule.hours or 24)), 64)
        self.hours.setAccessibleName(W.INTERVAL_NAME)
        group = QButtonGroup(self.body)
        group.addButton(usual)
        group.addButton(self.limited)
        self.usual = usual
        stack(box, usual, line_of(self.limited, self.hours, Text(W.INTERVAL_UNIT, single=True), None),
              self.error_text("since"), 4, Text(W.INTERVAL_HELP.format(hours=LATE_HOURS), "small", "sub"))
        self.limited.toggled.connect(lambda _: self.preview_when())
        self.hours.textChanged.connect(lambda _: self.preview_when())

    def _conditions_fold(self, page):
        rule, info = self.draft, self.example
        table = rule.kind != "file"
        self.vars, self.boxes = {}, {}
        box = self.setting_fold(page, "conditions", self.keep_conditions)

        def check(key, text, on):
            self.vars[key] = Check(text, on)
            return self.vars[key]

        def inset(*items):
            return stack(column(margins=(26, 0, 0, 6)), *items)

        def lines_box(key, name, values, lines):
            field = self.boxes[key] = QPlainTextEdit("\n".join(values))
            self.sized(field, lines=lines, more=22, most=480)
            field.setTabChangesFocus(True)
            field.setLineWrapMode(QPlainTextEdit.NoWrap)
            field.setAccessibleName(name)
            return inset(field, self.error_text(key))

        self.source = rule.source
        self.source_sheet = Combo(sheet_items([]), "", W.SOURCE_SHEET)
        self.lost_sheet = ""  # chosen, but not in the source file any more
        self.source_sheet.currentIndexChanged.connect(lambda _: self.show_lost_sheet())
        self.min_rows = self.sized(QLineEdit(str(rule.min_rows or info["rows"] or 1)), 90)
        self.min_rows.setAccessibleName(W.MIN_ROWS_NAME)
        stack(box, check("check_new", W.CHECK_NEW, rule.check_new),
              inset(check("allow_same", W.ALLOW_SAME, rule.allow_same)),
              check("check_nonempty", W.CHECK_EMPTY + (W.HEADER_ONLY if table else ""), rule.check_nonempty))
        if rule.opaque:
            stack(box, 8, Text(W.OPAQUE_CONDITIONS, ink="sub"))
        elif table:
            read = "" if info["rows"] is None else W.CHOSEN_ROWS.format(rows=info["rows"])
            self.source_label = Text("", "small", "sub")
            stack(box, 12, Text(W.TABLE_CONDITIONS, "strong"), 4,
                  line_of(check("min_rows", W.MIN_ROWS, bool(rule.min_rows)), self.min_rows,
                          (Text(W.MIN_ROWS_REST + read), 1)),
                  self.error_text("min_rows"),
                  check("columns", W.COLUMNS, bool(rule.columns)),
                  lines_box("columns", W.COLUMNS_NAME, rule.columns or [h for h in info["header"] if len(h) <= files.EXCEL_CELL_LIMIT], 4),
                  check("source", W.SOURCE, bool(rule.source)),
                  inset(4, line_of(on_click(Button(W.PICK_SOURCE), self.pick_source), self.source_sheet, None),
                        4, self.source_label, self.error_text("source")))
            self.source_sheet.hide()
            self.source_label.hide()
            if rule.source:
                self.show_source(rule.source_sheet)
        if not rule.opaque:
            bot_errors, own = engine.split_banned(rule.banned)
            stack(box, 12, Text(W.WORD_CONDITIONS, "strong"), 4,
                  check("words", W.WORDS, bool(rule.words)),
                  lines_box("words", W.WORDS_NAME, rule.words, 2),
                  check("banned", W.BANNED, bool(own)),
                  lines_box("banned", W.BANNED_NAME, own, 2),
                  check("bot_errors", W.BOT_ERRORS, bot_errors),
                  inset(Text(W.BOT_ERRORS_HELP.format(words=", ".join(DEFAULT_BANNED)), "small", "sub")))
        stack(box, 12, Text(W.PUSH_TITLE, "strong"), 4,
              check("push", W.PUSH, rule.push),
              inset(Text(W.PUSH_HELP, "small", "sub")))

    def kind_changed(self):
        if self.new_file:
            return
        try:
            self.keep_when()
            self.keep_conditions()
            self.keep_names()  # last: it changes the kind
        except Mistake as e:
            self.kind.choose(self.draft.kind)
            self.sheet.choose(self.draft.sheet)
            self.show_mistake(e)
            return
        self.load_example()

    def list_matches(self):
        now = self.clock.now()
        self.found.clear()
        reason, times = "", []
        try:
            matched = files.snapshot(self.draft.folder, self.pattern.text())
        except OSError:
            self.found_title.setText(W.NO_FOLDER)
            self.names_note = W.NO_FOLDER
        else:
            self.found_title.setText(W.MATCHES_COUNT.format(n=len(matched)))
            self.names_note = W.NAMES_NOTE.format(pattern=self.pattern.text().strip(), n=len(matched))
            if self.draft.sheet:
                self.names_note += W.SHEET_NOTE.format(sheet=self.draft.sheet)
            for name, (_, mtime) in sorted(matched.items(), key=lambda i: -i[1][1])[:200]:
                self.found.addItem(f"{when(datetime.fromtimestamp(mtime / 1e9), now)}    {name}")
            typed = replace(self.draft, pattern=self.pattern.text().strip())
            reason = flow.one_off_reason(self.store, typed, now, matched)
            times = summary.recent_times(typed, matched)
        self.folds["names"]()
        self._show_one_off(reason)
        self._show_recent(times, bool(reason))

    def _show_one_off(self, reason):
        self.one_off.show_text(f"{reason} {flow.ONE_OFF_ADVICE}" if reason else "", flow.ONE_OFF_TITLE + ".", W.OTHER_FILE)
        self.one_off.arrange(self.width())
        self.other_file.setVisible(not reason)
        [button] = self.next_buttons
        # The advice about a file that could not be read calls the button by its usual name.
        button.setText(W.CONTINUE if reason and not self.example["error"] else W.NEXT)
        button.set_kind("secondary" if reason else "primary")
        button.updateGeometry()

    def _show_recent(self, times, one_off):
        self.recent_row.setVisible(bool(times))
        self.recent_row.name.setText(summary.recent_title(times, one_off))
        self.recent.show_text(", ".join(f"{engine.date_text(moment)} {moment:%H:%M}" for moment in times)
                              + (W.ONCE if one_off and len(times) == 1 else ""))
        usual = "" if one_off else summary.usual_time(times)
        self.time_help.setText(W.TIME_HELP + (W.USUAL_TIME.format(time=usual) if usual else ""))

    def delete_rule(self):
        rule = self.store.rule(self.draft.id)
        if self.ask(W.DELETE_QUESTION.format(name=rule.name), W.DELETE_DETAIL, W.DELETE):
            self.store.delete_rule(rule.id, self.clock.now())
            self.cancel()

    def preview_when(self):
        self.errors["days"].show_text("")
        self.errors["since"].show_text("")
        try:
            self.keep_when()
        except Mistake as e:
            self.errors[e.part or "days"].show_text(str(e))
            self.first_row.hide()  # what they said was about another answer
            self.late_hint.show_text("")
            return
        name, deadline, note = summary.first_deadline(self.store, self.draft, self.clock.now())
        self.first_row.name.setText(name)
        self.first_when.setText(f"{deadline}. {note}" if note else deadline)
        self.first_row.show()
        self.late_hint.show_text(flow.late_hint(self.draft, self.example["modified"]))

    def pick_source(self):
        path, _ = QFileDialog.getOpenFileName(self, W.PICK_SOURCE, "", W.SOURCE_KINDS)
        if path:
            self.use_source(os.path.normpath(path))

    def use_source(self, path):
        self.source = path
        self.vars["source"].setChecked(True)
        self.errors["source"].show_text("")
        self.show_source(self.source_sheet.value())

    def show_source(self, sheet=""):
        self.source_label.show_text(self.source)
        self.source_sheet.show_items(sheet_items([]), "")
        self.source_sheet.hide()
        self.lost_sheet = ""
        if files.kind_of(self.source) == "excel":
            try:
                names = files.sheet_names(files.read_bytes(self.source)[0])
                if sheet and sheet not in names:  # still the answer, until the user gives another one
                    names.append(sheet)
                    self.lost_sheet = sheet
            except (files.Busy, files.Unreadable) as e:
                self.source_label.setText(f"{self.source} ({e})")
                names = [sheet] if sheet else []  # keep the answer although the file cannot be read now
            self.source_sheet.show_items(sheet_items(names), sheet)
            self.source_sheet.show()
            self.show_lost_sheet()

    def show_lost_sheet(self):
        """Say that the source has no such sheet, for as long as it is the chosen one."""
        if self.lost_sheet:
            lost = self.source_sheet.value() == self.lost_sheet
            self.source_label.setText(
                f"{self.source} ({W.MISSING_SHEET.format(name=self.lost_sheet)})" if lost else self.source)

    # Each keep_... stores the answers of one part in the draft of the form, or raises Mistake.

    def keep_names(self):
        self.draft = flow.with_names(self.draft, self.name.text(), self.pattern.text(), self.kind.value(),
                                     self.sheet.value())

    def keep_when(self):
        self.draft = flow.with_when(
            self.draft, [i for i, day in enumerate(self.days) if day.isChecked()],
            f"{self.hour.value()}:{self.minute.value()}",
            self.hours.text() if self.limited.isChecked() else None)

    def keep_conditions(self):
        texts = {key: box.toPlainText() for key, box in self.boxes.items()}
        self.draft = flow.with_conditions(
            self.draft, {key: box.isChecked() for key, box in self.vars.items()},
            {**texts, "min_rows": self.min_rows.text()}, self.source, self.source_sheet.value())

    def keep_push(self):
        self.draft = replace(self.draft, push=self.vars["push"].isChecked())

    def keep_all(self):
        self.keep_names()
        self.keep_when()
        self.keep_conditions()

    def keep_what_is_valid(self):
        for keep in (self.keep_when, self.keep_push, self.keep_conditions, self.keep_names):
            try:
                keep()
            except Mistake:
                pass

    def _wrong_field(self, part):
        """(key of the error text, control) for a mistake in this part."""
        if part == "names":
            return ("name", self.name) if not self.name.text().strip() else ("pattern", self.pattern)
        if part == "since":
            return "since", self.hours
        if part is None:
            return "days", self.days[0]
        for key, box in self.boxes.items():  # the order in which flow.with_conditions looks
            if self.vars[key].isChecked() and not box.toPlainText().strip():
                return key, box
        rows = self.min_rows.text().replace(",", "").strip()
        if "min_rows" in self.vars and self.vars["min_rows"].isChecked() and not (rows.isdecimal() and int(rows) > 0):
            return "min_rows", self.min_rows
        return "source", self.vars["source"]

    def show_mistake(self, mistake):
        key, field = self._wrong_field(mistake.part)
        if mistake.part and key != "name" and mistake.part not in self.unfolded:
            self.unfolded.add(mistake.part)
            self.folds[mistake.part]()
        for name, text in self.errors.items():
            text.show_text(str(mistake) if name == key else "")
        self._go_to(field)
        self.scroll.ensureWidgetVisible(self.errors[key], 0, 20)

    def show_unread(self, mistake):
        """The example could not be read, and the rule cannot do without. Another file may be the way out."""
        self.unread_text.show_text(str(mistake))
        self._go_to(self.one_off.button if self.other_file.isHidden() else self.other_file)
        self.scroll.ensureWidgetVisible(self.unread_text, 0, 20)

    def leave_setup(self):
        if self.new_file:
            return
        try:
            self.keep_all()
        except Mistake as e:
            self.show_mistake(e)
            return
        if self.reading or flow.needs_example(self.store, self.draft, self.unread):
            self.load_example(go_on=True)  # not read yet, or perhaps readable by now
        else:
            self.show_confirm()

    # --- a rule: confirm and save ------------------------------------------------------------------

    def show_confirm(self, warning=""):
        rule, now = self.draft, self.clock.now()
        self.clear("confirm", W.CONFIRM_TITLE)
        self.saving = self.trying = False
        self.already = engine.plan_save(self.store, rule, now)
        if warning:
            self.changed = self.band("bad_bg", " ", warning)
            self.changed.text.show_text(warning, "bad")
            self.changed.text.style_name = "strong"
        page = self.column
        self.links, self.starts = {}, []
        if self.already.deadline:
            self.ask_already_out()

        def add(name, value, link="", action=None):
            if link:
                button = self.links[name] = on_click(Button(link, "link"), action)
                button.setAccessibleName(f"{name} {link}")
                value = beside(value, button)
            self.row(page, name, value if not isinstance(value, QWidget) else texts(value))
            stack(page, 4)

        def change(field):
            return lambda: self.show_setup(field)
        add(W.NAME_ROW, Text(rule.name), W.CHANGE, change("name"))
        add(W.WHEN_ROW, Text(flow.when_text(rule)), W.CHANGE, change("days"))
        self.file_row(page, on_click(Button(W.CHANGE, "link"), change("pattern")))
        stack(page, 4)
        if rule.kind == "excel":
            add(W.SHEET, Text(sheet_text(rule.sheet)), W.CHANGE, change("sheet"))
        self.matches = texts()
        add(W.MATCHES_ROW, self.matches)
        self.show_matches()
        add(W.PROBLEM_ROW, Text(", ".join(flow.problem_texts(rule)) or W.NO_CONDITIONS), W.CHANGE, change("conditions"))
        if flow.lacks_table_conditions(rule):
            add(W.TABLE_ROW, Text(W.TABLE_OFF), W.SET_UP, change("min_rows"))
        if flow.one_off_reason(self.store, rule, now):
            add(W.WARNING_ROW, Text(f"{flow.ONE_OFF_TITLE}. " + flow.ONE_OFF_ADVICE.split("\n")[0], "strong", "unknown"))
        self.test_result, self.test_more = column(), column()
        add(W.TRY_ROW, self.test_result, W.TRY_AGAIN, self.try_now)
        self.row(page, "", self.test_more)

        self.auto_place = column()
        stack(page, 6, Line(), 10, self.auto_place)
        self.ask_auto()
        if not self.store.rules():
            stack(page, 12, Text(W.LIMITS_TITLE, "small", "sub"), Text(
                W.LIMITS.format(time=self.store.get("alive_time", "18:00")), "small", "sub"))
        self.ready()
        self.try_now()

    def file_row(self, page, link):
        """The file, its folder and the link, or the folder under them where it has no room between."""
        name, near, under = Text(self.draft.pattern), *(Text(self.draft.folder, "small", "sub") for _ in range(2))
        self.links[W.FILE_ROW] = link
        link.setAccessibleName(f"{W.FILE_ROW} {W.CHANGE}")

        def arrange(narrow):
            room = min(self.width() - 2 * EDGE - (0 if narrow else px(LABEL) + 12), px(VALUE))
            fits = sum(part.sizeHint().width() + 8 for part in (name, near, link)) <= room
            near.setVisible(fits)
            under.setVisible(not fits)
        self.row(page, W.FILE_ROW, beside(line_of(name, near), link), under)
        self.when_sized.append(arrange)

    def show_matches(self):
        """The files that this rule will take for the bot's results."""
        now = self.clock.now()
        try:
            lines, more = summary.newest(files.snapshot(self.draft.folder, self.draft.pattern), now)
        except OSError:
            lines, more = [W.NO_FOLDER], 0
        for line in lines or [W.NO_MATCHES]:
            self.matches.addWidget(Text(line))
        if more:
            self.matches.addWidget(Text(W.MATCHES_MORE.format(n=more), ink="sub"))

    def ask_auto(self):
        """The question about automatic checking, and the buttons that answer it."""
        empty(self.auto_place)
        if self.auto.on:
            self.auto_place.addWidget(Text(W.ALREADY_ON, "strong"))
            buttons = [(W.SAVE, lambda: self.save(False), "primary")]
        else:
            stack(self.auto_place, Text(flow.AUTO_QUESTION, "strong"), Text(flow.AUTO_MEANING))
            buttons = [(W.SAVE_ONLY, lambda: self.save(False), "secondary"),
                       (W.SAVE_AND_ON, lambda: self.save(True), "primary")]
        self.step_buttons(*buttons, back=self.show_setup)
        self._lock()

    def ask_already_out(self):
        plan, now = self.already, self.clock.now()
        this, after = plan.deadline, engine.next_deadline(plan.rule, plan.deadline)
        self.skip = Radio(W.FROM_NEXT.format(next=deadline_text(after, now), this=deadline_text(this, now)), True)
        self.starts = [self.skip, Radio(W.FROM_THIS.format(this=deadline_text(this, now)))]
        stack(self.column, Text(W.ALREADY_OUT, "strong"),
              Text(W.ALREADY_OUT_DETAIL.format(when=when(plan.modified, now), file=plan.file), ink="sub"), 4, *self.starts,
              10, Line(), 10)

    def try_now(self):
        rule, place = self.draft, self.test_result
        empty(place)
        empty(self.test_more)
        place.addWidget(Text(W.CHECKING, ink="sub"))
        self.trying = True
        self._lock()

        def then(verdict):
            if self.page != "confirm" or self.test_result is not place:
                return
            self.trying = False
            self._lock()
            empty(place)
            state, word = {"pass": ("normal", W.PASSED), "fail": (PROBLEM, W.FAILED)}.get(verdict.outcome, (UNKNOWN, UNKNOWN))
            picture, _, _, ink = LOOKS[state]
            place.addLayout(line_of((Icon(picture), 0, Qt.AlignTop), (Text(word, "strong", ink, single=True), 0, Qt.AlignTop),
                                    Text(verdict.reason), gap=6))
            if verdict.checked:
                self.test_more.addWidget(Text(W.CONDITIONS + ": " + ", ".join(verdict.checked), "small", "sub"))
            self.test_more.addWidget(Text(W.TRY_HELP, "small", "sub"))
        self.in_background(lambda: engine.test_example(rule), then)

    def _lock(self):
        """While the rule is saved nothing else can be pressed; the choices stay as they were when it began."""
        for name, link in self.links.items():
            link.setEnabled(not self.saving and not (name == W.TRY_ROW and self.trying))
        for control in (*self.starts, *controls(self.foot_line)):
            control.setEnabled(not self.saving)

    def save(self, then_turn_on):
        if self.saving:
            return
        rule, now = self.draft, self.clock.now()
        asked = self.already.deadline
        if engine.plan_save(self.store, rule, now).deadline != asked:  # changed while this page was open
            self.show_confirm(W.CHANGED)
            return
        skip = asked if asked and self.skip.isChecked() else None
        pressed = self.next_buttons.index(self.focusWidget()) if self.focusWidget() in self.next_buttons else None
        self.saving = True
        self._lock()

        def then(rule_id):
            self.saving, self.draft = False, None
            self.notice = W.SAVED.format(name=rule.name)
            self._choose_by_user(rule_id)
            self.show_list()
            if then_turn_on:
                self.turn_on()

        def failed():
            self.saving = False
            self._lock()
            if pressed is not None and pressed < len(self.next_buttons):
                self.next_buttons[pressed].setFocus(Qt.TabFocusReason)
        self.in_background(lambda: flow.save(self.data_dir, rule, now, skip), then, failed)

    # --- the list --------------------------------------------------------------------------------

    def show_list(self, first=False):
        """Go to the list. first: the window opens."""
        self._open("list")
        self.listing.outer.verticalScrollBar().setValue(0)
        self.fill_list(opened=True)
        where = self.listing if first else self.listing.table if self.items else self.listing.pick
        where.setFocus(Qt.OtherFocusReason)

    def fill_list(self, opened=False):
        """Bring the list up to date. The chosen rule, the keyboard and the place in the table stay."""
        now, listing = self.clock.now(), self.listing
        items = summary.in_order([
            (rule, flow.rule_status(self.store, rule, now, self.auto.on), flow.next_due(self.store, rule, now))
            for rule in self.store.rules()])
        self.items = {rule.id: (rule, status, due) for rule, status, due in items}
        groups = {rule.id: summary.group(status) for rule, status, _ in items}
        if self.auto.switching:
            state = "on" if self.auto.on else "off"
        else:
            state = self.auto.state()
        last = self.store.get("last_check")
        title = summary.headline([status for _, status, _ in items], state, last and datetime.fromisoformat(last),
                                 min((due for *_, due in items), default=None), now)
        self._choose([i for i, group in groups.items() if group in ("look", *summary.ASKING)])
        look = {i for i, group in groups.items() if group == "look"}
        if (self.away or not self.isActiveWindow()) and self.looking is not None and self.chosen in look - self.looking:
            self.looked = False  # the user chose it, but did not see this come
        self.away = False
        self.unseen = (self.unseen | look - (look if self.looking is None else self.looking)) & look
        self.looking = look
        self.look_at = [i for i in groups if i in look] or [i for i, group in groups.items() if group in summary.ASKING]

        for button in (self.add_button, self.check_button):
            button.setVisible(bool(items))
        listing.title.title.setText(title[0])
        listing.title.detail.setText(title[1])
        off, stalled = state == "off", state == "stalled"
        listing.state.fill = "bad_bg" if stalled else "soft"
        listing.state.show_text(
            "" if not items else W.OFF_DETAIL if off else W.STALLED_DETAIL if stalled else "",
            (W.STALLED_TITLE if stalled else W.OFF_TITLE) + ".", W.TURN_ON_AGAIN if stalled else W.TURN_ON,
            mark="bad" if stalled else "text")
        listing.notices.show_text(W.NOTICES_OFF if self.notices_off and items and not off else "", button=W.OPEN_NOTICES)
        listing.saved.show_text(self.notice if items else "")
        self.quiet = off or stalled  # what is new is then the least that is wrong
        self._show_chosen([self._row(*item) for item in items])
        self.show_auto()
        if title[0] != self.said:
            if not opened:
                announce(listing.title.title, ". ".join(filter(None, title)))
            self.said = title[0]
        self.refresh_timer.start(3_000 if self.auto.state() == "starting" else REFRESH_MS)

    def _row(self, rule, status, due):
        now = self.clock.now()
        kind = summary.group(status)
        picture, style, ink, _ = LOOKS[status.state if kind == "look" else kind]
        result, whole = summary.result_texts(rule, status, due, now, self.auto.on)
        when_ = summary.day_when(due, now) if self.auto.on else W.NONE
        word = status.word + (W.MARKED if status.false_alarm else "")
        return Row(rule.id, picture, style, ink, rule.name, result, when_, word,
                   f"{rule.name}, {word}, {whole}, {W.NEXT_DEADLINE} {when_}")

    def _choose(self, asking):
        """Which rule is under the table. asking: those that ask for a look, from the top."""
        if self.chosen not in self.items or not self.by_user and self.chosen not in asking:
            self.chosen, self.by_user, self.looked = asking[0] if asking else None, False, False

    def _choose_by_user(self, rule_id):
        self.chosen, self.by_user, self.looked = rule_id, True, True

    def _looking_at_it(self, action):
        def act(*target):
            self._choose_by_user(self.chosen)
            self._show_chosen()
            action(*target)
        return act

    def _pin(self):
        """The user is about to do something with this rule, but may not have noticed what the list chose."""
        self.by_user = self.chosen is not None

    def _show_chosen(self, rows=None):
        """The table with the chosen rule, the part under it, and the band for those that were not looked at yet."""
        listing, pane = self.listing, self.listing.pane
        focus = self.focusWidget()
        target = focus.target if focus in pane.aimed else None
        if self.looked:  # else the list went there by itself, perhaps unnoticed
            self.unseen.discard(self.chosen)
        new = [i for i in self.items if i in self.unseen] if not self.quiet else []
        names = "" if not new else self.items[new[0]][0].name
        if len(new) > 1:
            names = W.AND_MORE.format(name=names, n=len(new) - 1)
        text = W.NEW_LOOK.format(names=names) if new else ""
        listing.has_new = bool(new)
        listing.new.text.style_name = "strong"
        listing.new.show_text(text, button=W.SHOW, ink="bad")
        listing.title.show_new.setText(W.SHOW_NEW.format(n=len(new)))
        if self.chosen is None:
            pane.hide()
            for button in pane.aimed:
                button.target = None
        else:
            self._show_pane(*self.items[self.chosen])
            pane.show()
        listing.take(rows if rows is not None else listing.table.model().rows, self.chosen)
        if set(new) - self.told:
            announce(listing.table, text)
        self.told = set(new)
        if focus and focus is not listing and listing.isAncestorOf(focus) and (
                not focus.isVisibleTo(self) or focus in pane.aimed and focus.target[:1] != target[:1]):
            self._focus_rule()  # never on a button for another rule or result than a moment ago

    def _show_pane(self, rule, status, due):
        pane, kind = self.listing.pane, summary.group(status)
        *_, ink = LOOKS[status.state if kind == "look" else kind]
        pane.name.show_text(rule.name, word=status.word + (W.MARKED if status.false_alarm else ""), mark=ink)
        result = status.reason
        if status.other_kind:
            result = W.OTHER_KIND_FILE.format(file=status.other_kind) + "\n" + result
        facts = [(W.RESULT, result, "text", False), (W.TO_DO, "" if status.to_do == W.NONE else status.to_do, "text", False),
                 (W.CONDITIONS, status.checked, "sub", False), (W.NOTE, status.note, "text", False),
                 (W.NOW, status.waiting, "text", False),
                 (W.NEXT_DEADLINE, summary.day_when(due, self.clock.now()) if self.auto.on else status.next_check, "text", self.auto.on),
                 (W.LAST_CHECK, status.last_check, "sub", False), (W.PUSH_TITLE, W.PUSH_RESULT if rule.push else "", "sub", False)]
        pane.facts.show_facts([fact for fact in facts if fact[1]])
        for button, text in ((pane.folder, W.OPEN_FOLDER), (pane.edit, W.EDIT), (pane.mark, W.UNMARK if status.false_alarm else W.MARK)):
            button.setText(text)
            button.setAccessibleName(f"{rule.name} {text}")
        pane.folder.target = pane.edit.target = (rule.id,)
        pane.mark.target = (status.result_id, status.false_alarm)
        pane.view.setAccessibleName(f"{rule.name} {W.RESULT}")
        pane.mark.setVisible(status.state == PROBLEM and status.phase != flow.EARLY)
        pane.show_step(len(self.look_at), self.look_at.index(rule.id) + 1 if rule.id in self.look_at else None,
                       summary.group(self.items[self.look_at[0]][1]) == "look" if self.look_at else True)

    def _focus_rule(self):
        """The keyboard goes to the chosen rule: in the table or, where that may be out of sight, to its name."""
        listing = self.listing
        if not self.items:
            listing.pick.setFocus(Qt.OtherFocusReason)
        elif listing.one and self.chosen is not None:
            listing.pane.name.setFocus(Qt.OtherFocusReason)
            listing.show_pane()
        else:
            listing.table.setFocus(Qt.OtherFocusReason)

    def pick(self, rule_id, jump=True):
        """The user chooses a rule. jump: not with the keys of the table, which stay with its row."""
        if rule_id != self.chosen:
            self.listing.pane.view.verticalScrollBar().setValue(0)
        self._choose_by_user(rule_id)
        self._show_chosen()
        if jump:
            self.listing.table.scrollTo(self.listing.table.currentIndex())
            self.listing.show_pane()
        else:
            self.listing.show_row()

    def show_next(self):
        now = self.look_at.index(self.chosen) if self.chosen in self.look_at else -1
        self.pick(self.look_at[(now + 1) % len(self.look_at)])

    def show_new(self):
        self.pick(next(i for i in self.items if i in self.unseen))
        self._focus_rule()

    @staticmethod
    def _choosing():
        return bool(QApplication.activePopupWidget() or QApplication.mouseButtons() or QApplication.activeModalWidget())

    def _refresh(self):
        self.update_page(drop_notice=not self.keep_notice)

    def update_page(self, drop_notice=False):
        """Something may have changed that is not the user's doing. Nothing moves while they are choosing something, and
        nothing happens while the window is minimized: event does this when it comes back."""
        if self.isMinimized():
            return
        if self.page == "settings":
            self._show_notices()
            self.show_auto()
            self.refresh_timer.start(REFRESH_MS)
        if self.page != "list":
            return
        if self._choosing():
            self.keep_notice = self.keep_notice or not drop_notice
            self.refresh_timer.start(1_000)
            return
        self.keep_notice = False
        if drop_notice:
            self.notice = ""
        self.fill_list()

    def open_folder(self, folder):
        if not os.path.isdir(folder):
            raise OSError(f"{W.NO_FOLDER} {folder}")
        os.startfile(os.path.join(folder, ""), "explore")  # else Windows may take it for a program of the same name

    def open_notices(self):
        os.startfile(NOTICE_SETTINGS)

    def edit(self, rule):
        self.draft, self.notice, self.doubt = rule, "", ""
        self.unfolded = set()
        self.load_example()

    def false_alarm(self, result_id, was):
        self.store.toggle_false_alarm(result_id, self.clock.now(), was)
        self.fill_list()

    def check_now(self):
        if self.checking:  # the button keeps the keyboard meanwhile
            return
        self._show_checking(True)

        def work():
            store = Store(self.data_dir)
            try:
                engine.run_check(store, self.clock)
            finally:
                store.close()

        def finished(_=None):
            self._show_checking(False)
            self.update_page()
        self.in_background(work, finished, finished)

    def _show_checking(self, on):
        self.checking = self.check_button.busy = on
        self.check_button.setText(W.CHECKING if on else W.CHECK_NOW)
        self.check_button.updateGeometry()
        self.check_button.update()

    # --- settings -------------------------------------------------------------------------------------

    def show_settings(self):
        self.notice = ""
        self.clear("settings", W.SETTINGS)
        page, alive_time = self.column, self.store.get("alive_time", "18:00")
        self.theme_choices = {}
        for name, text in ((theme.LIGHT, W.LIGHT), (theme.DARK, W.DARK)):
            choice = self.theme_choices[name] = Radio(text, theme.current() == name)
            choice.toggled.connect(lambda on, name=name: on and self.use_theme(name))
        self.theme_note = Text(style="small", ink="sub")
        self.row(page, W.THEMES, line_of(*self.theme_choices.values(), None, gap=20), self.theme_note)
        stack(page, 10, Line(), 10)
        self.alive = Combo([f"{h:02}:{m:02}" for h in range(24) for m in (0, 30)], alive_time, W.ALIVE_TIME)
        self.alive.activated.connect(lambda _: self.store.set("alive_time", self.alive.value()))
        self.row(page, W.ALIVE, line_of(Text(W.EVERY_DAY, single=True), self.alive, None), 2, Text(W.LIMIT_SILENT, "small", "sub"))
        stack(page, 10)
        self.notices_text = Text(style="strong", ink="unknown")
        self.row(page, W.NOTICES, self.notices_text, line_of(on_click(Button(W.OPEN_NOTICES), self.open_notices), None), 2,
                 Text(W.LIMIT_QUIET, "small", "sub"))
        stack(page, 10)
        self.row(page, W.CHECKING_ROW, texts(Text(W.LIMIT_OFF), Text(W.SHORTCUT_HELP)))
        stack(page, 10, Line(), 10)
        self.row(page, W.LICENSE_ROW, beside(Text(W.QT), on_click(
            Button(W.LICENSES, "link"), lambda: self.open_folder(windows_licenses()))))
        self._show_theme()
        self._show_notices()
        self.ready()
        self.refresh_timer.start(REFRESH_MS)

    def _show_theme(self):
        for choice in self.theme_choices.values():
            choice.setEnabled(not theme.contrast())
        self.theme_note.show_text(W.CONTRAST if theme.contrast() else "")

    def _show_notices(self):
        self.notices_text.show_text(W.NOTICES_OFF if self.notices_off and self.auto.on else "")

    # --- automatic checking --------------------------------------------------------------------------

    def show_auto(self):
        """The state of automatic checking and the last check, at the bottom."""
        state, last = self.auto.state(), self.store.get("last_check")
        self.auto_hint.show_text({
            "switching": W.AUTO_SWITCHING, "off": "", "stalled": W.AUTO_STALLED,
            "starting": W.AUTO_STARTING, "on": W.AUTO_ON}[state], "bad" if state == "stalled" else "sub")
        self.switch.setVisible(self.auto.on or bool(self.store.rules()))
        self.switch.setEnabled(state != "switching")
        if state != "switching":
            self.switch.set_on(self.auto.on)
        self.last_when = last and summary.day_when(datetime.fromisoformat(last), self.clock.now())
        self._fit_status()

    def _fit_status(self):
        """What there is no room for is left out: first the hint, then the words before the last check."""
        last = W.LAST.format(when=self.last_when) if self.last_when else W.NEVER
        room = self.width() - 32 - (0 if self.switch.isHidden() else self.switch.sizeHint().width() + 16)
        self.last_check.show_text(last if width_of(last, "small") <= room or not self.last_when else self.last_when)
        hint = self.auto_hint.sizeHint().width() + 16
        self.auto_hint.setVisible(bool(self.auto_hint.text()) and width_of(last, "small") + hint <= room)

    def _switched(self):
        self.turn_off() if self.auto.on else self.turn_on()

    def turn_on(self):
        self._switch(self.auto.turn_on)

    def _shortcut_made(self, made):
        if made:
            self.notice = f"{self.notice} {W.SHORTCUT_ADDED}".strip()
            self.update_page()

    def turn_off(self):
        self.notice = ""
        self._switch(self.auto.turn_off)

    def _switch(self, work):
        self.auto.begin()
        self._auto_changed()

        def finished(on=None):
            self.auto.finish(on)
            self._auto_changed()
            self._shortcut_made(on and self.auto.shortcut_added)
        self.in_background(work, finished, finished)

    def _auto_changed(self):
        self.show_auto()
        if self.page == "confirm":
            self.ask_auto()
            self.join_tabs()
        else:
            self.update_page()


def windows_licenses():
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.join(windows.APP_DIR, "..")
    return os.path.join(os.path.normpath(base), "licenses")


def run(data_dir, task_name, task_args, shortcut=None):
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    window = App(data_dir, task_name, task_args, shortcut=shortcut)
    sys.excepthook = window.report
    window.show()
    app.exec()
