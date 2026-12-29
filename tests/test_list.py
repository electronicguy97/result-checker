"""The list: which rule is chosen, what is new, the keyboard, and what is said to a screen reader."""

import os
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import engine
import flow
import theme
import ui
import widgets
from conftest import DEADLINE, at
from engine import NORMAL, PROBLEM, UNKNOWN, Verdict
from qt_driver import Driver
from store import Store
from test_engine import rows

NO_FILE = "09:00까지 새 파일이 생성되지 않았습니다. 이름 조건에 맞는 파일이 없습니다."


@pytest.fixture
def driver(world, monkeypatch):
    d = Driver(world, monkeypatch.setattr)
    d.tasks["시험용"] = []
    d.watched()
    world.time = at("09:02")
    world.store.set("last_check", at("09:01").isoformat())
    d.said = []
    d.app.looking = None  # what a test makes before its first show_list was there when the window opened
    for module in (ui, widgets):
        monkeypatch.setattr(module, "announce", lambda _, text: d.said.append(text))
    yield d
    d.close()


def judged(world, name, state, reason="", file=None):
    """A rule with a result of this morning."""
    now = world.time
    rule = world.rule(f"{name}_*.csv", name=name)
    world.time = now
    becomes(world, rule, state, reason, file)
    return rule


def becomes(world, rule, state, reason="", file=None):
    with world.store.db:
        world.store.db.execute("DELETE FROM results WHERE rule_id=?", (rule.id,))
    file = file or f"{rule.name}_1.csv"
    reason = reason or {NORMAL: f"08:42 수정, 5행: {file}", PROBLEM: NO_FILE,
                        UNKNOWN: f"{file}: 파일을 열 수 없습니다. 권한이 없거나 접근에 실패했습니다."}[state]
    world.store.add_result(rule.id, DEADLINE, state, Verdict("", reason, ["새 파일"], file), at("09:01"))


def early(world, name):
    rule = world.rule(f"{name}_*.csv", name=name, time="10:00")
    world.store.set_waiting(rule.id, f"{name}_1.csv: 빈 파일입니다(0바이트).", at("09:01"))
    world.time = at("09:02")
    return rule


def odd(world, name):
    rule = judged(world, name, NORMAL, file=f"{name}_통계_20260114.csv")
    rule.example = str(world.folder / f"{name}_20260113.csv")
    with world.store.db:
        world.store.save_rule(rule, at("09:01"), [])
    return rule


def mixed(world):
    """Every kind of row, made in another order than the one of the list."""
    return {rule.name: rule for rule in (
        judged(world, "정상 가", NORMAL), judged(world, "불가", UNKNOWN), odd(world, "거래처"), judged(world, "문제 나", PROBLEM),
        marked(world, "표시"), early(world, "급여"), waiting(world, "대기"), judged(world, "문제 다", PROBLEM), judged(world, "정상 라", NORMAL))}


def marked(world, name):
    rule = judged(world, name, PROBLEM)
    world.store.toggle_false_alarm(world.store.last_result(rule.id)["id"], at("09:01"))
    return rule


def waiting(world, name):
    rule = world.rule(f"{name}_*.csv", name=name, time="11:00")
    world.time = at("09:02")
    return rule


def refresh(driver):
    """What the timer does."""
    driver.app._refresh()
    driver.settle(0.02)


def names(driver):
    return [row.name for row in driver.rows()]


def small(driver, size=200):
    """The smallest window with large texts: everything scrolls together."""
    driver.text_size = size
    assert theme.follow_windows()
    driver.app.restyle()
    driver.app.resize(720, 489)
    driver.settle()
    assert driver.app.listing.one


def seen(driver, widget_or_area):
    """Whether it can be seen now, as a whole."""
    listing = driver.app.listing
    area = widget_or_area if not hasattr(widget_or_area, "rect") else widget_or_area.rect().translated(
        widget_or_area.mapTo(listing.content, QPoint(0, 0)))
    top = listing.outer.verticalScrollBar().value()
    return top <= area.top() and area.bottom() <= top + listing.outer.viewport().height()


def chosen_row(driver):
    table = driver.app.listing.table
    return table.place().translated(table.pos())


# --- the order and the way through what needs a look ---------------------------------

def test_the_list_begins_with_what_needs_a_look(driver, world):
    mixed(world)
    driver.show_list()
    assert names(driver) == ["문제 나", "문제 다", "불가", "급여", "거래처", "표시", "대기", "정상 가", "정상 라"]
    assert [row.picture for row in driver.rows()] == [
        "state-problem", "state-problem", "state-unknown", "state-early", "state-unknown", "check", "state-waiting",
        "state-normal", "state-normal"]
    assert [row.ink for row in driver.rows()] == ["bad", "bad", "unknown", "unknown", "unknown"] + ["text"] * 4
    assert [row.style for row in driver.rows()] == ["name_row"] * 5 + ["body"] * 4
    assert driver.rows()[2].result == "파일을 열 수 없습니다. 권한이 없거나 접근에 실패했습니다."
    assert driver.rows()[3].result == "마감 전 문제: 빈 파일입니다(0바이트)."
    assert driver.rows()[4].result == "파일 이름 확인: 다른 종류의 파일일 수 있습니다: 거래처_통계_20260114.csv"
    assert driver.rows()[5].result == "잘못된 알림으로 표시됨. " + NO_FILE
    assert driver.rows()[6].result == "오늘 11:00 마감 예정"
    assert "확인 필요 3건" in driver.texts() and driver.app.listing.title.detail.text() == (
        "마감 전 문제 1건, 파일 이름 확인 1건, 정상 2건, 대기 중 1건, 잘못된 알림 1건")


def test_next_goes_through_the_problems_only(driver, world):
    mixed(world)
    driver.show_list()
    pane, went = driver.app.listing.pane, []
    for _ in range(4):
        went.append((driver.under()[0], pane.count.text(), pane.next.accessibleName()))
        driver.click(pane.next)
    assert [name for name, *_ in went] == ["문제 나", "문제 다", "불가", "문제 나"], "and from the last to the first"
    assert went[1][1:] == ("확인 필요 3건 중 2번째", "다음 문제, 확인 필요 3건 중 2번째")
    driver.click_row("정상 가")
    assert (pane.count.text(), pane.next.accessibleName()) == ("확인 필요 3건", "다음 문제, 확인 필요 3건")
    driver.click(pane.next)
    assert driver.under()[0] == "문제 나"


def test_without_a_problem_next_goes_through_the_other_questions(driver, world):
    judged(world, "정상", NORMAL), odd(world, "거래처"), early(world, "급여")
    driver.show_list()
    pane = driver.app.listing.pane
    assert driver.under()[0] == "급여" and (pane.next.text(), pane.count.text()) == ("다음 항목", "확인할 항목 2건 중 1번째")
    driver.click(pane.next)
    assert driver.under()[0] == "거래처" and pane.next.accessibleName() == "다음 항목, 확인할 항목 2건 중 2번째"
    driver.click_row("정상")
    small(driver)
    assert pane.next.text() == "다음 항목 (2건)" and not pane.count.isVisible(), "this one is not the first of them"
    driver.click(pane.next)
    assert pane.next.text() == "다음 항목 (1/2)" and driver.under()[0] == "급여"


