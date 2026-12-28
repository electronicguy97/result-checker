"""The single window: pick a file, say when it is due, confirm, then watch the list."""

import os
import sys
import threading
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QFileDialog, QGridLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QScrollArea, QScrollBar,
                               QVBoxLayout, QWidget)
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
from widgets import (Button, Check, Combo, Day, FocusRing, FoldRow, Icon, Line, Panel, Radio, ResultRow, Switch, Text,
                     ThemeChoice)

NAME = "결과 확인 도구"
LOOKS = {NORMAL: ("state-normal", "ok", None), PROBLEM: ("state-problem", "bad", "bad_bg"),
         UNKNOWN: ("state-unknown", "unknown", "unknown_bg"), None: ("state-waiting", "sub", None)}
LOOK_AT_IT = "state-unknown"
EARLY_LOOK = ("state-early", "unknown", "unknown_bg")
KINDS = {"file": "일반 파일", "csv": "CSV", "excel": "엑셀"}
FIRST_SHEET = "(첫 번째 시트)"
NOTHING_READ = {"error": "", "sheets": [], "header": [], "rows": None, "opaque": False, "modified": None}  # of an example
STEPS = [W.STEP_FILE, W.STEP_WHEN, W.STEP_SAVE]
REFRESH_MS, WATCH_MS = 30_000, 5_000
WIDE, NARROW, WIDEST = 860, 720, 1000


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
            layout.addLayout(item, 1)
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


def empty(layout):
    while item := layout.takeAt(0):
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            empty(item.layout())


