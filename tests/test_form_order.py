"""The form while files are picked, read, given up and picked again, in any order: what is saved is what it showed."""

import os
import random
import threading
from dataclasses import dataclass, replace

import pytest

import files
import flow
from conftest import at
from qt_driver import Driver
from store import DEFAULT_BANNED
from test_engine import excel
from test_ui import two_sheets

STEPS = 30


@pytest.fixture
def driver(world, monkeypatch):
    d = Driver(world, monkeypatch.setattr)
    yield d
    d.close()


class Readings:
    """Every reading of a file waits until it is let go."""

    def __init__(self, driver, monkeypatch):
        self.driver, self.waiting, self.locked, self.free = driver, [], set(), False
        read = files.read_bytes

        def wait(path):
            if not self.free and threading.current_thread() is not threading.main_thread():
                self.waiting.append(go := driver.hold())
                assert go.wait(20)
            if path in self.locked:
                raise files.Busy("다른 프로그램에서 사용 중인 파일입니다.")
            return read(path)
        monkeypatch.setattr(files, "read_bytes", wait)

    def one(self, pick):
        """Let go of one of them, not always the first."""
        self.driver.wait(lambda: len(self.waiting) == self.driver.pending)
        if self.waiting:
            left = self.driver.pending - 1
            self.waiting.pop(pick(len(self.waiting))).set()
            self.driver.wait(lambda: self.driver.pending == left or self.driver.app.page == "confirm")  # which reads again

    def all(self):
        self.free = True
        while self.waiting or self.driver.pending:
            for go in self.waiting:
                go.set()
            self.waiting.clear()
            self.driver.qt.processEvents()
        self.free = False
        self.driver.settle(0)


@dataclass
class Answers:
    """What the form has to show: what the user answered for its file, and else what the program suggests."""
    draft: object
    new: object = None  # the draft of another file that was picked but not read yet

    def give(self, **answers):
        self.draft = replace(self.draft, **answers)

    def pick(self, path):
        self.new = None if path == self.draft.example else flow.new_draft(path, self.draft)

    def was_read(self):
        if self.new:
            kept = ("days", "time", "hours", "push") + (("columns", "banned", "check_nonempty") if self.draft.id else ())
            self.draft, self.new = replace(self.new, **{part: getattr(self.draft, part) for part in kept}), None


def shown(app):
    """The answers that can be read off the form."""
    typed = {key: app.boxes[key].toPlainText().split("\n") if app.vars[key].isChecked() else [] for key in ("columns", "banned")}
    return dict(
        name=app.name.text(), pattern=app.pattern.text(), kind=app.kind.value(), sheet=app.sheet.value(),
        days=[i for i, day in enumerate(app.days) if day.isChecked()], time=f"{app.hour.value()}:{app.minute.value()}",
        hours=int(app.hours.text()) if app.limited.isChecked() else None, push=app.vars["push"].isChecked(),
        columns=typed["columns"], banned=(DEFAULT_BANNED if app.vars["bot_errors"].isChecked() else []) + typed["banned"],
        check_nonempty=app.vars["check_nonempty"].isChecked())


def of(rule):
    return {key: getattr(rule, key) for key in (
        "name", "pattern", "kind", "sheet", "days", "time", "hours", "push", "columns", "banned", "check_nonempty")}


@pytest.mark.parametrize("known", [False, True], ids=["new", "known"])
@pytest.mark.parametrize("seed", range(16))
def test_what_is_saved_is_what_the_form_showed(driver, world, monkeypatch, seed, known):
    dice, app = random.Random(seed), driver.app
    paths = [str(two_sheets(world, "가_20260113.xlsx", at("08:50", 13))),
             str(world.write("나_1.csv", "time,id\n3,4\n", at("08:42", 13))),
             str(two_sheets(world, "다 보고서.xlsx", at("08:30", 13)))]
    world.write("가_20260112.xlsx", excel(2), at("08:50", 12))
    readings, done = Readings(driver, monkeypatch), []
    if known:
        rule = world.rule("가_*.xlsx", name="봇", example=paths[0], sheet="실적")
        app.edit(rule)
        answers = Answers(rule)
    else:
        app.use_example(paths[0])
        answers = Answers(flow.new_draft(paths[0]))
    readings.all()

    def sheet():
        if app.sheet.parentWidget() and app.kind.value() == "excel":
            value = dice.choice([app.sheet.itemData(i) for i in range(app.sheet.count())])
            app.sheet.choose(value)
            app.sheet.activated.emit(app.sheet.currentIndex())
            answers.give(sheet=value)

    def type_name():
        text = f"이름 {dice.randrange(99)}"
        app.name.setText(text)
        answers.give(name=text)

    def type_pattern():
        text = f"{dice.choice('가나다')}*{dice.randrange(9)}.*"
        app.pattern.setText(text)
        answers.give(pattern=text)

    def day():
        i = dice.randrange(6)
        app.days[i].click()
        answers.give(days=sorted(set(answers.draft.days) ^ {i}))

    def time_():
        text = f"{dice.randrange(24):02}:{dice.randrange(0, 60, 5):02}"
        app.hour.choose(text[:2]), app.minute.choose(text[3:])
        answers.give(time=text)

    def hours():
        own = dice.choice([None, 5, 30])
        (app.limited if own else app.usual).setChecked(True)
        app.hours.setText(str(own or 24))
        answers.give(hours=own)

    def push():
        app.vars["push"].click()
        answers.give(push=not answers.draft.push)

    def empty():
        app.vars["check_nonempty"].click()
        answers.give(check_nonempty=not answers.draft.check_nonempty)

    def lines(key, before=()):
        own = dice.choice([[], ["price"], ["price", "from A"]])
        app.vars[key].setChecked(bool(own))
        app.boxes[key].setPlainText("\n".join(own)) if own else None
        answers.give(**{key: [*before, *own]})

    def columns():
        lines("columns")

    def banned():
        lines("banned", DEFAULT_BANNED)

    def pick():
        path = dice.choice(paths)
        done.append(os.path.basename(path))
        app.use_example(path)
        answers.pick(path)

    def lock():
        readings.locked ^= {dice.choice(paths)}

    def read():
        readings.one(dice.randrange)
        if app.reading is None:
            answers.was_read()

    def go_on():
        app.leave_setup()
        confirmed()

    def confirmed():
        if app.page == "confirm":
            readings.all()
            driver.press("이전")

    def compare(what=lambda: shown(app), example=lambda: app.draft.example):
        got, wanted = {"example": example(), **what()}, {"example": answers.draft.example, **of(answers.draft)}
        assert not {key: (got[key], wanted[key]) for key in wanted if got[key] != wanted[key]}, done

    steps = [sheet, type_name, type_pattern, day, time_, hours, push, empty, columns, banned,
             pick, pick, pick, lock, read, read, read, go_on]
    folds = [lambda key=key: driver.part(key).click() for key in flow.FOLDED]
    for _ in range(STEPS):
        step = dice.choice(steps + folds)
        done.append(step.__name__)
        step()
        confirmed()
        compare()
        assert os.path.basename(answers.draft.example) in driver.texts(), done
    readings.locked.clear()
    readings.all()
    answers.was_read()
    confirmed()
    compare()
    readings.free = True
    app.leave_setup()
    driver.settle(0)
    if app.page == "setup":  # it was read only now
        app.leave_setup()
        driver.settle(0)
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    compare(lambda: of(saved), lambda: saved.example)