@pytest.mark.parametrize("large", [False, True])
def test_the_only_one_has_no_next(driver, world, large):
    judged(world, "정상", NORMAL), judged(world, "문제", PROBLEM)
    driver.show_list()
    pane, table = driver.app.listing.pane, driver.app.listing.table
    assert not pane.next.isVisible() and not pane.count.isVisible()
    driver.click_row("정상")
    if large:
        small(driver)
    assert pane.next.text() == ("다음 문제 (1건)" if large else "다음 문제")
    pane.next.setFocus(Qt.TabFocusReason)
    driver.key(Qt.Key_Return)
    assert driver.under()[0] == "문제" and not pane.next.isVisible()
    assert driver.app.focusWidget() is (pane.name if large else table)


# --- which row is chosen ---------------------------------------------------------

def test_the_list_opens_with_the_first_row_that_needs_a_look(driver, world):
    rule = judged(world, "정상", NORMAL)
    driver.show_list()
    assert driver.under() is None and driver.app.chosen is None, "nothing to look at"
    judged(world, "불가", UNKNOWN)
    problem = judged(world, "문제", PROBLEM)
    refresh(driver)
    assert driver.under()[0] == "문제", "4: nothing was chosen, and something needs a look"
    assert not driver.app.by_user and driver.app.unseen == {2, 3}, "and it may not have been noticed"
    becomes(world, problem, NORMAL)
    refresh(driver)
    assert driver.under()[0] == "불가", "3: the row that the program chose is in order now"
    becomes(world, world.store.rule(2), NORMAL)
    refresh(driver)
    assert driver.under() is None
    assert world.store.db.execute("SELECT count(*) FROM settings WHERE key LIKE '%chosen%'").fetchone()[0] == 0 and rule


def test_the_row_that_the_user_chose_stays(driver, world):
    rules = [judged(world, f"문제 {i}", PROBLEM) for i in (1, 2, 3)]
    judged(world, "정상", NORMAL)
    driver.show_list()
    driver.click_row("문제 2")
    becomes(world, rules[1], NORMAL)
    refresh(driver)
    assert driver.under() == ("문제 2", "정상") and names(driver)[2] == "문제 2", "2, 3: it moved, and stays chosen"
    assert driver.app.listing.table.currentIndex().row() == 2
    world.store.delete_rule(rules[1].id, world.time)
    refresh(driver)
    assert driver.under()[0] == "문제 1", "5: it was deleted"


@pytest.mark.parametrize("how", ["arrow", "next", "mark"])
def test_what_counts_as_chosen_by_the_user(driver, world, how):
    rules = [judged(world, f"문제 {i}", PROBLEM) for i in (1, 2)]
    driver.show_list()
    if how == "arrow":
        driver.key(Qt.Key_Down)
    elif how == "next":
        driver.press("다음 문제")
    else:
        driver.press("잘못된 알림으로 표시")
        assert driver.under()[0] == "문제 1" and names(driver) == ["문제 2", "문제 1"]
        assert driver.app.listing.pane.count.text() == "확인 필요 1건", "the way to the other one"
        rules.reverse()
    becomes(world, rules[1], NORMAL)
    refresh(driver)
    assert driver.under() == (rules[1].name, "정상")


def test_a_rule_is_chosen_after_it_was_edited(driver, world):
    """6: saved or not."""
    judged(world, "문제", PROBLEM)
    example = world.write("정상_1.csv", rows(5), at("08:42"))
    rule = judged(world, "정상", NORMAL)
    rule.example = str(example)
    world.store.save_rule(rule, world.time, [])
    for leave in ("취소", "저장"):
        driver.show_list()
        driver.click_row("정상")
        driver.press("수정")
        if leave == "저장":
            driver.click(driver.app.next_buttons[0])
        driver.app.next_buttons[0].setFocus(Qt.TabFocusReason)
        assert driver.app.ring.isVisible(), "it outlives the form"
        driver.press(leave)
        assert driver.under()[0] == "정상" and driver.app.by_user and driver.app.focusWidget() is driver.app.listing.table
    assert "'정상' 규칙을 저장했습니다." in driver.texts()


# --- what is new ----------------------------------------------------------------------

def many(world):
    rules = [judged(world, "문제", PROBLEM), judged(world, "곧 문제", NORMAL)]
    rules += [judged(world, f"정상 {i:03}", NORMAL) for i in range(198)]
    return rules


def test_a_new_problem_far_from_the_chosen_row(driver, world):
    """One problem goes and another one comes: the number in the title stays the same."""
    rules = many(world)
    driver.show_list()
    table = driver.app.listing.table
    driver.click_row("정상 190")
    top, title = table.verticalScrollBar().value(), driver.app.listing.title.title.text()
    becomes(world, rules[0], NORMAL), becomes(world, rules[1], PROBLEM)
    refresh(driver)
    assert driver.app.listing.title.title.text() == title == "확인 필요 1건"
    assert "새로 확인이 필요합니다: 곧 문제" in driver.texts() and driver.app.listing.new.isVisible()
    assert driver.under()[0] == "정상 190" and table.verticalScrollBar().value() == top > 5000
    assert driver.said == ["새로 확인이 필요합니다: 곧 문제"], "the title is the same"
    refresh(driver)
    assert driver.app.listing.new.isVisible() and len(driver.said) == 1, "not away by itself, and not said again"
    driver.press("보기")
    assert driver.under()[0] == "곧 문제" and not driver.app.listing.new.isVisible()
    assert driver.app.focusWidget() is table and table.verticalScrollBar().value() == 0


def test_a_new_problem_while_the_part_under_the_table_is_read(driver, world):
    """The same with everything in one scroll: the band would be out of sight."""
    rules = many(world)[:3]
    driver.show_list()
    small(driver)
    app, listing = driver.app, driver.app.listing
    driver.click_row("정상 190")
    assert listing.outer.verticalScrollBar().value() == listing.pane.y() and driver.under()[0] == "정상 190"
    becomes(world, rules[0], NORMAL), becomes(world, rules[1], PROBLEM)
    refresh(driver)
    button = listing.title.show_new
    assert button.isVisible() and button.text() == "새 확인 필요 1건 보기" and not listing.new.isVisible()
    assert listing.outer.verticalScrollBar().value() == listing.pane.y() and driver.said == ["새로 확인이 필요합니다: 곧 문제"]
    driver.look("한 스크롤, 새 문제")
    becomes(world, rules[2], UNKNOWN)
    refresh(driver)
    assert driver.said[1:] == ["새로 확인이 필요합니다: 곧 문제 외 1건", "확인 필요 2건. 정상 198건"], "one more"
    del driver.said[:]
    app.resize(1200, 1100)
    driver.settle()
    assert listing.new.isVisible() and not button.isVisible() and driver.said == [], "the band now, and not said again"
    app.resize(720, 489)
    driver.settle()
    button.setFocus(Qt.TabFocusReason)
    driver.key(Qt.Key_Space)
    assert driver.under()[0] == "곧 문제" and app.focusWidget() is listing.pane.name and seen(driver, listing.pane.name)
    assert button.text() == "새 확인 필요 1건 보기", "the other one is left"
    assert driver.key(Qt.Key_Backtab, Qt.ShiftModifier) is listing.table
    assert seen(driver, chosen_row(driver)) and listing.table.currentIndex().row() == 0
    listing.pane.name.setFocus()
    assert driver.key(Qt.Key_Tab) is listing.pane.next