def on_click(button, action):
    button.clicked.connect(lambda *_: action())
    return button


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
        theme.use(self.store.get("theme", theme.LIGHT))
        self.mail = _Mail()
        self.checking = False
        self.auto = flow.AutoCheck(self.store, task_name, task_args, clock, shortcut)
        self.draft = self.example = None
        self.reading = None  # stands for the reading of the example until step 2 shows what was read
        self.new_file = False  # whether that is another file than the one of step 2
        self.unread = False  # whether the example could not be read the last time
        self.unfolded, self.opened = set(), set()
        self.doubt = ""  # why the user should look at the name condition first
        self.folds, self.when_narrow = {}, []
        self.notice, self.page = "", ""
        self.notices_off = self.asking = False  # whether Windows hides our notifications, and whether we are asking
        self.shown = None

        self.setWindowTitle(f"{NAME} {W.VERSION}")
        self.setWindowIcon(QIcon(windows.ICON))
        room = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(NARROW, room.width()), min(489, room.height() - 40))
        self.resize(min(960, room.width()), min(689, room.height() - 40))
        self.move(room.center() - self.rect().center())
        self._frame()

        self.refresh_timer = QTimer(self, singleShot=True, timeout=self._refresh)
        self.watch_timer = QTimer(self, interval=WATCH_MS, timeout=self._watch_auto)
        self.watch_timer.start()
        QApplication.instance().focusChanged.connect(self._focus_moved)
        self.show_home()
        if self.auto.on and shortcut:  # switched on by a version that made no shortcut
            self.in_background(self.auto.add_shortcut, self._shortcut_made)

    # --- the frame of every page --------------------------------------------

    def _frame(self):
        self.head = QWidget()
        self.themes = QWidget()
        self.themes.setAccessibleName(W.THEMES)
        choices = line_of(gap=2, parent=self.themes)
        self.theme_choices = {}
        for name, text in ((theme.LIGHT, W.LIGHT), (theme.DARK, W.DARK)):
            choice = ThemeChoice(text)
            choice.setChecked(theme.current() == name)
            choice.toggled.connect(lambda on, name=name: on and self.use_theme(name))
            choices.addWidget(choice)
            self.theme_choices[name] = choice
        self.auto_hint = Text("", "small", "sub", single=True)
        self.switch = on_click(Switch(), self._switched)
        self.head_line = line_of(gap=0, parent=self.head)
        self.head_line.addWidget(Text(NAME, "strong", single=True))
        self.head_line.addSpacing(20)
        self.head_line.addWidget(self.themes)
        self.head_line.addStretch(1)
        self.head_line.addWidget(self.auto_hint)
        self.head_line.addSpacing(12)
        self.head_line.addWidget(self.switch)
        self.head.setFixedHeight(60)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        # A bar of its own in the page margin, so the text does not move when it appears.
        self.bar, inner = QScrollBar(Qt.Vertical, self), self.scroll.verticalScrollBar()
        self.bar.hide()
        inner.rangeChanged.connect(self._range_changed)
        inner.valueChanged.connect(self.bar.setValue)
        self.bar.valueChanged.connect(inner.setValue)

        self.foot = QWidget()
        self.foot.setFixedHeight(69)
        self.foot_line = line_of(gap=8, parent=self.foot)
        self.foot_top = Line()
        stack(column(self), self.head, Line())
        self.layout().addWidget(self.scroll, 1)
        stack(self.layout(), self.foot_top, self.foot)
        self.ring = FocusRing()
        self.ring.setParent(self)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), theme.color("bg"))

    def _range_changed(self, low, high):
        inner = self.scroll.verticalScrollBar()
        self.bar.setRange(low, high)
        self.bar.setPageStep(inner.pageStep())
        self.bar.setSingleStep(inner.singleStep())
        self.bar.setValue(inner.value())
        self.bar.setVisible(high > low)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        """Margins, and one column instead of two in a narrow window."""
        side = 40 if self.width() >= WIDE else 24
        self.head_line.setContentsMargins(side, 0, side, 0)
        self.head_line.itemAt(1).spacerItem().changeSize(20 if side == 40 else 12, 0)
        self.head_line.invalidate()
        self.foot_line.setContentsMargins(side, 0, side, 0)
        body = max(side, (self.width() - WIDEST) // 2)
        self.column.setContentsMargins(body, 32, body, 32)
        for arrange in self.when_narrow:
            arrange(side == 24)
        self.layout().activate()
        self.bar.setGeometry(self.width() - 14, self.scroll.y() + 2, 12, self.scroll.height() - 4)
        self.bar.raise_()

    def two_columns(self, left, right, right_width, gap):
        """right goes under left in a narrow window."""
        both = QBoxLayout(QBoxLayout.LeftToRight)
        both.addWidget(left, 1)
        both.addWidget(right)

        def arrange(narrow):
            both.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
            both.setSpacing(28 if narrow else gap)
            right.setMinimumWidth(0 if narrow else right_width)
            right.setMaximumWidth(16777215 if narrow else right_width)
        self.when_narrow.append(arrange)
        return both

    def clear(self, page):
        self.refresh_timer.stop()
        self.ring.follow(None, self)
        self.ring.setParent(self)
        self.page, self.folds, self.when_narrow = page, {}, []
        self.body = QWidget()
        self.body.setObjectName("body")
        self.column = column(self.body)
        empty(self.foot_line)
        self.next_buttons = []
        steps = page in ("setup", "confirm")
        self.foot.setVisible(steps)
        self.foot_top.setVisible(steps)
        self.show_auto()

    def ready(self, top=0, keep_focus=""):
        """Show the page that was just built."""
        self.column.addStretch(1)
        old = self.scroll.takeWidget()
        self.scroll.setWidget(self.body)
        self.body.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        if old:
            old.deleteLater()
        self._fit()
        self.body.layout().activate()
        self.scroll.verticalScrollBar().setValue(top)
        target = keep_focus and self.body.findChild(QWidget, keep_focus)
        (target or self.body).setFocus(Qt.TabFocusReason if target else Qt.OtherFocusReason)

    def _focus_moved(self, _, now):
        host = next((h for h in (self.body, self.head, self.foot) if now and now is not h and h.isAncestorOf(now)), None)
        if host is None:
            self.ring.follow(None, self)
            return
        self.ring.follow(now, host)
        if host is self.body:
            self.scroll.ensureWidgetVisible(now, 0, 40)

    def use_theme(self, name):
        self.store.set("theme", name)
        theme.use(name)

    # --- plumbing ---------------------------------------------------------------

    def report(self, _, error, trace=None):
        """Whatever goes wrong is said, never swallowed. Also installed as sys.excepthook."""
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
            if self.page == "list" and not self._choosing():  # else the next refresh shows it
                self.show_list()

    # --- small parts --------------------------------------------------------------

    def back_to(self, text, action):
        return line_of(on_click(Button(text, "quiet", "back"), action), None)

    def panel(self, fill="soft", *items, margins=(22, 20, 22, 20), **look):
        panel = Panel(fill, **look)
        stack(column(panel, margins), *items)
        return panel

    def band(self, title, detail, button, action, stalled=False):
        ink, sub = ("text", "text") if stalled else ("on_band", "on_band_sub")
        words = stack(column(), Text(title, "section", "bad" if stalled else ink), Text(detail, "body", sub))
        band = Panel("bad_bg" if stalled else "band", line=None if stalled else "band_line")
        line_of(words, on_click(Button(button, "primary" if stalled else "band"), action),
                gap=20, parent=band, margins=(24, 20, 24, 20))
        return band

    def fold(self, key, title, note, line=True):
        """A part that stays closed until it is asked for. Returns (what to put on the page, the column inside)."""
        row, place, inside = FoldRow(title, line), QWidget(), QWidget()
        row.setObjectName("fold-" + key)
        content = column(inside, (28, 4, 0, 20))
        stack(column(place), row, inside)

        def show():
            opened = key in self.unfolded
            row.show_state(opened, note())
            inside.setVisible(opened)

        def toggle():
            self.unfolded ^= {key}
            show()
        on_click(row, toggle)
        self.folds[key] = show  # the page calls it once everything the note needs is there
        return place, content

    def setting_fold(self, part, keep, note=None):
        def text():
            try:
                keep()
            except Mistake as e:
                return str(e)
            return note() if note else flow.folded_summary(part, self.draft)
        return self.fold(part, flow.FOLDED[part][0], text)

    # --- step 1: pick a file ----------------------------------------------------------

    def has_list(self):
        # With automatic checking on, the list must stay reachable even without rules.
        return bool(self.store.rules()) or self.auto.on

    def show_home(self):
        self.show_list() if self.has_list() else self.show_first()

    def show_first(self):
        self.clear("first")
        if self.has_list():
            stack(self.column, self.back_to(W.TO_LIST, self.cancel), 12)
        left = QWidget()
        title = Text(W.HERO, "hero")

        def fit_title(narrow):
            title.style_name = "title" if narrow else "hero"
            title.updateGeometry()
        self.when_narrow.append(fit_title)
        words = column(left)
        words.addStretch(1)
        stack(words, title, 16, Text(W.HERO_DETAIL, "lead", "sub"),
              28, line_of(on_click(Button(W.PICK_FILE, "primary", size="big"), self.pick_example), None), 12,
              Text(W.READ_ONLY, "small", "sub"))
        words.addStretch(1)

        toast = Panel("toast", 10, shadow=True)
        line_of((Icon("state-problem"), 0, Qt.AlignTop), stack(
            column(), Text(W.DEMO_TOAST, "strong"), Text(W.DEMO_REASON, "small", "sub")),
            gap=12, parent=toast, margins=(24, 20, 24, 20))
        demo = self.panel(
            "soft", Text(W.DEMO, "small", "sub"), 12, Text(W.DEMO_WHEN, bold=W.DEMO_RULE), 12,
            line_of(Icon("folder"), (Text(W.DEMO_FOLDER), 1), gap=12), 4, toast, margins=(24, 24, 24, 24), radius=18)
        stack(self.column, self.two_columns(left, demo, 372, 40), 40, Line(), 20)

        kinds = []
        for name, lines, ink in (
                (*W.GOOD_FILES, "ok"), (*W.WRONG_FILES, "bad")):
            kind = stack(column(), Text(name, "strong", ink))
            for file, why in lines:
                stack(kind, 8, line_of(Icon("file"), (Text(file), 1), Text(why, "small", "sub", single=True), gap=8))
            kinds.append(kind)
        self.column.addLayout(line_of(*kinds, gap=28))
        self.ready()

    def pick_example(self):
        path, _ = QFileDialog.getOpenFileName(self, W.PICK_FILE)
        if path:
            self.use_example(os.path.normpath(path))

    def use_example(self, path):
        if self.page == "setup":
            self.keep_what_is_valid()
        if self.draft is None:
            self.unfolded = set()
        self.draft = flow.new_draft(path, self.draft)
        self.doubt = flow.name_doubt(self.draft)
        if self.doubt:
            self.unfolded.add("names")
        self.load_example()

    def load_example(self, same_file=False, go_on=False):
        """Read the example file, then show step 2. If it is the file of the step 2 that is shown, all answers given
        meanwhile stay. go_on: leave step 2 at once, unless there were any."""
        rule, page = self.draft, self.page
        self.reading, self.new_file = reading, _ = object(), not same_file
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
            self.unsetCursor()
            if self.reading is not reading or self.draft is None or page == "setup" != self.page:  # left while reading
                return
            if same_file:
                try:
                    self.keep_all()
                except Mistake as e:  # half typed; "next" reads again
                    self.show_mistake(e)
                    return
            elif page == "setup":
                self.keep_what_is_valid()
            changed = self.draft != rule
            self.reading, self.new_file, self.example, self.unread = None, False, info, bool(info["error"])
            if not info["error"]:
                self.draft.opaque = info["opaque"]
            self.show_setup()
            if go_on and flow.needs_example(self.store, self.draft, self.unread):
                self.show_mistake(flow.unread_example(self.draft, info["error"]))
            elif go_on and not changed:
                self.show_confirm()

        def failed():
            if page == "setup" and not same_file:  # what is shown belongs to the file before
                then({**NOTHING_READ, "error": W.NOT_READ})
            elif self.reading is reading:
                self.reading, self.unread = None, True  # "next" goes on without it, unless flow.needs_example
        self.in_background(work, then, failed)

    # --- step frame ---------------------------------------------------------------------

    def step(self, page, number, question):
        self.clear(page)
        trail = line_of(gap=8)
        for i, name in enumerate(STEPS, 1):
            if i > 1:
                trail.addWidget(Icon("chevron-right"))
            now = i == number
            trail.addWidget(Text(f"{i} {name}", "state" if now else "small", "text" if now else "sub", single=True))
        trail.addStretch(1)
        stack(self.column, trail, 8, Text(question, "title"), 20)

    def step_buttons(self, *buttons, back=None):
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
        self.draft = None
        self.show_home()

    # --- step 2: when is it due ---------------------------------------------------------------

    def show_setup(self, go_to=None):
        """go_to is the part to open: a key of flow.FOLDED."""
        rule = self.draft
        self.step("setup", 2, W.EDIT_TITLE if rule.id else W.SETUP_TITLE)
        self.step_buttons((W.NEXT, self.leave_setup, "primary"), back=None if rule.id else self.back_to_first)
        self.errors = {}
        if go_to:
            self.unfolded.add(go_to)

        self.one_off = Panel("unknown_bg")
        self.one_off_text = Text("")
        line_of(Icon("state-unknown", 32), stack(
            column(), Text(flow.ONE_OFF_TITLE, "section"), self.one_off_text), on_click(
                Button(W.OTHER_FILE, "primary"), self.pick_example),
            gap=16, parent=self.one_off, margins=(22, 20, 22, 20))
        self.one_off_gap = QWidget()
        self.one_off_gap.setFixedHeight(28)
        stack(self.column, self.one_off, self.one_off_gap)

        left = QWidget()
        inside = column(left)
        if self.doubt:
            stack(inside, Text(W.NAME_CHECK, "section", "unknown"), 4, Text(W.NAME_DOUBTS[self.doubt]), 12)
            self._names_fold(inside)
            stack(inside, 16)
        self._when_part(inside)
        stack(inside, 28, Text(W.MORE, "small", "sub"), 12)
        if not self.doubt:
            self._names_fold(inside)
        self._conditions_fold(inside)
        self._since_fold(inside)
        inside.addStretch(1)
        self.column.addLayout(self.two_columns(left, self._file_side(), 332, 40))

        self.list_matches()
        self.preview_when()
        for show in self.folds.values():
            show()
        self.ready()
        if go_to:
            self._go_to({"names": self.name, "conditions": self.vars["check_new"]}[go_to])

    def back_to_first(self):
        self.keep_what_is_valid()
        self.show_first()

    def _go_to(self, field):
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # a part may just have opened
        field.setFocus(Qt.TabFocusReason)
        self.scroll.ensureWidgetVisible(field, 0, 80)

    def error_text(self, key):
        """The place under a field that says what is wrong with it."""
        text = self.errors[key] = Text("", ink="bad")
        text.hide()
        return text

    def _file_side(self):
        rule, info = self.draft, self.example
        ink = "sub"
        if info["error"]:
            read, ink = info["error"], "bad"
        elif info["opaque"]:
            read = W.OPAQUE_FILE
        elif info["rows"] is None:
            read = W.TEXT_FILE
        else:
            read = W.TABLE_FILE.format(rows=info["rows"], columns=", ".join(info["header"]) or W.NONE)
        self.other_file = on_click(Button(W.OTHER_FILE, "link"), self.pick_example)
        self.recent_box, self.recent_title, self.recent = QWidget(), Text("", "strong"), column()
        stack(column(self.recent_box), 16, Line(), 16, self.recent_title, self.recent)
        self.first_name, self.first_when = Text("", "strong"), Text("")
        self.first_note = Text("", "small", "sub")
        self.side = QWidget()
        panel = self.panel(
            "soft", Text(W.CHOSEN, "small", "sub"), Text(os.path.basename(rule.example), "section"),
            Text(rule.folder, "small", "sub"), 4, Text(read, "small", ink), 4, line_of(self.other_file, None),
            self.recent_box, 16, Line(), 16, self.first_name, self.first_when, self.first_note)
        outer = stack(column(self.side), panel)
        outer.addStretch(1)
        return self.side

    def _when_part(self, box):
        rule = self.draft
        self.days = [Day(name) for name in engine.DAY_NAMES]

        def choose(days):
            for i, day in enumerate(self.days):
                day.setChecked(i in days)
            self.preview_when()
        links = [on_click(Button(text, "link", size="small"), lambda days=days: choose(days))
                 for text, days in ((W.EVERY_DAY, range(7)), (W.WEEKDAYS, range(5)))]
        for i, day in enumerate(self.days):
            day.setChecked(i in rule.days)
            on_click(day, self.preview_when)
        hour, minute = rule.time.split(":")
        self.hour = Combo([f"{v:02}" for v in range(24)], hour, W.HOUR, big=True)
        self.minute = Combo([f"{v:02}" for v in range(0, 60, 5)], minute, W.MINUTE, big=True)
        for combo in (self.hour, self.minute):
            combo.currentTextChanged.connect(lambda _: self.preview_when())
        self.time_help = Text("", "small", "sub")
        self.late_hint = Text("", "strong", "unknown")
        stack(box, line_of(Text(W.DAYS, "strong", single=True), None, *links, gap=12), 8,
              line_of(*self.days, None), self.error_text("days"), 28, Text(W.TIME, "strong"), 12,
              line_of(self.hour, Text(W.HOUR, single=True), self.minute, Text(W.UNTIL, single=True), None, gap=12), 8,
              self.time_help, self.late_hint)

    def _field(self, name, control, *under, fill=False):
        """A name with its control and what belongs under it."""
        control.setAccessibleName(name)
        return stack(column(), Text(name, "small", "sub"), 4,
                     control if fill else line_of(control, None), *under, 12)

    def _names_fold(self, page):
        rule, info = self.draft, self.example
        # A sheet that cannot be seen in the file now is still the answer.
        sheets = info["sheets"] + [rule.sheet] * bool(rule.sheet and rule.sheet not in info["sheets"])
        self.found_title, self.found = Text("", "strong"), QListWidget()
        place, box = self.setting_fold(
            "names", self.keep_names, lambda: self.names_note)
        self.name, self.pattern = QLineEdit(rule.name), QLineEdit(rule.pattern)
        self.kind = Combo(list(KINDS.values()), KINDS[rule.kind], W.KIND)
        self.sheet = Combo([FIRST_SHEET, *sheets], rule.sheet or FIRST_SHEET, W.SHEET)
        self.found.setFixedHeight(142)
        self.found.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.found.setAccessibleName(W.MATCHES)
        self.found.setFocusPolicy(Qt.TabFocus)
        stack(box, self._field(W.RULE_NAME, self.name, self.error_text("name"), fill=True),
              self._field(W.FILE_NAME, self.pattern, 4, Text(
                  W.FILE_NAME_HELP, "small", "sub"), self.error_text("pattern"), fill=True),
              self._field(W.KIND, self.kind))
        if sheets:
            box.addLayout(self._field(W.SHEET, self.sheet))
        stack(box, self.found_title, 8, self.found)
        self.kind.activated.connect(lambda _: self.kind_changed())
        self.sheet.activated.connect(lambda _: self.kind_changed())
        for field in (self.name, self.pattern):
            field.textChanged.connect(lambda _: self.list_matches())
        page.addWidget(place)

    def _since_fold(self, page):
        rule = self.draft
        place, box = self.setting_fold("since", self.keep_when)
        usual = Radio(W.INTERVAL_USUAL.format(hours=LATE_HOURS), not rule.hours)
        self.limited = Radio(W.INTERVAL_OWN, bool(rule.hours))
        self.hours = QLineEdit(str(rule.hours or 24))
        self.hours.setFixedWidth(64)
        self.hours.setAccessibleName(W.INTERVAL_NAME)
        group = QButtonGroup(place)
        group.addButton(usual)
        group.addButton(self.limited)
        self.usual = usual
        stack(box, usual, line_of(self.limited, self.hours, Text(W.INTERVAL_UNIT, single=True), None),
              self.error_text("since"), 8,
              Text(W.INTERVAL_HELP.format(hours=LATE_HOURS), "small", "sub"))
        self.limited.toggled.connect(lambda _: self.preview_when())
        self.hours.textChanged.connect(lambda _: self.preview_when())
        page.addWidget(place)

    def _conditions_fold(self, page):
        rule, info = self.draft, self.example
        table = rule.kind != "file"
        self.vars, self.boxes = {}, {}
        place, box = self.setting_fold("conditions", self.keep_conditions)

        def check(key, text, on):
            self.vars[key] = Check(text, on)
            return self.vars[key]

        def inset(*items):
            return stack(column(margins=(30, 0, 0, 8)), *items)

        def lines_box(key, name, values, lines):
            field = self.boxes[key] = QPlainTextEdit("\n".join(values))
            field.setFixedHeight(20 * lines + 22)
            field.setTabChangesFocus(True)
            field.setLineWrapMode(QPlainTextEdit.NoWrap)
            field.setAccessibleName(name)
            return inset(field, self.error_text(key))

        self.source = rule.source
        self.source_sheet = Combo([FIRST_SHEET], FIRST_SHEET, W.SOURCE_SHEET)
        self.lost_sheet = ""  # chosen, but not in the source file any more
        self.source_sheet.currentTextChanged.connect(lambda _: self.show_lost_sheet())
        self.min_rows = QLineEdit(str(rule.min_rows or info["rows"] or 1))
        self.min_rows.setFixedWidth(90)
        self.min_rows.setAccessibleName(W.MIN_ROWS_NAME)
        stack(box, check("check_new", W.CHECK_NEW, rule.check_new),
              inset(check("allow_same", W.ALLOW_SAME, rule.allow_same)),
              check("check_nonempty", W.CHECK_EMPTY + (W.HEADER_ONLY if table else ""), rule.check_nonempty))
        if rule.opaque:
            stack(box, 8, Text(W.OPAQUE_CONDITIONS, ink="sub"))
        elif table:
            read = "" if info["rows"] is None else W.CHOSEN_ROWS.format(rows=info["rows"])
            self.source_label = Text("", "small", "sub")
            stack(box, 16, Text(W.TABLE_CONDITIONS, "strong"), 4,
                  line_of(check("min_rows", W.MIN_ROWS, bool(rule.min_rows)), self.min_rows,
                          (Text(W.MIN_ROWS_REST + read), 1)),
                  self.error_text("min_rows"),
                  check("columns", W.COLUMNS, bool(rule.columns)),
                  lines_box("columns", W.COLUMNS_NAME, rule.columns or info["header"], 4),
                  check("source", W.SOURCE, bool(rule.source)),
                  inset(4, line_of(on_click(Button(W.PICK_SOURCE, size="small"), self.pick_source), self.source_sheet, None),
                        4, self.source_label, self.error_text("source")))
            self.source_sheet.hide()
            self.source_label.hide()
            if rule.source:
                self.show_source(rule.source_sheet)
        if not rule.opaque:
            bot_errors, own = engine.split_banned(rule.banned)
            stack(box, 16, Text(W.WORD_CONDITIONS, "strong"), 4,
                  check("words", W.WORDS, bool(rule.words)),
                  lines_box("words", W.WORDS_NAME, rule.words, 2),
                  check("banned", W.BANNED, bool(own)),
                  lines_box("banned", W.BANNED_NAME, own, 2),
                  check("bot_errors", W.BOT_ERRORS, bot_errors),
                  inset(Text(W.BOT_ERRORS_HELP.format(words=", ".join(DEFAULT_BANNED)), "small", "sub")))
        stack(box, 16, Text(W.PUSH_TITLE, "strong"), 4,
              check("push", W.PUSH, rule.push),
              inset(Text(W.PUSH_HELP, "small", "sub")))
        page.addWidget(place)

    def kind_changed(self):
        if self.new_file:
            return
        try:
            self.keep_when()
            self.keep_conditions()
            self.keep_names()  # last: it changes the kind
        except Mistake as e:
            self.kind.setCurrentText(KINDS[self.draft.kind])
            self.sheet.setCurrentText(self.draft.sheet or FIRST_SHEET)
            self.show_mistake(e)
            return
        self.load_example(same_file=True)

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
            self.names_note = W.NAMES_NOTE.format(name=self.name.text().strip(), n=len(matched))
            if self.draft.sheet:
                self.names_note += W.SHEET_NOTE.format(sheet=self.draft.sheet)
            for name, (_, mtime) in sorted(matched.items(), key=lambda i: -i[1][1])[:200]:
                self.found.addItem(f"{when(datetime.fromtimestamp(mtime / 1e9), now)}    {name}")
            typed = replace(self.draft, pattern=self.pattern.text().strip())
            reason = flow.one_off_reason(self.store, typed, now, matched)
            times = summary.recent_times(typed, matched)
        self.folds["names"]()
        self._show_one_off(reason)
        self._show_recent(times, bool(reason), now)

    def _show_one_off(self, reason):
        self.one_off_text.setText(f"{reason} {flow.ONE_OFF_ADVICE}")
        self.one_off.setVisible(bool(reason))
        self.one_off_gap.setVisible(bool(reason))
        self.other_file.setVisible(not reason)
        [button] = self.next_buttons
        button.setText(W.CONTINUE if reason else W.NEXT)
        button.set_kind("secondary" if reason else "primary")
        button.updateGeometry()

    def _show_recent(self, times, one_off, now):
        empty(self.recent)
        self.recent_box.setVisible(bool(times))
        self.recent_title.setText(summary.recent_title(times, one_off))
        for moment in times:
            text = Text(f"{engine.date_text(moment)} {moment:%H:%M}" + (W.ONCE if one_off and len(times) == 1 else ""))
            if len(times) == 1:
                self.recent.addWidget(text)
            else:
                stack(self.recent, 4, line_of(Icon("check"), (text, 1)))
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
            return
        name, deadline, note = summary.first_deadline(self.store, self.draft, self.clock.now())
        self.first_name.setText(name)
        self.first_when.setText(deadline)
        self.first_note.show_text(note)
        self.late_hint.show_text(flow.late_hint(self.draft, self.example["modified"]))

    def pick_source(self):
        path, _ = QFileDialog.getOpenFileName(self, W.PICK_SOURCE, "", W.SOURCE_KINDS)
        if path:
            self.use_source(os.path.normpath(path))

    def use_source(self, path):
        self.source = path
        self.vars["source"].setChecked(True)
        self.errors["source"].show_text("")
        self.show_source(self._sheet(self.source_sheet))

    def show_source(self, sheet=""):
        self.source_label.show_text(self.source)
        self.source_sheet.clear()
        self.source_sheet.addItem(FIRST_SHEET)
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
            self.source_sheet.addItems(names)
            self.source_sheet.setCurrentText(sheet or FIRST_SHEET)
            self.source_sheet.updateGeometry()
            self.source_sheet.show()
            self.show_lost_sheet()

    def show_lost_sheet(self):
        """Say that the source has no such sheet, for as long as it is the chosen one."""
        if self.lost_sheet:
            lost = self.source_sheet.currentText() == self.lost_sheet
            self.source_label.setText(
                f"{self.source} ({W.MISSING_SHEET.format(name=self.lost_sheet)})" if lost else self.source)

    # Each keep_... stores the answers of one part in the draft, or raises Mistake.

    def keep_names(self):
        if self.new_file:  # these are still the names of the file before
            return
        kind = next(k for k, v in KINDS.items() if v == self.kind.currentText())
        self.draft = flow.with_names(self.draft, self.name.text(), self.pattern.text(), kind, self._sheet(self.sheet))

    def keep_when(self):
        self.draft = flow.with_when(
            self.draft, [i for i, day in enumerate(self.days) if day.isChecked()],
            f"{self.hour.currentText()}:{self.minute.currentText()}",
            self.hours.text() if self.limited.isChecked() else None)

    def keep_conditions(self):
        texts = {key: box.toPlainText() for key, box in self.boxes.items()}
        self.draft = flow.with_conditions(
            self.draft, {key: box.isChecked() for key, box in self.vars.items()},
            {**texts, "min_rows": self.min_rows.text()}, self.source, self._sheet(self.source_sheet))

    @staticmethod
    def _sheet(combo):
        return "" if combo.currentText() == FIRST_SHEET else combo.currentText()

    def keep_all(self):
        self.keep_names()
        self.keep_when()
        self.keep_conditions()

    def keep_what_is_valid(self):
        for keep in (self.keep_when, self.keep_conditions):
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
        if mistake.part and mistake.part not in self.unfolded:
            self.unfolded.add(mistake.part)
            self.folds[mistake.part]()
        for name, text in self.errors.items():
            text.show_text(str(mistake) if name == key else "")
        self._go_to(field)
        self.scroll.ensureWidgetVisible(self.errors[key], 0, 20)

    def leave_setup(self):
        if self.new_file:
            return
        try:
            self.keep_all()
        except Mistake as e:
            self.show_mistake(e)
            return
        if self.reading or flow.needs_example(self.store, self.draft, self.unread):
            self.load_example(same_file=True, go_on=True)  # not read yet, or perhaps readable by now
        else:
            self.show_confirm()

    # --- step 3: confirm and save ------------------------------------------------------------------

    def show_confirm(self, warning=""):
        rule, now = self.draft, self.clock.now()
        self.step("confirm", 3, W.CONFIRM_TITLE)
        self.already = engine.plan_save(self.store, rule, now)
        if warning:
            stack(self.column, Text(warning, "strong", "bad"), 12)
        if self.already.deadline:
            self.ask_already_out()

        table = QGridLayout()
        table.setHorizontalSpacing(16)
        table.setVerticalSpacing(0)
        table.setColumnMinimumWidth(0, 100)
        table.setColumnStretch(1, 1)

        def add(name, value, link="", action=None):
            row = table.rowCount()
            for i, part in enumerate((Text(name, ink="sub", single=True), value, None)):
                cell = stack(column(margins=(0, 12, 0, 12)), part) if part else column(margins=(0, 9, 0, 9))
                if i == 2 and link:
                    button = on_click(Button(link, "link"), action)
                    button.setAccessibleName(f"{name} {link}")
                    cell.addWidget(button)
                    self.links[name] = button
                cell.addStretch(1)
                table.addLayout(cell, row, i)
                table.addWidget(Line(), row + 1, i)
        self.links = {}
        add(W.NAME_ROW, Text(rule.name), W.CHANGE, lambda: self.show_setup("names"))
        add(W.WHEN_ROW, Text(flow.when_text(rule)), W.CHANGE, self.show_setup)
        add(W.FILE_ROW, stack(column(), Text(rule.pattern), Text(rule.folder, "small", "sub")), W.CHANGE,
            lambda: self.show_setup("names"))
        if rule.kind == "excel":
            add(W.SHEET, Text(rule.sheet or FIRST_SHEET), W.CHANGE, lambda: self.show_setup("names"))
        self.matches = column()
        add(W.MATCHES_ROW, self.matches)
        self.show_matches()
        add(W.PROBLEM_ROW, Text(", ".join(flow.problem_texts(rule)) or W.NO_CONDITIONS), W.CHANGE,
            lambda: self.show_setup("conditions"))
        if flow.lacks_table_conditions(rule):
            add(W.TABLE_ROW, Text(W.TABLE_OFF), W.SET_UP, lambda: self.show_setup("conditions"))
        if flow.one_off_reason(self.store, rule, now):
            add(W.WARNING_ROW, Text(f"{flow.ONE_OFF_TITLE}. " + flow.ONE_OFF_ADVICE.split("\n")[0], "strong", "unknown"))
        self.test_result = column()
        add(W.TRY_ROW, self.test_result, W.TRY_AGAIN, self.try_now)
        self.column.addLayout(table)

        self.auto_place = column()
        stack(self.column, 20, self.auto_place)
        self.ask_auto()
        if not self.store.rules():
            stack(self.column, 20, self.panel("soft", Text(W.LIMITS_TITLE, "strong"), 4, Text(
                W.LIMITS.format(time=self.store.get("alive_time", "18:00")), "small", "sub")))
        self.ready()
        self.try_now()

    def show_matches(self):
        """The files that this rule will take for the bot's results."""
        now = self.clock.now()
        try:
            lines, more = summary.newest(files.snapshot(self.draft.folder, self.draft.pattern), now)
        except OSError:
            lines, more = [W.NO_FOLDER], 0
        for line in lines or [W.NO_MATCHES]:
            self.matches.addWidget(Text(line, "small"))
        if more:
            self.matches.addWidget(Text(W.MATCHES_MORE.format(n=more), "small", "sub"))

    def ask_auto(self):
        """The question about automatic checking, and the buttons that answer it."""
        empty(self.auto_place)
        if self.auto.on:
            self.auto_place.addWidget(self.panel("soft", Text(
                W.ALREADY_ON, "strong")))
            buttons = [(W.SAVE, lambda: self.save(False), "primary")]
        else:
            self.auto_place.addWidget(self.panel(
                "band", Text(flow.AUTO_QUESTION, "section", "on_band"), 4, Text(flow.AUTO_MEANING, ink="on_band_sub"),
                margins=(24, 20, 24, 20), line="band_line"))
            buttons = [(W.SAVE_ONLY, lambda: self.save(False), "secondary"),
                       (W.SAVE_AND_ON, lambda: self.save(True), "primary")]
        self.step_buttons(*buttons, back=self.show_setup)

    def ask_already_out(self):
        plan, now = self.already, self.clock.now()
        this, after = plan.deadline, engine.next_deadline(plan.rule, plan.deadline)
        self.skip = Radio(W.FROM_NEXT.format(next=deadline_text(after, now), this=deadline_text(this, now)), True)
        stack(self.column, self.panel(
            "soft", Text(W.ALREADY_OUT, "section"), 4,
            Text(W.ALREADY_OUT_DETAIL.format(when=when(plan.modified, now), file=plan.file), ink="sub"), 8, self.skip,
            Radio(W.FROM_THIS.format(this=deadline_text(this, now)))), 12)

    def try_now(self):
        rule, place = self.draft, self.test_result
        self.links[W.TRY_ROW].setEnabled(False)

        def then(verdict):
            if self.page != "confirm" or self.test_result is not place:
                return
            self.links[W.TRY_ROW].setEnabled(True)
            empty(place)
            state, word = {"pass": (NORMAL, W.PASSED), "fail": (PROBLEM, W.FAILED)}.get(verdict.outcome, (UNKNOWN, UNKNOWN))
            picture, ink, _ = LOOKS[state]
            result = line_of((Icon(picture), 0, Qt.AlignTop), (Text(word, "strong", ink, single=True), 0, Qt.AlignTop),
                             (Text(verdict.reason), 1))
            place.addLayout(result)
            if verdict.checked:
                place.addWidget(Text(W.CONDITIONS + ": " + ", ".join(verdict.checked), "small", "sub"))
            place.addWidget(Text(W.TRY_HELP, "small", "sub"))
        self.in_background(lambda: engine.test_example(rule), then)

    def save(self, then_turn_on):
        rule, now = self.draft, self.clock.now()
        asked = self.already.deadline
        if engine.plan_save(self.store, rule, now).deadline != asked:  # changed while this page was open
            self.show_confirm(W.CHANGED)
            return
        skip = asked if asked and self.skip.isChecked() else None
        for button in self.next_buttons:
            button.setEnabled(False)

        def then(_):
            self.draft = None
            self.notice = W.SAVED.format(name=rule.name)
            self.show_list()
            if then_turn_on:
                self.turn_on()
        self.in_background(lambda: flow.save(self.data_dir, rule, now, skip), then, self.show_confirm)

    # --- the list --------------------------------------------------------------------------------

    def _list_now(self):
        """Everything the list shows, to see whether it changed."""
        now = self.clock.now()
        last = self.store.get("last_check")
        rules = [(rule, flow.rule_status(self.store, rule, now, self.auto.on), flow.next_due(self.store, rule, now))
                 for rule in self.store.rules()]
        state = self.auto.state()
        known = ("on" if self.auto.on else "off") if state == "switching" else state
        title = summary.headline([status for _, status, _ in rules], known, last and datetime.fromisoformat(last),
                                 min((due for *_, due in rules), default=None), now)
        return rules, known, title, self.notice, self.notices_off, self.checking, now.date(), self.store.get("alive_time", "18:00")

    def show_list(self):
        same_page = self.page == "list"
        top = self.scroll.verticalScrollBar().value() if same_page else 0
        focus = self.focusWidget()
        keep = focus.objectName() if same_page and focus and self.body.isAncestorOf(focus) else ""
        self.shown = rules, state, title, *_ = self._list_now()
        self.clear("list")

        if self.notice:
            stack(self.column, self.panel("soft", line_of(Icon("check"), (Text(self.notice, "strong"), 1)),
                                          margins=(20, 12, 20, 12)), 20)
        if state == "off":
            stack(self.column, self.band(
                W.OFF_TITLE, W.OFF_DETAIL, W.TURN_ON, self.turn_on), 28)
        elif state == "stalled":
            stack(self.column, self.band(
                W.STALLED_TITLE, W.STALLED_DETAIL, W.TURN_ON_AGAIN,
                self.turn_on, stalled=True), 28)
        self.check_button = on_click(Button(W.CHECKING if self.checking else W.CHECK_NOW, picture="refresh"), self.check_now)
        self.check_button.setObjectName("check-now")
        self.check_button.setEnabled(not self.checking)
        add = on_click(Button(W.ADD_RULE, "primary" if state in ("on", "starting") else "secondary"), self.add_rule)
        add.setObjectName("add-rule")
        stack(self.column, line_of(stack(column(), Text(title[0], "title"), 4, Text(title[1], ink="sub")),
                                   self.check_button, add), 20)
        if self.notices_off and state != "off":
            stack(self.column, Text(W.NOTICES_OFF, "strong", "unknown"), 16)

        groups = {name: [] for name in ("look", "early", "marked", "odd", "waiting", "normal")}
        for item in rules:
            groups[summary.group(item[1])].append(item)
        groups["look"].sort(key=lambda item: item[1].state == UNKNOWN)
        for rule, status, _ in groups["look"] + groups["early"] + groups["marked"]:
            stack(self.column, self.big_card(rule, status, state != "off"), 12)
        for name, part in ((W.COUNT.format(name=W.OTHER_KIND, n=len(groups["odd"])), groups["odd"]),
                           (W.WAITING_COUNT.format(n=len(groups["waiting"])), groups["waiting"]),
                           (W.NORMAL_COUNT.format(n=len(groups["normal"])), groups["normal"])):
            if part:
                stack(self.column, 16, Text(name, "state", "sub"), 4)
                for item in part:
                    self.result_row(*item)
        self.settings_fold()
        self.ready(top, keep)
        self.refresh_timer.start(3_000 if self.auto.state() == "starting" else REFRESH_MS)

    @staticmethod
    def _choosing():
        return bool(QApplication.activePopupWidget() or QApplication.mouseButtons() or QApplication.activeModalWidget())

    def _refresh(self):
        self.notice = ""
        if self._choosing():
            self.refresh_timer.start(1_000)  # not while the user is choosing something
        elif self._list_now() != self.shown:
            self.show_list()
        else:
            self.refresh_timer.start(3_000 if self.auto.state() == "starting" else REFRESH_MS)

    def _rule_buttons(self, rule):
        folder = on_click(Button(W.OPEN_FOLDER, picture="folder", size="small"), lambda: self.open_folder(rule.folder))
        folder.setObjectName(f"folder-{rule.id}")
        folder.setAccessibleName(f"{rule.name} {W.OPEN_FOLDER}")
        edit = on_click(Button(W.EDIT, size="small"), lambda: self.edit(rule))
        edit.setObjectName(f"edit-{rule.id}")
        edit.setAccessibleName(f"{rule.name} {W.EDIT}")
        return folder, edit

    @staticmethod
    def _facts(status, rule):
        """The smaller lines about one rule."""
        texts = [f"{name}: {text}" for name, text in (
            (W.CONDITIONS, status.checked), (W.NOTE, status.note), (W.NOW, status.waiting),
            (W.NEXT_DEADLINE, status.next_check), (W.LAST_CHECK, status.last_check)) if text]
        return [Text(text, "small", "sub") for text in texts + ([W.PUSH_RESULT] if rule.push else [])]

    def big_card(self, rule, status, live):
        early = status.phase == flow.EARLY
        picture, ink, fill = EARLY_LOOK if early else LOOKS[status.state]
        card = Panel(fill if live and not status.false_alarm else "soft")
        word = status.word + (W.MARKED if status.false_alarm else "")
        words = QWidget()
        stack(column(words), Text(word, "state", ink), Text(rule.name, "section"), 4, Text(status.reason), 4,
              Text(status.to_do, bold=W.TO_DO), 8, *self._facts(status, rule))
        buttons = list(self._rule_buttons(rule))
        if status.state == PROBLEM and not early:
            mark = on_click(Button(W.UNMARK if status.false_alarm else W.MARK, "quiet", size="small"),
                            lambda: self.false_alarm(status.result_id))
            mark.setObjectName(f"mark-{rule.id}")
            buttons.append(mark)
        actions = QWidget()
        grid = QGridLayout(actions)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        whole = QGridLayout(card)
        whole.setContentsMargins(22, 20, 22, 20)
        whole.setHorizontalSpacing(16)
        whole.setVerticalSpacing(12)
        whole.addWidget(Icon(picture, 32), 0, 0, Qt.AlignTop)
        whole.addWidget(words, 0, 1)
        whole.setColumnStretch(1, 1)

        def arrange(narrow):
            for button in buttons:
                grid.removeWidget(button)
            grid.addWidget(buttons[0], 0, 0)
            grid.addWidget(buttons[1], 0, 1)
            if len(buttons) > 2:
                grid.addWidget(buttons[2], *((0, 2) if narrow else (1, 0, 1, 2, Qt.AlignRight)))
            whole.removeWidget(actions)
            whole.addWidget(actions, *((1, 1, Qt.AlignLeft) if narrow else (0, 2, Qt.AlignTop)))
        self.when_narrow.append(arrange)
        return card

    def result_row(self, rule, status, due):
        picture, ink, _ = LOOKS[None if status.phase else status.state]
        now = self.clock.now()
        text = status.reason
        if status.other_kind:
            picture, ink, text = LOOK_AT_IT, "unknown", W.OTHER_KIND_FILE.format(file=status.other_kind)
        elif status.phase:
            pass
        elif status.state is None and status.waiting:
            text = status.waiting
        elif status.state is None and not status.note and self.auto.on and not rule.skipped:
            text = W.DUE.format(when=summary.day_when(due, now))
        row = ResultRow(picture, ink, rule.name, text, status.word,
                        f"{W.NEXT_DEADLINE} {summary.day_when(due, now) if self.auto.on else W.NONE}")
        row.setObjectName(f"row-{rule.id}")
        row.loud = bool(status.other_kind)
        more = QWidget()
        facts = column(more, (ResultRow.LEFT, 0, ResultRow.SIDE, 16))
        stack(facts, *([Text(status.reason)] if text != status.reason else []), Text(status.to_do, bold=W.TO_DO), 4,
              *self._facts(status, rule), 12, line_of(*self._rule_buttons(rule), None))
        opened = rule.id in self.opened
        row.set_opened(opened)
        more.setVisible(opened)

        def toggle():
            self.opened ^= {rule.id}
            row.set_opened(rule.id in self.opened)
            more.setVisible(rule.id in self.opened)
        on_click(row, toggle)
        stack(self.column, row, more, Line())

    def settings_fold(self):
        alive_time = self.store.get("alive_time", "18:00")
        place, box = self.fold("settings", W.SETTINGS, lambda: W.ALIVE_NOTE.format(time=alive_time), line=False)
        alive = Combo([f"{h:02}:{m:02}" for h in range(24) for m in (0, 30)], alive_time, W.ALIVE_TIME)
        alive.setObjectName("alive-time")
        alive.activated.connect(lambda _: (self.store.set("alive_time", alive.currentText()), self.show_list()))
        self.alive = alive
        licenses = on_click(Button(W.LICENSES, "link", size="small"), lambda: self.open_folder(windows_licenses()))
        stack(box, line_of(Text(W.ALIVE_TIME, single=True), alive, None, gap=12), 12,
              Text(W.LIMITS.format(time=alive_time), ink="sub"), 8,
              Text(W.SHORTCUT_HELP, ink="sub"), 16,
              Text(W.QT, "small", "sub"),
              line_of(licenses, None))
        self.folds["settings"]()
        stack(self.column, 16, place)

    def open_folder(self, folder):
        if not os.path.isdir(folder):
            raise OSError(f"{W.NO_FOLDER} {folder}")
        os.startfile(folder)

    def add_rule(self):
        self.draft, self.notice = None, ""
        self.show_first()

    def edit(self, rule):
        self.draft, self.notice, self.doubt = rule, "", ""
        self.unfolded = set()
        self.load_example()

    def false_alarm(self, result_id):
        self.store.toggle_false_alarm(result_id, self.clock.now())
        self.show_list()

    def check_now(self):
        self.checking = True
        self.show_list()

        def work():
            store = Store(self.data_dir)
            try:
                engine.run_check(store, self.clock)
            finally:
                store.close()

        def finished(_=None):
            self.checking = False
            if self.page == "list":
                self.show_list()
        self.in_background(work, finished, finished)

    # --- automatic checking --------------------------------------------------------------------------

    def show_auto(self):
        """The state of automatic checking, in the same place on every page."""
        state = self.auto.state()
        switch = self.auto.on or bool(self.store.rules())
        self.auto_hint.ink = "bad" if state == "stalled" else "sub"
        self.auto_hint.show_text({
            "switching": W.AUTO_SWITCHING, "off": "", "stalled": W.AUTO_STALLED,
            "starting": W.AUTO_STARTING, "on": W.AUTO_ON}[state])
        self.switch.setVisible(switch)
        self.switch.setEnabled(state != "switching")
        if state != "switching":
            self.switch.set_on(self.auto.on)

    def _switched(self):
        self.turn_off() if self.auto.on else self.turn_on()

    def turn_on(self):
        self._switch(self.auto.turn_on)

    def _shortcut_made(self, made):
        if made:
            self.notice = f"{self.notice} {W.SHORTCUT_ADDED}".strip()
            if self.page == "list":
                self.show_list()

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
        if self.page == "list":
            self.show_list()
        elif self.page == "confirm":
            self.ask_auto()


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
