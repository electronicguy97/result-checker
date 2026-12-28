"""Drives the real window inside the test process, off the user's screen."""

import os
import re
import sys
import threading
import time

# A large screen, given by a relative path: Qt would take the colon of a drive for the end of the file name.
_SCREEN = os.path.relpath(os.path.join(os.path.dirname(__file__), "screen.json")).replace(os.sep, "/")
if not os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen"):  # never on the user's screen
    os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=" + _SCREEN
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QWidget  # noqa: E402

import windows  # noqa: E402

FORBIDDEN_WORDS = re.compile(r"cron|정규식|해시|JSON|SHA|regex|SQL|스케줄러", re.IGNORECASE)


class Driver:
    def __init__(self, world, patch):
        import flow
        import theme
        import ui
        from widgets import Text
        self.text_size, self.contrast = 100, None
        self.qt = QApplication.instance() or QApplication(sys.argv[:1])
        self.qt.setStyle("Fusion")
        self.Text, self.world, self.tasks, self.errors, self.pending = Text, world, {}, [], 0
        start = ui.App.in_background

        def counted(app, work, then, failed=None):
            self.pending += 1

            def finished(result):
                self.pending -= 1
                then(result)

            def stopped():
                self.pending -= 1
                if failed:
                    failed()
            start(app, work, finished, stopped)
        patch(ui.App, "in_background", counted)
        patch(windows, "enable_task", lambda name, args: self.tasks.update({name: args}))
        patch(windows, "disable_task", lambda name: self.tasks.pop(name))
        patch(windows, "task_enabled", lambda name: name in self.tasks)
        patch(ui.App, "report", lambda app, *error: self.errors.append(error))
        patch(ui, "WATCH_MS", 100)
        self.held = []
        self.looks = [0, 0]  # answers of Windows that the window has taken over: automatic checking, notifications
        for n, (owner, name) in enumerate(((flow.AutoCheck, "seen"), (ui.App, "_notices_seen"))):
            patch(owner, name, self._counted(n, getattr(owner, name)))
        # A dialog would wait for a user who is not there: a test says what is picked.
        self.pick = []
        patch(ui.QFileDialog, "getOpenFileName", lambda *_: (str(self.pick.pop(0)) if self.pick else "", ""))
        # not what the user of this PC has set
        patch(theme, "windows_text_size", lambda: self.text_size)
        patch(theme, "windows_contrast", lambda: self.contrast)
        patch(sys, "excepthook", lambda *error: self.errors.append(error))
        self.open()

    def open(self):
        import ui
        self.app = ui.App(str(self.world.folder.parent / "data"), "시험용", [], self.world)
        self.app.show()
        self.app.activateWindow()
        self.settle()

    def hold(self):
        """An event for background work to wait for. When the test ends, whatever became of it, nothing waits any more."""
        self.held.append(threading.Event())
        return self.held[-1]

    def close(self):
        for event in self.held:
            event.set()
        until = time.monotonic() + 10
        while self.pending and time.monotonic() < until:  # it must not get into the next test
            self.qt.processEvents()
            time.sleep(0.003)
        self.app.mail.arrived.disconnect()  # a look at what Windows says may still be under way
        self.qt.processEvents()
        self.app.watch_timer.stop()
        self.app.refresh_timer.stop()
        self.app.close()
        self.app.store.close()
        self.app.deleteLater()
        self.qt.processEvents()

    def settle(self, seconds=0.1):
        """Run the window for a moment, and on until its background work is done."""
        started = time.monotonic()
        while time.monotonic() < started + seconds or self.pending:
            self.qt.processEvents()
            time.sleep(0.003)  # lets the other threads run
            assert not self.errors, self.errors
            assert time.monotonic() < started + 20, "background work did not finish"
        for _ in range(3):  # what the last step asked for: showing and arranging new controls
            self.qt.processEvents()

    def _counted(self, n, method):
        def counted(*args):
            result = method(*args)
            self.looks[n] += 1
            return result
        return counted

    def wait(self, condition, seconds=10):
        """Run the window until this is so, whatever its background work does. The time is only for what never comes."""
        until = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < until, "it did not happen"
            self.qt.processEvents()
            time.sleep(0.003)

    def watched(self):
        """Wait until the window has seen what Windows says now. The first answer may be from before."""
        enough = [n + 2 for n in self.looks]
        self.wait(lambda: all(n >= least for n, least in zip(self.looks, enough)))
        self.settle(0)

    def visible(self, kind=QWidget):
        return [w for w in self.app.findChildren(kind) if w.isVisible()]

    def texts(self):
        found = []
        for w in self.visible():
            if isinstance(w, self.Text):
                found += [w.text(), w.bold, w.word]
            elif isinstance(w, QComboBox):
                found.append(w.currentText())
            elif isinstance(w, QAbstractButton):
                found.append(w.text())
        for row in self.rows():
            found += [row.name, row.result, row.due]
        return [t for t in found if t]

    def rows(self):
        """The lines of the table."""
        return self.app.listing.table.model().rows if self.app.listing.table.isVisible() else []

    def facts(self):
        """{name: text} of the part under the table."""
        pane = self.app.listing.pane
        return {name.text(): text.text() for name, text in pane.facts.pairs if name.text()} if pane.isVisible() else {}

    def under(self):
        """(name, state) of the rule under the table, or None."""
        pane = self.app.listing.pane
        return (pane.name.text(), pane.name.word) if pane.isVisible() else None

    def click_row(self, name):
        table = self.app.listing.table
        [i] = [i for i, row in enumerate(self.rows()) if row.name == name]
        table.scrollTo(table.model().index(i, 1))
        self.app.listing.outer.ensureWidgetVisible(table, 0, 0)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(80, table.visualRect(table.model().index(i, 1)).center().y()))
        self.settle()

    def fold(self, key):
        """Open or close a part of the form: names, conditions or since."""
        self.click(self.part(key))

    def part(self, key):
        return self.app.body.findChild(QAbstractButton, "fold-" + key)

    def key(self, key, modifier=Qt.NoModifier):
        QTest.keyClick(self.app.focusWidget() or self.app, key, modifier)
        self.settle(0.02)
        return self.app.focusWidget()

    def all_text(self):
        return "\n".join(self.texts())

    def find(self, text):
        found = [b for b in self.visible(QAbstractButton) if text in b.text()]
        [button] = [b for b in found if b.text() == text] or found
        return button

    def click(self, widget):
        """A real click in the middle of what can be seen of it."""
        assert widget.isEnabled(), widget
        for scroll, inside in ((self.app.scroll, self.app.body), (self.app.listing.outer, self.app.listing.content)):
            if inside and scroll.isVisible() and inside.isAncestorOf(widget):
                scroll.ensureWidgetVisible(widget, 0, 40)
                self.settle(0.02)
        at = widget.mapTo(self.app, widget.rect().center())
        assert self.app.childAt(at) is widget, f"{widget} is covered by {self.app.childAt(at)}"
        QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, QPoint(widget.rect().center()))
        self.settle()

    def press(self, text):
        self.click(self.find(text))

    def example(self, path):
        self.app.use_example(str(path))
        self.settle()

    def show_list(self):
        self.app.show_list()
        self.settle()

    def cut_off(self):
        from widgets import width_of
        wrong, form = [], self.app.scroll
        if form.isVisible() and form.widget().width() > form.viewport().width():
            wrong.append(("the form", form.widget().width(), form.viewport().width()))
        for w in self.visible():
            if isinstance(w, self.Text):
                bad = w.height() < w.heightForWidth(w.width()) or any(
                    x + width_of(text, w.runs()[n][1]) > w.width() + 1 for line in w.lines(w.width()) for x, n, text in line)
            elif isinstance(w, QAbstractButton):
                least = w.minimumSizeHint()
                bad = w.width() < least.width() or w.height() < max(least.height(), w.heightForWidth(w.width()))
                bad = bad or w.parentWidget().rect().intersected(w.geometry()) != w.geometry()
            else:
                continue
            right = w.mapTo(self.app, QPoint(w.width(), 0)).x()
            if bad or right > self.app.width() or w.mapTo(self.app, QPoint(0, 0)).x() < 0:
                wrong.append((w.text(), w.width(), w.height()))
        return wrong

    def look(self, name="", shots=None):
        """Fail on any cut-off or developer-only text, at the normal, the smallest and a wide window size."""
        assert not FORBIDDEN_WORDS.search(self.all_text())
        size = self.app.size()
        for width, height in ((720, 489), (859, 600), (1300, 800), (size.width(), size.height())):
            self.app.resize(width, height)
            self.settle(0.02)
            assert self.app.width() == width
            assert not (cut := self.cut_off()), f"{name} cut off at {width}x{height}: {cut}"
            if shots and width in (720, size.width()):
                bar = (self.app.listing.outer if self.app.listing.isVisible() else self.app.scroll).verticalScrollBar()
                self.app.grab().save(os.path.join(shots, f"{name}-{width}.png"))
                if bar.maximum():
                    bar.setValue(bar.maximum())
                    self.app.grab().save(os.path.join(shots, f"{name}-{width}-아래.png"))
                    bar.setValue(0)