def marks(world):
    return {row["rule_id"]: row["false_alarm_at"] for row in world.store.db.execute("SELECT * FROM results") if row["false_alarm_at"]}


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize("what", ["mark", "edit", "folder"])
def test_a_button_never_acts_on_a_rule_that_took_the_place_of_another(driver, world, monkeypatch, what, large):
    """The list chose a; its problem goes while the keyboard is on a button, and b gets one."""
    a, b = judged(world, "가", PROBLEM), judged(world, "나", NORMAL)
    driver.show_list()
    small(driver) if large else None
    opened, app = [], driver.app
    monkeypatch.setattr(app, "open_folder", opened.append)
    monkeypatch.setattr(app, "edit", lambda rule: opened.append(rule.name))
    button = getattr(app.listing.pane, what)
    app.listing.table.setFocus()
    driver.key(Qt.Key_Return)
    while app.focusWidget() is not button:
        driver.key(Qt.Key_Tab)
    becomes(world, a, NORMAL), becomes(world, b, PROBLEM)
    refresh(driver)
    assert driver.under() == ("가", "정상"), "the user was about to do something with it"
    assert "새로 확인이 필요합니다: 나" in driver.said and app.unseen == {b.id}
    if what == "mark":
        assert not button.isVisible() and app.focusWidget() is (app.listing.pane.name if large else app.listing.table)
    driver.key(Qt.Key_Return)
    assert marks(world) == {} and "나" not in opened


def test_a_button_never_acts_on_another_result_of_the_same_rule(driver, world):
    rule, other = judged(world, "가", PROBLEM), judged(world, "나", PROBLEM)
    driver.show_list()
    pane = driver.app.listing.pane
    pane.mark.setFocus(Qt.TabFocusReason)
    QTest.keyPress(pane.mark, Qt.Key_Space)
    becomes(world, rule, NORMAL)
    becomes(world, rule, PROBLEM, "빈 파일입니다(0바이트).")
    refresh(driver)
    assert driver.under() == ("가", "문제 있음") and driver.app.focusWidget() is driver.app.listing.table
    QTest.keyRelease(pane.mark, Qt.Key_Space)
    driver.key(Qt.Key_Space)
    assert marks(world) == {}, "it was about the one before"
    pane.mark.setFocus(Qt.TabFocusReason)
    driver.key(Qt.Key_Return)
    assert set(marks(world)) == {rule.id} and driver.app.focusWidget() is pane.mark, "the same result: the keyboard stays"
    driver.key(Qt.Key_Return)
    assert marks(world) == {}


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("what", ["mark", "edit", "folder"])
def test_a_button_that_is_held_with_the_mouse_acts_on_what_it_showed(driver, world, monkeypatch, what, gone):
    a, b = judged(world, "가", PROBLEM), judged(world, "나", PROBLEM)
    driver.show_list()
    opened, app = [], driver.app
    monkeypatch.setattr(app, "open_folder", opened.append)
    monkeypatch.setattr(app, "edit", lambda rule: opened.append(rule.name))
    button = getattr(app.listing.pane, what)
    QTest.mousePress(button, Qt.LeftButton)
    if gone:
        world.store.delete_rule(a.id, world.time)
    else:
        becomes(world, a, NORMAL)
        becomes(world, a, PROBLEM, "빈 파일입니다(0바이트).") if what == "mark" else None
    app.fill_list()  # as if the timer did not notice the mouse
    driver.settle(0.02)
    QTest.mouseMove(button)
    QTest.mouseRelease(button, Qt.LeftButton)
    driver.settle(0.02)
    assert driver.under()[0] == ("나" if gone else "가") and marks(world) == {}
    assert opened == ([] if gone or what == "mark" else ["가"] if what == "edit" else [a.folder])


OUTSIDE = QPoint(-30, -30)


@pytest.mark.parametrize("way", ["row", "gone", "same"])
@pytest.mark.parametrize("what", ["mark", "edit", "folder"])
def test_a_held_button_does_not_take_another_rule_when_the_mouse_comes_back(driver, world, monkeypatch, what, way):
    a, b = judged(world, "가", PROBLEM), judged(world, "나", PROBLEM)
    driver.show_list()
    opened, app = [], driver.app
    monkeypatch.setattr(app, "open_folder", lambda folder: opened.append(driver.under()[0]))
    monkeypatch.setattr(app, "edit", lambda rule: opened.append(rule.name))
    button = getattr(app.listing.pane, what)
    app.listing.table.setFocus()
    QTest.mousePress(button, Qt.LeftButton)
    QTest.mouseMove(button, OUTSIDE)
    assert not button.isDown()
    if way == "row":
        driver.key(Qt.Key_Down)
    elif way == "gone":
        world.store.delete_rule(a.id, world.time)
        app.fill_list()
    driver.settle(0.02)
    for at_ in (button.rect().center(), OUTSIDE, button.rect().center()):
        QTest.mouseMove(button, at_)
    assert button.isDown()
    QTest.mouseRelease(button, Qt.LeftButton)
    driver.settle(0.02)
    acted = lambda: [r.name for r in (a, b) if r.id in marks(world)] + opened  # noqa: E731
    assert driver.under()[0] == ("가" if way == "same" else "나") and acted() == (["가"] if way == "same" else [])
    if way != "same":
        driver.click(button)
        assert acted() == ["나"], "a new press is for what it shows now"


def test_a_held_button_keeps_what_it_was_first_pressed_for(driver, world):
    """The mouse holds it for one rule; then the list shows another, and the keyboard presses it, too."""
    a, b = judged(world, "가", PROBLEM), judged(world, "나", PROBLEM)
    driver.show_list()
    app, mark = driver.app, driver.app.listing.pane.mark
    QTest.mousePress(mark, Qt.LeftButton)
    app.pick(b.id)
    mark.setFocus(Qt.TabFocusReason)
    QTest.keyClick(mark, Qt.Key_Space), QTest.keyClick(mark, Qt.Key_Return)
    for at_ in (OUTSIDE, mark.rect().center()):
        QTest.mouseMove(mark, at_)
    QTest.mouseRelease(mark, Qt.LeftButton)
    driver.settle(0.02)
    assert driver.under()[0] == "나" and marks(world) == {}
    for press in (mark.click, mark.animateClick, lambda: QTest.keyClick(mark, Qt.Key_Space),
                  lambda: QTest.keyClick(mark, Qt.Key_Return)):  # the first two as a screen reader does it
        before = set(marks(world))
        press()
        driver.wait(lambda: set(marks(world)) != before)
        assert set(marks(world)) in ({b.id}, set())
    QTest.mousePress(mark, Qt.LeftButton)
    QTest.keyClick(mark, Qt.Key_Tab)
    QTest.mouseMove(mark, OUTSIDE), QTest.mouseRelease(mark, Qt.LeftButton, Qt.NoModifier, OUTSIDE)
    assert marks(world) == {}, "let go outside"
    app.pick(a.id)
    driver.click(mark)
    assert set(marks(world)) == {a.id}


@pytest.mark.parametrize("marked", [False, True])
@pytest.mark.parametrize("way", ["space", "mouse", "both", "late"])
def test_marking_a_false_alarm_never_does_the_opposite(driver, world, way, marked):
    """Another window marks the same result, or takes the mark back, while the button is held or before the list knows."""
    rule = judged(world, "가", PROBLEM)
    other = Store(str(world.folder.parent / "data"))
    result = world.store.last_result(rule.id)
    if marked:
        other.toggle_false_alarm(result["id"], at("09:01"))
    driver.show_list()
    app, mark = driver.app, driver.app.listing.pane.mark
    app.pick(rule.id)  # with a mark, the list does not do it
    mark.setFocus(Qt.TabFocusReason)
    if way in ("space", "both"):
        QTest.keyPress(mark, Qt.Key_Space)
    elif way == "mouse":
        QTest.mousePress(mark, Qt.LeftButton)
    other.toggle_false_alarm(result["id"], at("09:01"))
    other.close()
    before = [(row["what"], row["at"]) for row in world.store.db.execute("SELECT * FROM log")]
    if way == "late":
        QTest.keyClick(mark, Qt.Key_Return)
    else:
        app.fill_list()
        driver.settle(0.02)
        assert mark.hasFocus() and mark.text() == ("잘못된 알림으로 표시" if marked else "표시 취소")
        if way == "both":
            QTest.keyClick(mark, Qt.Key_Return)
        if way == "mouse":
            QTest.mouseRelease(mark, Qt.LeftButton)
        else:
            QTest.keyRelease(mark, Qt.Key_Space)
    driver.settle(0.02)
    assert bool(marks(world)) is not marked, "it is as the user wanted it"
    assert [(row["what"], row["at"]) for row in world.store.db.execute("SELECT * FROM log")] == before
    assert driver.under()[0] == "가" and mark.text() == ("잘못된 알림으로 표시" if marked else "표시 취소")
    QTest.keyClick(mark, Qt.Key_Return)
    assert bool(marks(world)) is marked and mark.hasFocus(), "a new press is for what it says now"


def test_a_new_problem_that_the_list_chose_was_not_looked_at_yet(driver, world):
    a, b, c = (judged(world, name, state) for name, state in (("가", PROBLEM), ("나", NORMAL), ("다", NORMAL)))
    driver.show_list()
    assert driver.under()[0] == "가" and driver.app.unseen == set(), "it was there when the window opened"
    becomes(world, a, NORMAL), becomes(world, b, PROBLEM)
    refresh(driver)
    assert driver.under()[0] == "나" and driver.app.unseen == {b.id}
    assert "새로 확인이 필요합니다: 나" in driver.texts() and driver.said == ["새로 확인이 필요합니다: 나"]
    refresh(driver)
    assert driver.app.unseen == {b.id} and len(driver.said) == 1
    driver.press("보기")
    assert driver.app.unseen == set() and not driver.app.listing.new.isVisible() and driver.app.by_user


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize("look", ["보기", "row", "folder", "folder with the mouse", "mark"])
def test_the_keyboard_on_a_button_only_holds_the_rule(driver, world, monkeypatch, look, large):
    """The rule stays under the table then, but it was not looked at before the user does something with it."""
    a, b = judged(world, "가", NORMAL), judged(world, "나", NORMAL)
    driver.show_list()
    app, pane = driver.app, driver.app.listing.pane
    opened = []
    monkeypatch.setattr(app, "open_folder", opened.append)
    app.listing.table.setFocus()
    becomes(world, a, PROBLEM)
    refresh(driver)
    small(driver) if large else None
    assert driver.under()[0] == "가" and app.unseen == {a.id}
    driver.key(Qt.Key_Return)
    assert app.focusWidget() is pane.folder
    for _ in range(3):
        refresh(driver)
    strip = app.listing.title.show_new if large else app.listing.new
    assert app.unseen == {a.id} and strip.isVisible() and driver.said.count("새로 확인이 필요합니다: 가") == 1
    QTest.mousePress(pane.folder, Qt.LeftButton)
    QTest.mouseRelease(pane.folder, Qt.LeftButton, Qt.NoModifier, OUTSIDE)
    refresh(driver)
    assert app.unseen == {a.id} and strip.isVisible() and opened == [], "not pressed after all"
    becomes(world, a, NORMAL), becomes(world, b, PROBLEM)
    refresh(driver)
    assert driver.under()[0] == "가" and app.unseen == {b.id}, "it stays, whatever else comes"
    becomes(world, a, PROBLEM)
    refresh(driver)
    assert app.unseen == {a.id, b.id}
    if look == "보기":
        driver.click(strip if large else strip.button)
    elif look == "row":
        driver.click_row("가")
    elif look == "mark":
        driver.click(pane.mark)
    elif look == "folder":
        driver.key(Qt.Key_Return)
    else:
        driver.click(pane.folder)
    assert app.unseen == {b.id} and strip.isVisible() and driver.under()[0] == "가"
    assert opened == ([a.folder] if "folder" in look else [])


def test_the_button_for_new_problems_keeps_the_keyboard(driver, world):
    rules = [judged(world, name, state) for name, state in (("가", PROBLEM), ("나", NORMAL), ("다", NORMAL))]
    driver.show_list()
    small(driver)
    app, listing = driver.app, driver.app.listing
    driver.click_row("다")
    becomes(world, rules[1], PROBLEM)
    refresh(driver)
    app.settings_button.setFocus(Qt.TabFocusReason)
    assert driver.key(Qt.Key_Tab) is listing.title.show_new
    place = listing.outer.verticalScrollBar().value()
    for _ in range(2):
        refresh(driver)
        assert app.focusWidget() is listing.title.show_new and listing.outer.verticalScrollBar().value() == place
    driver.key(Qt.Key_Return)
    assert driver.under()[0] == "나"


def test_the_name_can_be_seen_when_it_gets_the_keyboard(driver, world):
    rules = [judged(world, name, NORMAL) for name in ("가", "나", "다")]
    driver.show_list()
    driver.click_row("다")
    small(driver)
    app, listing = driver.app, driver.app.listing
    becomes(world, rules[0], PROBLEM), becomes(world, rules[1], PROBLEM)
    refresh(driver)
    listing.title.show_new.setFocus(Qt.TabFocusReason)
    driver.key(Qt.Key_Return)
    assert driver.key(Qt.Key_Tab) is listing.pane.next
    listing.outer.verticalScrollBar().setValue(listing.outer.verticalScrollBar().maximum())
    becomes(world, rules[1], NORMAL)
    refresh(driver)
    assert not listing.pane.next.isVisible() and app.focusWidget() is listing.pane.name
    assert seen(driver, listing.pane.name) and driver.under()[0] == "가"
    assert driver.key(Qt.Key_Backtab, Qt.ShiftModifier) is listing.table


def test_what_was_looked_at_is_not_new_any_more(driver, world):
    rules = [judged(world, name, NORMAL) for name in ("가", "나", "다", "라")]
    driver.show_list()
    driver.click_row("라")
    for rule in rules[:3]:
        becomes(world, rule, PROBLEM)
    refresh(driver)
    assert "새로 확인이 필요합니다: 가 외 2건" in driver.texts()
    driver.click_row("가")
    assert "새로 확인이 필요합니다: 나 외 1건" in driver.texts(), "seen"
    becomes(world, rules[1], NORMAL)
    refresh(driver)
    assert "새로 확인이 필요합니다: 다" in driver.texts(), "in order again"
    said = [text for text in driver.said if text.startswith("새로")]
    assert said == ["새로 확인이 필요합니다: 가 외 2건"], "nothing was added since"
    becomes(world, rules[1], PROBLEM)
    refresh(driver)
    assert driver.said[-1] in ("새로 확인이 필요합니다: 나 외 1건", "확인 필요 3건. 정상 1건") and driver.app.unseen == {2, 3}
    driver.press("설정")
    driver.press("목록")
    assert "새로 확인이 필요합니다: 나 외 1건" in driver.texts(), "still not seen"


def test_what_was_there_when_the_window_opened_is_not_new(driver, world):
    for name in ("가", "나"):
        judged(world, name, PROBLEM)
    driver.close()
    driver.open()
    assert driver.under()[0] == "가" and not driver.app.listing.new.isVisible() and driver.said == []


def test_nothing_is_called_new_while_checking_is_off_or_stopped(driver, world):
    rule = judged(world, "나", NORMAL)
    judged(world, "가", NORMAL)
    driver.show_list()
    driver.click_row("가")
    driver.tasks.clear()
    driver.watched()
    becomes(world, rule, PROBLEM)
    refresh(driver)
    assert not driver.app.listing.new.isVisible() and "이전 점검 결과" in driver.texts()
    assert driver.app.listing.title.detail.text() == "확인 필요 1건, 정상 1건. 오늘 09:01 이후 점검하지 않았습니다."
    assert not any(text.startswith("새로") for text in driver.said)


# --- the bands -----------------------------------------------------------------------

def test_the_bands_have_an_order(driver, world, tmp_path, monkeypatch):
    import toast
    monkeypatch.setattr(toast, "switched_off", lambda _: True)
    driver.app.auto.shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    rule = judged(world, "나", NORMAL)
    judged(world, "가", NORMAL)
    driver.show_list()
    driver.click_row("가")
    becomes(world, rule, PROBLEM)
    driver.watched()
    driver.app.notice = "저장함"
    driver.app.fill_list()
    listing = driver.app.listing
    shown = [band for band in listing.bands if band.isVisible()]
    assert shown == [listing.new, listing.notices, listing.saved] and [b.y() for b in shown] == sorted(b.y() for b in shown)
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append)
    driver.press("알림 설정 열기")
    assert opened == ["ms-settings:notifications"]
    driver.look("띠 셋")
    refresh(driver)
    assert not listing.saved.isVisible() and listing.notices.isVisible()


@pytest.mark.parametrize("busy", ["button", "popup"])
def test_nothing_moves_while_the_user_is_choosing_something(driver, world, monkeypatch, busy):
    """The band about the saved rule goes away, which moves the table, and new problems come: both wait."""
    rules = [judged(world, "나", NORMAL), judged(world, "가", NORMAL)]
    driver.show_list()
    driver.click_row("가")
    driver.app.notice = "저장함"
    driver.app.fill_list()
    name = {"button": "mouseButtons", "popup": "activePopupWidget"}[busy]
    listing = driver.app.listing
    with monkeypatch.context() as patch:
        patch.setattr(QApplication, name, staticmethod(lambda: Qt.LeftButton if busy == "button" else driver.app))
        becomes(world, rules[0], PROBLEM)
        driver.press("지금 점검") if busy == "popup" else driver.app.check_now()
        driver.settle()
        refresh(driver)
        driver.tasks.clear()  # switched off outside the window
        driver.watched()
        assert listing.saved.isVisible() and not listing.new.isVisible() and not listing.state.isVisible()
    refresh(driver)
    assert listing.state.isVisible() and names(driver)[0] == "나"


# --- the keyboard --------------------------------------------------------------------

def test_tab_goes_from_the_top_to_the_bottom(driver, world, monkeypatch, tmp_path):
    """C1: once through the table, however many rows it has."""
    import toast
    monkeypatch.setattr(toast, "switched_off", lambda _: True)
    driver.app.auto.shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    rules = many(world)[:3]
    driver.show_list()
    driver.watched()
    becomes(world, rules[1], PROBLEM), becomes(world, rules[2], UNKNOWN)
    refresh(driver)
    app, listing = driver.app, driver.app.listing
    pane = listing.pane
    whole = [app.add_button, app.check_button, app.settings_button, listing.new.button, listing.notices.button, listing.table,
             pane.next, pane.folder, pane.edit, pane.mark, app.switch]
    app.listing.setFocus()
    app.switch.setFocus()
    assert [driver.key(Qt.Key_Tab) for _ in range(12)] == [*whole, app.add_button]
    assert [driver.key(Qt.Key_Backtab, Qt.ShiftModifier) for _ in range(11)] == whole[::-1]
    for widget in whole:
        assert widget.accessibleName() or widget.text()
        widget.setFocus(Qt.TabFocusReason)
        driver.settle(0.02)
        assert app.ring.isVisible() == (widget is not listing.table), "the table marks its row instead"
    small(driver)
    app.settings_button.setFocus()
    assert driver.key(Qt.Key_Tab) is listing.title.show_new, "where everything scrolls it is in the title"
    assert [driver.key(Qt.Key_Tab) for _ in range(3)] == [listing.notices.button, listing.table, pane.next]


def test_where_the_part_under_the_table_scrolls_it_is_a_stop(driver, world):
    judged(world, "문제", PROBLEM, reason="아주 긴 까닭입니다. " * 60)
    driver.show_list()
    driver.app.resize(720, 489)
    driver.settle()
    pane, table = driver.app.listing.pane, driver.app.listing.table
    assert not driver.app.listing.one and pane.view.verticalScrollBar().maximum() > 0
    assert pane.folder.isVisible() and pane.folder.geometry().bottom() < pane.height(), "the buttons do not scroll"
    table.setFocus()
    assert driver.key(Qt.Key_Tab) is pane.view and pane.view.accessibleName()
    driver.key(Qt.Key_PageDown)
    assert pane.view.verticalScrollBar().value() > 0
    assert driver.key(Qt.Key_Tab) is pane.folder and driver.key(Qt.Key_Backtab, Qt.ShiftModifier) is pane.view
    judged(world, "또", PROBLEM)
    refresh(driver)
    driver.click(pane.next)
    assert pane.view.verticalScrollBar().value() == 0 and pane.view.focusPolicy() == Qt.NoFocus, "another rule, from its top"


def test_the_check_button_keeps_the_keyboard(driver, world, monkeypatch):
    """C2: and one check at a time."""
    judged(world, "문제", PROBLEM)
    driver.show_list()
    app, ran, real = driver.app, [], engine.run_check

    def slow(*args, **kw):
        ran.append(1)
        time.sleep(0.3)
        return real(*args, **kw)
    monkeypatch.setattr(engine, "run_check", slow)
    app.check_button.setFocus()
    QTest.keyClick(app.check_button, Qt.Key_Return)
    assert app.focusWidget() is app.check_button and app.check_button.text() == "점검 중..." and app.check_button.isEnabled()
    QTest.keyClick(app.check_button, Qt.Key_Return)
    driver.look("점검 중")
    driver.settle()
    assert ran == [1] and app.focusWidget() is app.check_button and app.check_button.text() == "지금 점검"
    app.check_now()
    app.settings_button.setFocus()
    driver.settle()
    assert ran == [1, 1] and app.focusWidget() is app.settings_button, "the user went elsewhere"


def test_the_keys_of_the_table(driver, world):
    """C4."""
    for i in range(30):
        judged(world, f"봇 {i:02}", PROBLEM if i < 3 else NORMAL)
    driver.show_list()
    table, pane = driver.app.listing.table, driver.app.listing.pane
    assert driver.app.focusWidget() is table

    def after(key):
        driver.key(key)
        assert driver.under()[0] == names(driver)[table.currentIndex().row()] and table.currentIndex().column() == 1
        return table.currentIndex().row()
    assert [after(k) for k in (Qt.Key_Down, Qt.Key_Down, Qt.Key_Up, Qt.Key_Right, Qt.Key_Left)] == [1, 2, 1, 1, 1]
    page = after(Qt.Key_PageDown) - 1
    assert page > 2 and after(Qt.Key_PageUp) == 1
    assert [after(k) for k in (Qt.Key_End, Qt.Key_Down, Qt.Key_Home, Qt.Key_Up)] == [29, 29, 0, 0]
    assert table.viewport().rect().contains(table.visualRect(table.currentIndex())), "scrolled into view"
    for enter in (Qt.Key_Return, Qt.Key_Enter):
        table.setFocus()
        assert driver.key(enter) is pane.folder
    assert driver.key(Qt.Key_Backtab, Qt.ShiftModifier) is pane.next
    assert driver.key(Qt.Key_Backtab, Qt.ShiftModifier) is table


@pytest.mark.parametrize("key", [Qt.Key_Down, Qt.Key_Space, Qt.Key_Return])
def test_without_a_chosen_row_the_keyboard_only_stands_on_the_first(driver, world, key):
    for name in ("가", "나"):
        judged(world, name, NORMAL)
    driver.show_list()
    table, pane = driver.app.listing.table, driver.app.listing.pane
    assert table.currentIndex().row() == 0 and driver.under() is None and driver.app.chosen is None
    refresh(driver)
    assert driver.under() is None and driver.app.focusWidget() is table
    driver.key(key)
    assert driver.under()[0] == "가" and driver.app.focusWidget() is table
    assert driver.key(Qt.Key_Return) is pane.folder


def test_the_keyboard_never_moves_a_row_that_cannot_be_seen(driver, world):
    for i in range(20):
        judged(world, f"봇 {i:02}", PROBLEM)
    driver.show_list()
    small(driver)
    listing = driver.app.listing
    driver.click_row("봇 01")
    assert not seen(driver, chosen_row(driver)) and driver.app.focusWidget() is listing.table, "at the part under the table"
    driver.key(Qt.Key_Down)
    assert driver.under()[0] == "봇 02" and seen(driver, chosen_row(driver))
    listing.show_pane()
    assert driver.key(Qt.Key_Return) is listing.pane.folder and seen(driver, listing.pane.folder)
    listing.pane.next.setFocus(Qt.TabFocusReason)
    for name in ("봇 03", "봇 04"):
        driver.key(Qt.Key_Space)
        assert driver.under()[0] == name and driver.app.focusWidget() is listing.pane.next and seen(driver, listing.pane.name)


@pytest.mark.parametrize("how", ["larger window", "smaller letters", "rules that went"])
def test_the_keyboard_leaves_the_name_when_it_is_no_stop_any_more(driver, world, how):
    """The name has it only where everything scrolls together."""
    rules = [judged(world, name, NORMAL) for name in ("가", "나", "다")]
    driver.show_list()
    driver.click_row("다")
    small(driver)
    app, listing = driver.app, driver.app.listing
    becomes(world, rules[0], PROBLEM)
    refresh(driver)
    listing.title.show_new.setFocus(Qt.TabFocusReason)
    driver.key(Qt.Key_Return)
    assert app.focusWidget() is listing.pane.name and app.ring.isVisible()
    if how == "larger window":
        app.resize(1200, 1000)
    elif how == "smaller letters":
        driver.text_size = 100
        theme.follow_windows(), app.restyle()
    else:
        for rule in rules:
            world.store.delete_rule(rule.id, world.time)
        refresh(driver)
    driver.settle()
    assert not listing.one and app.focusWidget() is (listing.pick if how == "rules that went" else listing.table)
    assert app.ring.isVisible() == (how == "rules that went")
    if how != "rules that went":
        assert driver.under()[0] == "가" and driver.key(Qt.Key_Tab) is listing.pane.folder


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize("row,keys", [
    (0, [Qt.Key_Up, Qt.Key_Home, Qt.Key_PageUp, Qt.Key_Left, Qt.Key_Right]), (29, [Qt.Key_Down, Qt.Key_End, Qt.Key_PageDown]),
    (12, [Qt.Key_Left, Qt.Key_Right])])
def test_a_key_that_stays_on_the_row_brings_it_back(driver, world, row, keys, large):
    for i in range(30):
        judged(world, f"봇 {i:02}", PROBLEM if i < 3 else NORMAL)
    driver.show_list()
    small(driver) if large else None
    listing, table = driver.app.listing, driver.app.listing.table
    driver.click_row(f"봇 {row:02}")
    bar, outer = table.verticalScrollBar(), listing.outer.verticalScrollBar()
    for key in keys:
        bar.setValue(0 if row > 15 else bar.maximum())
        outer.setValue(outer.maximum())
        away = bar.value()
        assert not table.viewport().rect().intersects(table.visualRect(table.currentIndex()))
        refresh(driver)
        becomes(world, world.store.rules()[5], NORMAL, f"새 까닭 {key}")
        refresh(driver)
        assert bar.value() == away and driver.app.focusWidget() is table, "the user scrolled there"
        driver.key(key)
        assert table.currentIndex().row() == row == names(driver).index(driver.under()[0])
        assert table.viewport().rect().contains(table.visualRect(table.currentIndex())) and seen(driver, chosen_row(driver))


def test_the_list_follows_a_row_only_from_where_it_was_seen(driver, world):
    """Rows above the chosen one come and go while the user looks at another part of the list."""
    rules = [judged(world, f"봇 {i:02}", NORMAL) for i in range(40)]
    driver.show_list()
    table = driver.app.listing.table
    bar = table.verticalScrollBar()
    driver.click_row("봇 30")
    bar.setValue(0)
    becomes(world, rules[35], PROBLEM)
    refresh(driver)
    assert table.currentIndex().row() == 31 and bar.value() == 0, "it moved, out of sight"
    driver.click_row("봇 30")
    marks = table.visualRect(table.currentIndex())
    assert table.viewport().rect().contains(marks)
    becomes(world, rules[30], PROBLEM)
    refresh(driver)
    assert table.currentIndex().row() == 0 and table.viewport().rect().contains(table.visualRect(table.currentIndex())), "seen before"
    bar.setValue(bar.maximum())
    driver.press("다음 문제")
    assert driver.under()[0] == "봇 35" and table.viewport().rect().contains(table.visualRect(table.currentIndex()))


def minimize(driver, on=True):
    driver.app.showMinimized() if on else driver.app.showNormal()
    driver.settle()
    assert driver.app.isMinimized() == on


def test_nothing_is_refreshed_while_the_window_is_minimized(driver, world, monkeypatch):
    a, b, c = (judged(world, name, state) for name, state in (("가", PROBLEM), ("나", NORMAL), ("다", NORMAL)))
    app = driver.app
    app.notice = "저장함"
    driver.show_list()
    driver.click_row("다")
    app.notice = "저장함"
    app.fill_list()
    minimize(driver)
    assert not app.refresh_timer.isActive()
    fills = []
    fill = app.fill_list
    monkeypatch.setattr(app, "fill_list", lambda *a, **k: (fills.append(1), fill(*a, **k)))
    becomes(world, a, NORMAL), becomes(world, b, PROBLEM)
    app._refresh(), app.update_page()
    app.check_now()
    driver.settle()
    assert fills == [] and driver.said == [] and not app.refresh_timer.isActive()
    minimize(driver, False)
    assert fills == [1] and app.refresh_timer.isActive(), "at once, and once"
    assert driver.said == ["새로 확인이 필요합니다: 나"] and app.listing.new.isVisible() and driver.under()[0] == "다"
    assert "저장함" in driver.texts(), "nobody could read it meanwhile"
    refresh(driver)
    assert len(driver.said) == 1 and "저장함" not in driver.texts()


@pytest.mark.parametrize("away", ["minimized", "behind", "settings", "form", "here"])
@pytest.mark.parametrize("large", [False, True])
def test_a_new_problem_of_the_chosen_rule_while_the_user_was_away(driver, world, monkeypatch, large, away):
    """Its row is chosen, but nobody saw the problem come. The number of problems is the same as before, too."""
    a, b = judged(world, "가", NORMAL), judged(world, "나", PROBLEM)
    app, listing = driver.app, driver.app.listing
    driver.show_list()
    small(driver) if large else None
    driver.click_row("가")
    listing.table.setFocus()
    assert driver.key(Qt.Key_Return) is listing.pane.folder and app.unseen == set()
    if away == "minimized":
        minimize(driver)
    elif away in ("settings", "form"):
        driver.press("설정") if away == "settings" else app.edit(a)
        driver.settle()
        assert app.page != "list"
    with monkeypatch.context() as patch:
        patch.setattr(app, "isActiveWindow", lambda: away != "behind")
        becomes(world, a, PROBLEM), becomes(world, b, NORMAL)
        refresh(driver)
        if away == "minimized":
            minimize(driver, False)
        elif away in ("settings", "form"):
            driver.press("목록" if away == "settings" else "취소")
    app.fill_list()
    driver.settle(0.02)
    strip = listing.title.show_new if large else listing.new.button
    if away == "here":
        assert app.unseen == set() and not strip.isVisible()
        return
    assert driver.under() == ("가", "문제 있음") and app.unseen == {a.id} and strip.isVisible()
    assert driver.said.count("새로 확인이 필요합니다: 가") == 1
    if away in ("minimized", "behind"):
        assert app.focusWidget() is listing.pane.folder and seen(driver, listing.pane.folder)
    driver.click(strip)
    assert app.unseen == set() and not strip.isVisible() and driver.under()[0] == "가"


def test_the_button_with_the_keyboard_stays_in_view_when_the_page_changes(driver, world):
    a, b = judged(world, "가", PROBLEM), judged(world, "나", NORMAL)
    driver.show_list()
    small(driver)
    listing, folder = driver.app.listing, driver.app.listing.pane.folder
    listing.table.setFocus()
    driver.key(Qt.Key_Return)
    assert seen(driver, folder)
    becomes(world, a, PROBLEM, "아주 긴 까닭입니다. " * 40), becomes(world, b, PROBLEM)
    refresh(driver)
    assert driver.app.focusWidget() is folder and seen(driver, folder)
    bar = listing.outer.verticalScrollBar()
    bar.setValue(0)
    assert not seen(driver, folder)
    refresh(driver)
    assert bar.value() == 0, "the user scrolled away from it"


def test_what_came_and_went_while_the_window_was_minimized(driver, world):
    a, b = judged(world, "가", PROBLEM), judged(world, "나", NORMAL)
    driver.show_list()
    minimize(driver)
    becomes(world, b, PROBLEM)
    driver.app._refresh()
    becomes(world, b, NORMAL)
    minimize(driver, False)
    assert driver.app.unseen == set() and driver.said == [] and not driver.app.listing.new.isVisible()
    minimize(driver)
    becomes(world, a, NORMAL), becomes(world, b, PROBLEM)
    minimize(driver, False)
    assert driver.app.unseen == {b.id} and driver.said == ["새로 확인이 필요합니다: 나"] and driver.app.listing.new.isVisible()
    minimize(driver), minimize(driver, False)
    assert len(driver.said) == 1 and driver.app.listing.new.isVisible(), "still not looked at, and not said again"


def test_the_settings_rest_while_the_window_is_minimized(driver, world):
    judged(world, "가", NORMAL)
    driver.show_list()
    driver.press("설정")
    minimize(driver)
    driver.app._refresh()
    world.store.set("last_check", at("09:06").isoformat())
    assert not driver.app.refresh_timer.isActive() and "마지막 점검 오늘 09:01" in driver.app.last_check.text()
    minimize(driver, False)
    assert driver.app.refresh_timer.isActive() and "09:06" in driver.app.last_check.text()


@pytest.mark.parametrize("size", [100, 200, 225])
@pytest.mark.parametrize("width", [720, 960])
def test_the_page_without_rules_leaves_room_for_the_scroll_bar(driver, world, size, width):
    driver.show_list()
    driver.text_size = size
    theme.follow_windows(), driver.app.restyle()
    driver.app.resize(width, 489)
    driver.settle()
    listing = driver.app.listing
    outer, content = listing.outer, listing.content
    assert content.width() == outer.viewport().width() and content.height() >= outer.viewport().height()
    assert outer.verticalScrollBar().isVisible() == (content.height() > outer.viewport().height())
    assert size > 100 or not outer.verticalScrollBar().isVisible()
    assert listing.empty.layout().totalHeightForWidth(content.width()) <= content.height()


def test_the_name_is_no_stop_of_the_tab_key(driver, world):
    for name in ("가", "나"):
        judged(world, name, PROBLEM)
    driver.show_list()
    pane = driver.app.listing.pane
    assert pane.name.focusPolicy() == Qt.NoFocus
    small(driver)
    assert pane.name.focusPolicy() == Qt.ClickFocus and pane.name.accessibleName() == "가, 문제 있음"
    driver.app.listing.table.setFocus(Qt.TabFocusReason)
    assert driver.key(Qt.Key_Tab) is pane.next


# --- a screen reader ------------------------------------------------------------------

def test_what_the_table_says(driver, world):
    mixed(world)
    driver.show_list()
    table = driver.app.listing.table
    said = QAccessible.queryAccessibleInterface(table)
    assert said.role() == QAccessible.Role.Table and said.text(QAccessible.Text.Name) == "규칙"
    cells = [said.child(i).text(QAccessible.Text.Name) for i in range(10)]  # each line begins with its hidden number
    assert cells[:5] == ["", "상태", "규칙", "결과", "다음 마감"]
    assert cells[5:] == ["", "문제 있음", f"문제 나, 문제 있음, {NO_FILE}, 다음 마감 내일 09:00", NO_FILE, "내일 09:00"]
    spoken = {row.name: row.spoken for row in driver.rows()}
    assert spoken["불가"].startswith("불가, 확인 불가, 불가_1.csv: 파일을 열 수 없습니다."), "nothing is left out"
    assert spoken["정상 가"].startswith("정상 가, 정상, 08:42 수정")
    pane = driver.app.listing.pane
    assert [b.accessibleName() for b in (pane.folder, pane.edit, pane.mark)] == [
        "문제 나 폴더 열기", "문제 나 수정", "문제 나 잘못된 알림으로 표시"]


def test_the_title_is_said_when_it_changes(driver, world):
    rule = judged(world, "가", NORMAL)
    driver.show_list()
    refresh(driver), refresh(driver)
    assert driver.said == []
    becomes(world, rule, PROBLEM)
    refresh(driver), refresh(driver)
    assert driver.said == ["새로 확인이 필요합니다: 가", "확인 필요 1건"]


def test_a_real_announcement_does_no_harm(world, monkeypatch):
    driver = Driver(world, monkeypatch.setattr)
    widgets.announce(driver.app, "들립니다")
    driver.settle()
    driver.close()


# --- what there is no room for -----------------------------------------------------------

def test_the_last_line_leaves_out_what_does_not_fit(driver, world):
    judged(world, "가", NORMAL)
    driver.show_list()
    app = driver.app
    assert app.auto_hint.isVisible() and app.last_check.text() == "마지막 점검 오늘 09:01"
    app.resize(720, 489)
    driver.text_size = 200
    theme.follow_windows(), app.restyle(), driver.settle()
    assert not app.auto_hint.isVisible() and app.last_check.text() == "마지막 점검 오늘 09:01"
    app.last_check.setText(""), app.resize(app.minimumWidth(), 489)
    driver.text_size = 225
    theme.follow_windows(), app.restyle(), driver.settle()
    assert app.last_check.text() in ("마지막 점검 오늘 09:01", "오늘 09:01") and not driver.cut_off()


def test_the_smallest_window_shows_four_rows_and_everything_about_the_rule(driver, world):
    for i in range(7):
        judged(world, f"봇 {i}", PROBLEM if i < 2 else NORMAL)
    driver.show_list()
    driver.app.resize(720, 489)
    driver.settle()
    table, pane = driver.app.listing.table, driver.app.listing.pane
    shown = table.viewport().height() / table.row_high()
    assert 4 < shown < 5 and 0.2 < shown % 1 < 0.8, "the last one is cut: there are more"
    assert pane.view.verticalScrollBar().maximum() == 0 and not table.isColumnHidden(3)
    driver.app.notice = "저장함"
    driver.app.fill_list()
    driver.settle()
    assert table.viewport().height() >= 2.5 * table.row_high() - 1 and not driver.app.listing.one


def test_the_next_deadline_moves_under_the_table(driver, world):
    judged(world, "가", PROBLEM)
    driver.show_list()
    table = driver.app.listing.table
    assert "다음 마감" not in driver.facts() and not table.isColumnHidden(3)
    small(driver)
    assert driver.facts()["다음 마감"] == "내일 09:00" and table.isColumnHidden(3)
    assert list(driver.facts()) == ["결과", "조치", "다음 마감", "최근 점검"]


STATES = {
    "문제": lambda world: mixed(world),
    "모두 정상": lambda world: [judged(world, f"정상 {i}", NORMAL) for i in range(3)],
    "대기": lambda world: [waiting(world, "가")],
    "마감 전": lambda world: [early(world, "가"), odd(world, "나")],
    "긴 이름": lambda world: [judged(world, "아침 매출 보고서를 만드는 이름이 아주 긴 봇입니다 정말로 아주 깁니다", PROBLEM,
                                 "가나다라마바사_" * 12 + ".csv: 필수 열이 없습니다. 없는 열: " + "거래처, " * 40) for _ in range(9)],
    "규칙 없음": lambda world: None,
}


@pytest.mark.parametrize("size", [100, 150, 200, 225])
@pytest.mark.parametrize("state", STATES)
def test_nothing_is_cut_off_at_any_text_size(driver, world, state, size):
    if state != "규칙 없음":
        world.write("x.csv", rows(1), at("08:00", 13))
    STATES[state](world)
    driver.show_list()
    driver.text_size = size
    theme.follow_windows(), driver.app.restyle(), driver.settle()
    driver.look(state)
    if state == "모두 정상":
        assert "모두 정상" in driver.texts() and driver.under() is None
    for known in (True, False):  # the bands of a stopped and of a switched off check
        if known:
            world.time = at("09:40")
        else:
            driver.tasks.clear()
            driver.watched()
        driver.show_list()
        driver.look(state)
        assert driver.app.listing.state.isVisible() == (state != "규칙 없음")


def test_every_state_in_the_colors_of_a_contrast_theme(driver, world):
    mixed(world)
    driver.show_list()
    driver.contrast = {5: "#000000", 8: "#ffffff", 13: "#8ee3f0", 14: "#263b50", 17: "#a6a6a6"}
    theme.follow_windows(), driver.app.restyle(), driver.settle()
    driver.look("대비 테마")
    picture = driver.app.grab().toImage()
    table = driver.app.listing.table
    colors = {picture.pixelColor(x, y).name() for y in range(0, picture.height(), 2) for x in range(0, picture.width(), 2)}
    assert {"#000000", "#ffffff", "#8ee3f0"} <= colors
    spot = table.viewport().mapTo(driver.app, QPoint(300, table.visualRect(table.currentIndex()).top() + 4))
    assert picture.pixelColor(spot).name() == "#8ee3f0"
    row = table.visualRect(table.currentIndex())
    corner = table.viewport().mapTo(driver.app, QPoint(0, row.top()))
    inside = {picture.pixelColor(x, corner.y() + dy).name() for x in range(16, 34) for dy in range(8, 27)}
    assert "#263b50" in inside and "#b42318" not in inside, "the picture has the two colors of a chosen row"
