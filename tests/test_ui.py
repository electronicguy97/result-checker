"""Clicks through the real window with a virtual clock and a fake Task Scheduler. test_scales.py looks at the sizes."""

import io
import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from qt_driver import Driver
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication

import engine
import files
import flow
import theme
import toast
import ui
import widgets
import windows
from conftest import at, exclusive_handle
from test_engine import excel, rows
from test_unpacking import packed
from widgets import Combo

SRC = Path(__file__).parent.parent / "src"


@pytest.fixture
def driver(world, monkeypatch):
    d = Driver(world, monkeypatch.setattr)
    yield d
    d.close()


REPORT = ui.App.report  # the driver puts its own in place of these
WINDOWS_SAYS = theme.windows_text_size, theme.windows_contrast
CONDITIONS, NAMES, SINCE = "conditions", "names", "since"  # the parts of the form that open
ONE_OFF = "한 번만 생성된 파일로 보입니다"


def test_first_time_user_makes_a_rule_and_turns_checking_on(driver, world):
    path = world.write("매출 보고서_2026-01-13.xlsx", excel(120), at("08:42", 13))
    world.write("매출 보고서_2026-01-12.xlsx", excel(118), at("08:41", 12))
    world.time = at("12:00", 13)
    first = driver.all_text()
    assert "Windows 알림으로 알립니다." in first and "계약서처럼 한 번만 만드는 파일은" in first
    assert "파일을 읽기만 하며 외부로 전송하지 않습니다." in first and "등록된 규칙 없음" in first
    assert [b.text() for b in driver.visible(type(driver.app.add_button))] == ["설정", "결과 파일 선택"], "one thing to do"
    assert not driver.app.switch.isVisible(), "nothing to switch on yet"
    assert not driver.app.listing.outer.verticalScrollBar().isVisible(), "nothing to scroll"
    driver.look("첫 화면")

    driver.example(path)
    app = driver.app
    assert "120행, 열: 날짜, 거래처, 매출" in driver.texts() and ONE_OFF not in driver.all_text()
    assert str(world.folder) in driver.texts() and app.name.text() == "매출 보고서" and app.name.isVisible()
    assert all(d.isChecked() for d in app.days) and (app.hour.currentText(), app.minute.currentText()) == ("09", "00")
    assert "첫 마감" in driver.texts() and "내일 09:00. 저장한 뒤에 생성된 파일부터 점검합니다." in driver.texts()
    assert "최근 수정 기록" in driver.texts() and "1월 13일 (화) 08:42, 1월 12일 (월) 08:41" in driver.texts()
    assert "최근 08:40쯤 수정됐습니다." in driver.all_text() and "매출 보고서_*.xlsx, 파일 2개" in driver.texts()
    assert "행보다 적으면 문제로 표시" not in driver.all_text(), "settings with a good default stay folded"
    assert not app.status.isVisible() and not app.head.isVisible()
    driver.look("마감 설정")
    driver.press("다음")

    assert "매일 09:00까지 새 파일이 있는지 점검합니다." in driver.texts() and "통과" in driver.texts()
    assert "자동 점검을 켜시겠습니까?" in driver.texts() and "PC가 꺼져 있으면" in driver.all_text()
    driver.look("저장 전 확인")
    assert driver.tasks == {}, "nothing may be registered before the user says so"
    driver.press("저장 후 자동 점검 켜기")
    assert driver.tasks == {"시험용": []} and driver.app.switch.isChecked()
    assert "'매출 보고서' 규칙을 저장했습니다." in driver.texts() and driver.under() == ("매출 보고서", "첫 마감 전")
    assert "첫 마감 대기 중" in driver.texts() and driver.rows()[0].result == "내일 09:00 마감 예정"
    driver.look("저장 직후 목록")

    world.write("매출 보고서_2026-01-14.xlsx", excel(121), at("08:42"))
    world.time = at("08:45")
    driver.press("지금 점검")
    assert "모두 정상" in driver.texts() and "마지막 점검 오늘 08:45" in driver.texts()
    [row] = driver.rows()
    assert (row.result, row.word) == ("08:42 수정, 121행: 매출 보고서_2026-01-14.xlsx", "정상")
    assert "새 파일, 빈 파일 아님" in driver.facts()["점검한 조건"], "the user saved this rule: it stays chosen"
    assert driver.facts()["최근 점검"] == "08:45 (09:00 마감)" and row.due == "내일 09:00"
    assert driver.find("폴더 열기") and driver.find("수정") and "조치" not in driver.facts()
    driver.look("고른 줄")
    driver.press("자동 점검 켜짐")  # the switch, off without a question
    assert driver.tasks == {} and "자동 점검을 켜야 점검이 시작됩니다. 켠 뒤에는 창을 닫아도 됩니다." in driver.texts()
    assert driver.rows()[0].due == "없음" and driver.facts()["다음 마감"] == "없음 (자동 점검 꺼짐)"
    assert driver.under()[0] == "매출 보고서", "the row stays chosen"


def test_the_title_of_the_window_says_the_version(driver, world):
    import words
    title = "결과 확인 도구 " + words.VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", words.VERSION)
    assert "등록된 규칙 없음" in driver.texts() and driver.app.windowTitle() == title, "the list without rules"
    path = world.write("매출_1.csv", rows(5), at("08:42", 13))
    rule = world.rule("매출_*.csv", example=str(path))
    driver.show_list()
    assert driver.find("지금 점검") and driver.app.windowTitle() == title
    driver.app.edit(rule)
    driver.settle()
    assert "규칙 수정" in driver.texts() and driver.app.windowTitle() == title
    assert words.VERSION not in driver.all_text(), "in one place only"
    # what Windows and earlier versions know the program by has no number
    assert (windows.TASK_NAME, toast.NAME, toast.APP_ID) == ("결과 확인 도구 자동 점검", "결과 확인 도구", "ResultChecker")
    found = [p.name for p in SRC.glob("*.py") if words.VERSION in p.read_text(encoding="utf-8")]
    assert found == ["words.py"], "written once"


def test_saving_without_automatic_checking_leaves_it_off(driver, world):
    path = world.write("매출_1.csv", rows(5), at("08:42", 13))
    driver.example(path)
    driver.press("계속 진행")
    driver.press("저장만 하기")
    assert len(world.store.rules()) == 1 and driver.tasks == {}
    assert {"자동 점검 꺼짐.", "자동 점검 꺼짐", "점검 기록 없음"} <= set(driver.texts())
    assert driver.rows()[0].due == "없음"
    driver.look("자동 점검을 켜지 않은 목록")
    driver.press("자동 점검 켜기")
    assert driver.tasks == {"시험용": []} and driver.app.switch.isChecked()


def test_a_failure_to_turn_on_keeps_the_rule_and_shows_off(driver, world, monkeypatch):
    def refuse(name, args):
        raise OSError("거부됨")
    monkeypatch.setattr(windows, "enable_task", refuse)
    driver.example(world.write("매출_1.csv", rows(5), at("08:42", 13)))
    driver.press("계속 진행")
    driver.app.save(True)
    until = time.monotonic() + 10
    while not driver.errors and time.monotonic() < until:
        driver.qt.processEvents()
        time.sleep(0.01)
    assert "거부됨" in str(driver.errors.pop()[1])
    driver.settle()
    assert len(world.store.rules()) == 1 and "자동 점검 꺼짐" in driver.texts() and not driver.app.switch.isChecked()


def test_the_window_works_without_the_system_folder(world, monkeypatch):
    """Switching fails as it does when Windows refuses; the window opens, and checks and records go on."""
    def unknown(name):
        raise OSError("시스템 폴더 없음")
    real = {name: getattr(windows, name) for name in ("enable_task", "disable_task", "task_enabled")}
    monkeypatch.setattr(windows, "system_program", unknown)
    driver = Driver(world, monkeypatch.setattr)
    for name, function in real.items():
        monkeypatch.setattr(windows, name, function)
    world.rule("매출_*.csv", name="매출 봇")
    driver.close()
    driver.open()
    try:
        for switch, shown in ((driver.app.turn_on, "자동 점검 꺼짐"), (driver.app.turn_off, "자동 점검")):
            switch()
            until = time.monotonic() + 10
            while not driver.errors and time.monotonic() < until:
                driver.qt.processEvents()
                time.sleep(0.01)
            assert "시스템 폴더 없음" in str(driver.errors.pop()[1])
            driver.watched()
            assert shown in driver.all_text() and not driver.app.auto.switching
        world.write("매출_1.csv", b"", at("08:50"))
        assert [state for state, _ in world.check(at("09:01"))] == ["문제 있음"]
        driver.show_list()
        assert driver.rows()[0].result == "빈 파일입니다(0바이트)."
    finally:
        driver.close()


def test_the_start_menu_shortcut_comes_and_goes_with_checking(driver, world, tmp_path, monkeypatch):
    menu = tmp_path / "시작 메뉴"
    menu.mkdir()
    driver.app.auto.shortcut = shortcut = toast.Shortcut(str(menu), "ResultChecker.Test")
    path = world.write("매출_20260113.csv", rows(5), at("08:42", 13))
    driver.example(path)
    driver.press("계속 진행")
    assert "시작 메뉴에 \"결과 확인 도구\"를 추가합니다." in driver.all_text() and not os.listdir(menu)
    driver.press("저장 후 자동 점검 켜기")
    assert os.listdir(menu) == ["결과 확인 도구.lnk"]
    assert "규칙을 저장했습니다. 시작 메뉴에 \"결과 확인 도구\"를 추가했습니다." in driver.all_text()
    driver.look("바로 가기 안내")
    driver.press("자동 점검 켜짐")
    assert os.listdir(menu) == [] and "추가했습니다" not in driver.all_text()

    def refuse(*_):
        raise OSError("no")
    with monkeypatch.context() as patch:
        patch.setattr(toast, "write", refuse)
        driver.press("자동 점검 켜기")
    assert driver.app.auto.on and os.listdir(menu) == [], "checking goes on without the shortcut"
    assert toast.read(shortcut) is None


def test_a_missing_shortcut_is_made_when_the_window_opens(driver, world, tmp_path):
    import ui
    shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    world.rule("a_*.csv")
    for on in (False, True):
        driver.close()
        if on:
            driver.tasks["시험용"] = []
        driver.app = ui.App(str(world.folder.parent / "data"), "시험용", [], world, shortcut)
        driver.app.show()
        driver.settle()
        assert (toast.read(shortcut) is not None) == on == ("추가했습니다" in driver.all_text())


NOTICES_OFF = "Windows 설정에서 알림이 꺼져 있습니다. 문제가 있어도 알림이 표시되지 않습니다."


def test_the_list_says_when_notifications_are_switched_off(driver, world, tmp_path, monkeypatch):
    off, asked = [True], []
    monkeypatch.setattr(toast, "switched_off", lambda app_id: (asked.append(app_id), off[0])[1])
    world.rule("a_*.csv")
    driver.tasks["시험용"] = []
    driver.show_list()
    driver.watched()
    assert asked == [] and NOTICES_OFF not in driver.texts(), "a program without a sender of its own does not know"
    driver.app.auto.shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    driver.watched()
    assert set(asked) == {"ResultChecker.Test"} and driver.texts().count(NOTICES_OFF) == 1
    driver.look("알림 꺼짐")
    off[0] = False
    driver.watched()
    assert NOTICES_OFF not in driver.texts(), "switched on again"
    off[0] = True
    driver.watched()
    driver.press("자동 점검 켜짐")
    driver.watched()
    assert NOTICES_OFF not in driver.texts(), "without automatic checking there are none to miss"


def test_a_slow_answer_about_notifications_does_not_hold_the_window(driver, world, tmp_path, monkeypatch):
    asked = []

    def slow(_):
        asked.append(time.monotonic())
        time.sleep(1.5)
        return True
    monkeypatch.setattr(toast, "switched_off", slow)
    driver.app.auto.shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    world.rule("a_*.csv")
    driver.tasks["시험용"] = []
    longest, until = 0, time.monotonic() + 1.2
    while time.monotonic() < until:
        started = time.monotonic()
        driver.settle(0.01)
        longest = max(longest, time.monotonic() - started)
    assert len(asked) == 1 and longest < 0.5 and "자동 점검 켜짐" in driver.texts(), "one question at a time"
    driver.settle(1)


def test_switching_outside_the_window_is_noticed(driver, world):
    driver.example(world.write("매출_1.csv", rows(5), at("08:42", 13)))
    driver.press("계속 진행")
    driver.tasks["시험용"] = []
    driver.watched()
    assert "자동 점검이 켜져 있습니다." in driver.all_text() and "자동 점검을 켜시겠습니까?" not in driver.texts()
    driver.press("저장")
    assert "자동 점검 켜짐" in driver.texts()
    driver.tasks.clear()
    driver.watched()
    assert "자동 점검 꺼짐" in driver.texts()
    world.store.set("last_check", at("09:00", 12).isoformat())  # long ago, before it was switched off
    driver.tasks["시험용"] = []
    driver.watched()
    assert "자동 점검 켜짐" in driver.texts() and "자동 점검 중단됨" not in driver.texts()


def test_one_off_file_is_pointed_out_but_can_be_used(driver, world):
    path = world.write("거래처 목록.xlsx", excel(3), at("08:42", 13))
    driver.example(path)
    assert ONE_OFF + "." in driver.texts() and "\"문제 있음\"으로 표시됩니다" in driver.all_text()
    assert "1월 13일 (화) 08:42 (1회)" in driver.texts()
    driver.look("한 번만 만들어진 파일")
    driver.click(driver.app.days[6])
    driver.app.hour.setCurrentText("10")
    other = world.write("매출_2026-01-13.csv", rows(5), at("08:42", 13))
    world.write("매출_2026-01-12.csv", rows(4), at("08:42", 12))
    driver.example(other)
    assert ONE_OFF not in driver.all_text() and driver.find("다음")
    assert driver.app.hour.currentText() == "10" and not driver.app.days[6].isChecked(), "answers stay when the file changes"
    driver.example(path)
    driver.press("계속 진행")
    assert ONE_OFF in driver.all_text()
    driver.press("저장만 하기")
    [rule] = world.store.rules()
    assert rule.example == str(path) and rule.time == "10:00" and rule.days == [0, 1, 2, 3, 4, 5]


def test_every_day_and_weekdays(driver, world):
    driver.example(world.write("매출_1.csv", rows(5), at("08:42", 13)))
    driver.press("평일만")
    assert [d.isChecked() for d in driver.app.days] == [True] * 5 + [False] * 2
    driver.press("매일")
    assert all(d.isChecked() for d in driver.app.days)


def test_going_back_asks_for_the_file_again_and_keeps_the_answers(driver, world):
    path = world.write("매출_1.csv", rows(5), at("08:42", 13))
    other = world.write("주문_1.csv", rows(5), at("08:42", 13))
    driver.pick = ["", other]
    driver.example(path)
    driver.press("평일만")
    driver.press("이전")
    assert driver.app.page == "setup" and driver.app.draft.example == str(path), "nothing picked: the form stays"
    driver.press("이전")
    assert driver.app.draft.example == str(other) and not driver.app.days[6].isChecked()
    driver.press("취소")
    assert "등록된 규칙 없음" in driver.texts() and driver.app.draft is None


def change_every_condition(driver):
    """Other answers than the usual ones to everything that is asked about a table."""
    app = driver.app
    for key in ("columns", "banned", "check_nonempty", "allow_same", "min_rows", "words", "bot_errors", "push"):
        app.vars[key].setChecked(not app.vars[key].isChecked())
    app.boxes["banned"].setPlainText("실패")
    app.boxes["words"].setPlainText("합계")
    app.hour.setCurrentText("07")
    driver.press("평일만")


@pytest.mark.parametrize("way", ["이전", "다른 파일 선택", "while it is read"])
def test_a_new_rule_takes_only_the_deadline_along_to_another_file(driver, world, monkeypatch, way):
    from store import Rule
    first = world.write("가_1.csv", "price,item\n1,2\n", at("08:42", 13))
    second = world.write("나_1.csv", "time,id\n3,4\n", at("08:42", 13))
    driver.example(first)
    driver.fold(CONDITIONS)
    if way == "while it is read":
        go, read = driver.hold(), files.read_bytes
        monkeypatch.setattr(files, "read_bytes", lambda path: go.wait(10) and read(path))
        driver.app.use_example(str(second))
        driver.app.vars["columns"].setChecked(True)
        driver.app.vars["check_nonempty"].setChecked(False)
        driver.app.vars["push"].setChecked(True)
        go.set()
        driver.settle()
    else:
        change_every_condition(driver)
        driver.pick = [second]
        driver.press(way)
        driver.settle()
        assert driver.app.draft.example == str(second) and driver.app.hour.currentText() == "07" and [day.isChecked() for day in driver.app.days] == [True] * 5 + [False] * 2
    assert driver.app.boxes["columns"].toPlainText().split() == ["time", "id"] and driver.app.vars["push"].isChecked()
    driver.click(driver.app.next_buttons[0])
    assert "실패" not in driver.texts() and "통과" in driver.texts()
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    usual = Rule("", "", "")
    for name in ("columns", "banned", "words", "min_rows", "check_new", "check_nonempty", "allow_same", "source", "source_sheet"):
        assert getattr(saved, name) == getattr(usual, name), name
    assert saved.push and saved.name.startswith("나") and saved.kind == "csv"


@pytest.mark.parametrize("meanwhile", ["fold", "fold twice", "the other file again", "the other file twice", "answer", "all"])
@pytest.mark.parametrize("known", [False, True])
def test_the_answers_for_one_file_never_get_to_another_that_is_read(driver, world, monkeypatch, meanwhile, known):
    first = world.write("가_1.csv", "price,item\n1,2\n", at("08:42", 13))
    second = world.write("나_1.csv", "time,id\n3,4\n", at("08:42", 13))
    app = driver.app
    if known:
        app.edit(world.rule("가_*.csv", name="봇", example=str(first)))
        driver.settle()
    else:
        driver.example(first)
    driver.fold(CONDITIONS)
    app.vars["columns"].setChecked(True)
    app.vars["check_nonempty"].setChecked(False)
    app.vars["banned"].setChecked(True)
    app.boxes["banned"].setPlainText("from A")
    reading = Reading(driver, monkeypatch)
    app.use_example(str(second))
    assert reading.started.wait(5)
    if "fold" in meanwhile or meanwhile == "all":
        for _ in range(1 + ("twice" in meanwhile)):
            click(driver, driver.part(CONDITIONS))
            assert app.body.findChild(QAbstractButton, "fold-" + NAMES) and ("price" in app.draft.columns)
    if "other" in meanwhile or meanwhile == "all":
        for _ in range(1 + ("twice" in meanwhile)):
            app.use_example(str(second))
    if meanwhile in ("answer", "all"):
        app.vars["push"].setChecked(True)
        app.hour.setCurrentText("12")
        app.boxes["banned"].setPlainText("from A, too")
    assert app.draft.example == str(first) and "가_1.csv" in driver.texts(), "still the form of the first"
    reading.finish()
    assert app.draft.example == str(second) and "나_1.csv" in driver.texts() and "1행, 열: time, id" in driver.all_text()
    driver.click(app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.name, saved.pattern, saved.example) == ("봇" if known else "나_1", "나_1.csv", str(second))
    if known:  # its conditions stay, whatever file shows them
        assert saved.columns == ["price", "item"] and not saved.check_nonempty and any("from A" in word for word in saved.banned)
    else:
        assert saved.columns == [] and saved.check_nonempty and not any("from A" in word for word in saved.banned)
    if meanwhile in ("answer", "all"):
        assert saved.push and saved.time == "12:00"


@pytest.mark.parametrize("which", ["the same file again", "a rule that is there already"])
def test_the_conditions_stay_where_the_rule_stays(driver, world, which):
    first = world.write("가_1.csv", "price,item\n1,2\n", at("08:42", 13))
    second = world.write("나_1.csv", "price,item\n3,4\n", at("08:42", 13))
    if which == "the same file again":
        driver.example(first)
    else:
        driver.app.edit(world.rule("가_*.csv", example=str(first)))
        driver.settle()
    change_every_condition(driver)
    driver.app.use_example(str(first if which == "the same file again" else second))
    driver.settle()
    driver.app.keep_all()
    draft = driver.app.draft
    assert (draft.columns, draft.check_nonempty, draft.allow_same, draft.words, draft.min_rows, draft.push) == (
        ["price", "item"], False, True, ["합계"], 1, True) and "실패" in draft.banned


@pytest.mark.parametrize("way", ["at once", "another one meanwhile", "after a reading that failed", "while it is read"])
@pytest.mark.parametrize("sheet", ["실적", "(첫 번째 시트)", None])
def test_the_same_file_again_keeps_every_answer(driver, world, monkeypatch, sheet, way):
    """Nothing begins anew: not its name, the names it looks for, its kind or the sheet, which may be the second one."""
    import openpyxl
    app = driver.app
    if sheet:
        path = world.folder / "기록_20260113.xlsx"
        book = openpyxl.Workbook()
        book.active.title = "기준"
        for row in excel(1):
            book.active.append(row)
        book.create_sheet(sheet)
        book.save(path)
    else:
        path = world.write("기록_20260113.csv", rows(5), at("08:42", 13))
    other = world.write("나_1.csv", rows(5), at("08:42", 13))
    driver.example(path)
    driver.fold(NAMES)
    if sheet:
        app.sheet.choose(sheet)
        app.sheet.activated.emit(app.sheet.currentIndex())
        driver.settle()
    else:
        choose_kind(driver, "일반 파일")
    app.name.setText("내 규칙")
    app.pattern.setText("기록_2026*")
    app.hour.setCurrentText("12")
    if way == "at once":
        driver.pick = [path]
        driver.press("이전")
    elif way == "another one meanwhile":
        reading = Reading(driver, monkeypatch)
        app.use_example(str(other))
        assert reading.started.wait(5)
        app.minute.setCurrentText("35")
        app.use_example(str(path).upper())
        reading.finish()
    elif way == "after a reading that failed":
        release = exclusive_handle(path)
        driver.example(path)
        assert "다른 프로그램에서 사용 중인 파일입니다." in driver.all_text()
        release()
        driver.example(path)
    else:
        app.use_example(str(path))
        app.name.setText("이름")
        app.name.setText("내 규칙")
        driver.settle()
    draft = app.draft
    assert (draft.example, app.name.text(), app.pattern.text(), app.kind.value(), app.sheet.value()) == (
        str(path), "내 규칙", "기록_2026*", "excel" if sheet else "file", sheet or "")
    driver.click(app.next_buttons[0])
    assert ("실패" in driver.texts()) == bool(sheet), "the second sheet is empty"
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.name, saved.pattern, saved.kind, saved.sheet) == ("내 규칙", "기록_2026*", "excel" if sheet else "file", sheet or "")
    assert saved.time == ("12:35" if way == "another one meanwhile" else "12:00")


def test_a_rule_is_added_without_another_page(driver, world):
    path = world.write("매출_1.csv", rows(5), at("08:42", 13))
    world.rule("a_*.csv", name="가")
    driver.pick = ["", path]
    driver.show_list()
    driver.press("규칙 추가")
    assert driver.app.page == "list" and driver.rows()
    driver.press("규칙 추가")
    assert driver.app.page == "setup" and driver.app.draft.example == str(path)


def test_folded_settings_are_kept(driver, world):
    path = world.write("매출 보고서_2026-01-13.xlsx", excel(120), at("08:42", 13))
    world.write("매출 보고서_2026-01-12.xlsx", excel(118), at("08:41", 12))
    world.time = at("12:00", 13)
    driver.example(path)
    app = driver.app
    driver.fold(NAMES)
    assert app.pattern.text() == "매출 보고서_*.xlsx" and app.kind.currentText() == "엑셀" and app.name.text() == "매출 보고서"
    assert "이름 조건에 맞는 파일 2개" in driver.texts() and app.found.count() == 2 and app.sheet.isVisible()
    driver.fold(CONDITIONS)
    assert app.vars["check_new"].isChecked() and app.vars["check_nonempty"].isChecked()
    assert not app.vars["min_rows"].isChecked() and app.min_rows.text() == "120"
    assert app.boxes["columns"].toPlainText().split() == ["날짜", "거래처", "매출"]
    assert app.boxes["banned"].toPlainText() == "" and not app.vars["banned"].isChecked()
    assert app.vars["bot_errors"].isChecked() and "AI 봇 오류 문구 점검" in driver.texts()
    assert '"$schema", "properties", PENDING_DELIVERY_NOTICE' in driver.all_text(), "the help says what is looked for"
    assert "다른 오류 문구는 찾지 않습니다." in driver.all_text()
    driver.press("행 수가")
    app.min_rows.setText("130")
    driver.press("필수 열이 하나라도")
    driver.press("봇이 휴대폰, 메신저")
    driver.fold(SINCE)
    driver.look("자세한 설정")
    driver.press("다음")
    assert "실패" in driver.texts() and "120행으로 최소 130행보다 적습니다." in driver.texts()
    assert "130행 미만" in driver.all_text() and "선택한 파일의 내용만 점검한 결과입니다." in driver.all_text()
    driver.look("미리 점검 실패")
    driver.press("이전")
    app.min_rows.setText("100")
    driver.press("다음")
    assert "통과" in driver.texts()
    driver.press("다시 점검")
    assert "통과" in driver.texts()
    driver.press("저장만 하기")
    [rule] = world.store.rules()
    assert rule.push and rule.min_rows == 100 and rule.columns == ["날짜", "거래처", "매출"]
    assert driver.facts()["외부 알림"].startswith("도착: 확인 불가"), "the saved rule is the chosen one"


def test_change_links_go_to_the_right_field(driver, world):
    world.write("결과_20260112.xlsx", excel(4), at("08:50", 12))
    driver.example(world.write("결과_20260113.xlsx", excel(5), at("08:50", 13)))
    app = driver.app
    for row, field, opened in (
            ("이름", lambda: app.name, set()), ("마감", lambda: app.days[0], set()), ("파일", lambda: app.pattern, {NAMES}),
            ("점검할 시트", lambda: app.sheet, {NAMES}), ("문제 판정 조건", lambda: app.vars["check_new"], {CONDITIONS}),
            ("표 조건", lambda: app.min_rows, {CONDITIONS})):
        driver.press("다음")
        app.unfolded.clear()
        assert app.links[row].accessibleName() == f"{row} {app.links[row].text()}"
        driver.click(app.links[row])
        assert "마감 설정" in driver.texts() and app.focusWidget() is field() and field().isVisible()
        assert app.unfolded == opened
    driver.press("다음")
    driver.press("이전")
    assert app.focusWidget() is app.body


@pytest.mark.parametrize("folder", ["C:\\봇", "C:\\" + "아주 긴 이름의 폴더 " * 9 + "끝"])
def test_the_link_of_the_file_is_right_after_it(driver, world, folder):
    driver.example(world.write("매출 보고서를 만드는 봇_1.csv", rows(5), at("08:42", 13)))
    driver.app.draft = replace(driver.app.draft, folder=folder)
    driver.app.show_confirm()
    driver.settle()
    for size, width in ((100, 720), (100, 960), (100, 1300), (200, 720), (225, 1300)):
        come_back(driver, size)
        driver.app.resize(width, 700)
        driver.settle()
        [name] = [text for text in driver.visible(driver.Text) if text.text() == driver.app.draft.pattern]
        [where] = [text for text in driver.visible(driver.Text) if text.text() == folder]
        link = driver.app.links["파일"]
        left = {part: part.mapTo(driver.app, QPoint(0, 0)).x() for part in (name, where, link)}
        beside = left[where] > left[name]
        last = where if beside else name
        assert 0 < left[link] - (left[last] + last.sizeHint().width()) <= 16, "no room is left between"
        if width == 1300 and size == 100:
            assert beside == (folder == "C:\\봇")
    driver.look("파일 줄")


def test_kind_change_keeps_the_other_answers(driver, world):
    driver.example(world.write("결과_20260113.csv", rows(5), at("08:50", 13)))
    app = driver.app
    app.hour.setCurrentText("11")
    app.kind.setCurrentText("일반 파일")
    app.kind_changed()
    driver.settle()
    assert app.draft.kind == "file" and app.hour.currentText() == "11" and "텍스트 파일" in driver.texts()


def test_wheel_over_the_time_does_not_change_it(driver, world):
    driver.example(world.write("결과_20260113.csv", rows(5), at("08:50", 13)))
    driver.app.resize(720, 489)
    driver.settle()
    hour = driver.app.hour
    spot = QPointF(hour.mapTo(driver.app, hour.rect().center()))
    QTest.wheelEvent(driver.app.windowHandle(), spot, QPoint(0, -120))
    driver.settle()
    assert driver.app.hour.currentText() == "09" and driver.app.scroll.verticalScrollBar().value() > 0


def three_states(world):
    world.rule("정상_*.csv", name="주문 정리 봇", push=True, min_rows=3, columns=["거래처"])
    world.rule("문제_*.csv", name="아침 매출 보고서를 만드는 이름이 아주 긴 봇입니다 정말로 아주 깁니다")
    world.rule("깨짐.xlsx", name="재고 엑셀 봇", push=True)
    world.write("정상_1.csv", rows(120), at("08:42"))
    world.write("깨짐.xlsx", b"broken", at("08:42"))


def test_list_states_stalled_band_edit_and_false_alarm(driver, world):
    three_states(world)
    driver.tasks["시험용"] = []
    world.check(at("09:01"))
    world.time = at("09:05")
    driver.watched()
    driver.show_list()
    assert [row.word for row in driver.rows()] == ["문제 있음", "확인 불가", "정상"]
    assert "확인 필요 2건" in driver.texts() and "정상 1건" in driver.texts() and "마지막 점검 오늘 09:01" in driver.texts()
    assert "자동 점검 중단됨." not in driver.texts()
    assert "봇이 실행됐는지 확인하세요." in driver.facts()["조치"] and driver.facts()["최근 점검"] == "09:01 (09:00 마감)"
    assert "다음 마감" not in driver.facts() and {row.due for row in driver.rows()} == {"내일 09:00"}
    assert [(row.picture, row.ink, row.style) for row in driver.rows()] == [
        ("state-problem", "bad", "name_row"), ("state-unknown", "unknown", "name_row"), ("state-normal", "text", "body")]
    assert driver.rows()[1].result == "엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다.", "without the file name"
    driver.look("목록 세 가지 상태")
    driver.press("다음 문제")
    assert "파일을 직접 열어 확인하세요." in driver.facts()["조치"]
    assert driver.facts()["결과"] == "깨짐.xlsx: 엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다."
    assert driver.under() == ("재고 엑셀 봇", "확인 불가") and driver.app.listing.pane.name.mark == "unknown"
    assert not driver.app.listing.pane.mark.isVisible(), "only a problem can be a false alarm"
    driver.press("다음 문제")

    name = driver.under()[0]
    driver.press("잘못된 알림으로 표시")
    assert driver.under() == (name, "문제 있음 (잘못된 알림으로 표시됨)") and "확인 필요 1건" in driver.texts()
    assert [row.name for row in driver.rows()][1] == name and driver.rows()[1].picture == "check"
    assert driver.rows()[1].result.startswith("잘못된 알림으로 표시됨. 09:00까지")
    assert "같은 알림이 반복되면" in driver.facts()["조치"]
    driver.press("표시 취소")
    assert "잘못된 알림으로 표시됨" not in driver.all_text() and "확인 필요 2건" in driver.texts()

    world.time = at("09:21")  # 16 minutes after it was switched on
    driver.show_list()
    assert "자동 점검 중단됨." in driver.texts() and "이전 점검 결과" in driver.texts()
    assert "점검이 중단되었습니다" in driver.texts() and "확인 필요 2건, 정상 1건" in driver.texts()
    driver.look("점검 중단 띠")

    rule = world.store.rules()[0]
    rule.example = str(world.folder / "정상_1.csv")
    world.store.save_rule(rule, world.time, [])
    driver.show_list()
    driver.click_row("주문 정리 봇")
    driver.press("수정")
    assert ONE_OFF not in driver.all_text(), "it has already made a new file"
    assert "규칙 수정" in driver.texts() and "이전" not in driver.texts()
    driver.app.name.setText("주문 정리 봇 2")
    driver.press("다음")
    driver.press("저장")
    saved = world.store.rules()[0]
    assert saved.name == "주문 정리 봇 2" and saved.push and saved.min_rows == 3 and saved.columns == ["거래처"]
    assert saved.created_at == rule.created_at and saved.schedule_from == rule.schedule_from


def test_a_doubtful_name_is_shown_before_anything_else(driver, world):
    for i in (1, 2, 3):
        path = world.write(f"x{i}.csv", rows(i), at("08:42", 10 + i))
    driver.example(path)
    app = driver.app
    assert app.pattern.text() == "x3.csv" and app.pattern.isVisible() and app.found.count() == 1
    assert "파일 이름을 확인하세요" in driver.texts()
    assert app.pattern.mapTo(app, QPoint(0, 0)).y() < app.days[0].mapTo(app, QPoint(0, 0)).y()
    driver.look("파일 이름 확인")
    app.pattern.setText("x*.csv")
    driver.settle()
    assert app.found.count() == 3
    driver.press("다음")
    assert "1월 11일 (일) 08:42  x1.csv" in driver.texts() and "이름이 맞는 파일" in driver.texts()
    driver.press("저장만 하기")
    driver.press("수정")
    assert "파일 이름을 확인하세요" not in driver.texts() and not app.pattern.isVisible()
    assert app.draft.pattern == "x*.csv", "a saved condition stays as it is"


def test_step_3_shows_the_files_and_what_is_not_checked(driver, world):
    for day in range(1, 14):
        path = world.write(f"매출_202601{day:02}.csv", rows(day), at("08:42", day))
    driver.example(path)
    assert "파일 이름을 확인하세요" not in driver.texts() and not driver.app.pattern.isVisible()
    driver.press("다음")
    assert "오늘 08:42  매출_20260113.csv" in driver.texts() and "외 8개" in driver.texts()
    assert "꺼짐. 행이나 열이 빠져도 알리지 않습니다." in driver.texts()
    assert "글자 수 한도로 잘린 칸 없음" in driver.all_text()
    assert 'AI 봇 오류 문구("$schema", "properties", PENDING_DELIVERY_NOTICE) 없음' in driver.all_text()
    driver.look("저장 전 파일 목록")
    driver.click(driver.app.links["표 조건"])
    assert driver.app.focusWidget() is driver.app.min_rows
    driver.press("행 수가")
    driver.press("다음")
    assert "꺼짐. 행이나 열이 빠져도" not in driver.all_text()


def test_a_problem_before_the_deadline_stands_out(driver, world):
    world.rule("a*.csv", name="정상 봇"), world.rule("b*.csv", name="빈 파일 봇"), world.rule("c*.csv", name="기다리는 봇")
    world.write("a.csv", rows(5), at("08:30"))
    world.write("b.csv", b"", at("08:30"))
    driver.tasks["시험용"] = []
    world.check(at("08:40"))
    world.time = at("08:41")
    driver.watched()
    driver.show_list()
    assert "마감 전 문제 1건" in driver.texts() and "정상 1건, 대기 중 1건" in driver.texts()
    assert driver.under() == ("빈 파일 봇", "마감 전, 문제 발견") and driver.app.listing.pane.name.mark == "unknown"
    assert [row.name for row in driver.rows()] == ["빈 파일 봇", "기다리는 봇", "정상 봇"]
    assert (driver.rows()[0].picture, driver.rows()[0].result) == ("state-early", "마감 전 문제: 빈 파일입니다(0바이트).")
    assert driver.facts()["참고"] == "아직 확정되지 않았습니다. 오늘 09:00 마감에 판정합니다."
    assert not driver.app.listing.pane.mark.isVisible(), "it is not judged yet"
    driver.look("마감 전 문제")


def test_a_file_of_another_kind_stands_out(driver, world):
    world.rule("재고.csv", name="재고 봇")
    world.write("재고.csv", rows(5), at("08:30"))
    example = world.write("매출_20260113.csv", rows(1), at("08:00", 13))
    world.rule("매출_*.csv", name="매출 봇", example=str(example))
    world.write("매출_환불_20260114.csv", rows(6), at("08:30"))
    driver.tasks["시험용"] = []
    world.check(at("08:40"))
    world.time = at("08:41")
    driver.watched()
    driver.show_list()
    first, second = driver.rows()
    assert (first.name, first.word, first.ink, first.picture) == ("매출 봇", "정상, 파일 이름 확인", "unknown", "state-unknown")
    assert first.result == "파일 이름 확인: 다른 종류의 파일일 수 있습니다: 매출_환불_20260114.csv"
    assert (second.word, second.ink) == ("정상", "text")
    assert "파일 이름 확인 1건" in driver.texts() and "정상 1건" in driver.texts() and "모두 정상" not in driver.all_text()
    assert driver.under()[0] == "매출 봇" and "이 봇의 파일인지 확인하세요." in driver.facts()["조치"]
    assert driver.facts()["결과"].split("\n") == [
        "다른 종류의 파일일 수 있습니다: 매출_환불_20260114.csv", "08:30 수정, 6행: 매출_환불_20260114.csv"]
    driver.look("다른 종류의 파일")


def test_a_bot_that_ran_twice_is_asked_about(driver, world):
    world.write("백업_20260112_0844.csv", rows(3), at("08:44", 12))
    world.write("백업_20260113_0915.csv", rows(4), at("09:15", 13))
    driver.example(world.write("백업_20260113_0829.csv", rows(5), at("08:29", 13)))
    assert driver.app.pattern.text() == "백업_*.csv" and driver.app.pattern.isVisible() and driver.app.found.count() == 3
    assert "파일 이름을 확인하세요" in driver.texts()


def test_a_failure_found_by_hand_can_be_seen_and_marked(driver, world):
    from test_flow import failed_then_passed
    world.check, check = lambda when: [("문제 있음", ""), ("정상", "")] if when == at("09:01") else check(when), world.check
    rule = failed_then_passed(world)
    world.check, world.time = check, at("09:01")
    driver.tasks["시험용"] = []
    driver.watched()
    driver.show_list()
    driver.press("지금 점검")
    assert "확인 필요 1건" in driver.texts() and "모두 정상" not in driver.texts() and driver.under()[1] == "문제 있음"
    driver.look("가려지지 않는 실패")
    driver.press("잘못된 알림으로 표시")
    assert world.store.last_result(rule.id, at("09:02"))["false_alarm_at"] and not world.last()["false_alarm_at"]
    assert "모두 정상" in driver.texts()


def test_checking_again_after_the_deadline(driver, world):
    world.rule("a*.csv", name="잠긴 봇")
    unlock = exclusive_handle(world.write("a.csv", rows(5), at("08:30")))
    try:
        driver.tasks["시험용"] = []
        world.check(at("09:01"))
        world.time = at("09:02")
        driver.watched()
        driver.show_list()
        [row] = driver.rows()
        assert (row.word, row.due, row.picture) == ("다시 점검 중", "내일 09:00", "state-waiting")
        assert "다시 점검 중 1건" in driver.texts() and driver.under() is None, "nothing to do about it"
        driver.click_row("잠긴 봇")
        assert "10분 안에 판정하지 못하면" in driver.facts()["참고"]
        driver.look("다시 점검 중")
    finally:
        unlock()


def test_open_folder(driver, world, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda *how: opened.append(how))
    world.rule("문제_*.csv")
    world.check(at("09:01"))
    driver.show_list()
    world.folder.with_name(world.folder.name + ".exe").write_bytes(b"")
    driver.press("폴더 열기")
    assert opened == [(str(world.folder) + os.sep, "explore")], "nothing that a program of the same name answers to"
    rule = world.store.rules()[0]
    rule.folder += " 없음"
    world.store.save_rule(rule, world.time, [])
    driver.show_list()
    button = driver.find("폴더 열기")
    QTest.mouseClick(button, Qt.LeftButton)
    assert "폴더를 열 수 없습니다." in str(driver.errors.pop()[1]) and len(opened) == 1


def test_the_settings_have_a_page_of_their_own(driver, world, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda path, *how: opened.append(path))
    world.rule("a_*.csv")
    driver.show_list()
    driver.press("설정")
    app, text = driver.app, driver.all_text()
    assert "방해 금지 설정" in text and "Qt(LGPLv3)" in text and "PC가 꺼져 있으면" in text and "끄면 삭제됩니다." in text
    assert not app.settings_button.isVisible() and not app.add_button.isVisible() and app.switch.isVisible()
    assert app.focusWidget() is app.body
    driver.look("설정")
    app.alive.setCurrentText("07:30")
    app.alive.activated.emit(app.alive.currentIndex())
    assert world.store.get("alive_time") == "07:30"
    driver.press("알림 설정 열기")
    assert opened == ["ms-settings:notifications"]
    driver.press("라이선스 보기")
    assert Path(opened[1]).name == "licenses"
    driver.press("목록")
    assert app.page == "list" and app.focusWidget() is app.listing.table


def test_the_settings_follow_the_notifications_of_windows(driver, world, tmp_path, monkeypatch):
    off = [True]
    monkeypatch.setattr(toast, "switched_off", lambda _: off[0])
    world.rule("a_*.csv")
    driver.tasks["시험용"] = []
    driver.app.auto.shortcut = toast.Shortcut(str(tmp_path), "ResultChecker.Test")
    driver.press("설정")
    driver.watched()
    assert NOTICES_OFF in driver.texts()
    driver.look("설정, 알림 꺼짐")
    off[0] = False
    driver.watched()
    assert NOTICES_OFF not in driver.texts() and "알림 설정 열기" in driver.texts(), "the way there stays"
    off[0] = True
    driver.watched()
    driver.press("자동 점검 켜짐")
    assert NOTICES_OFF not in driver.texts(), "without automatic checking nobody asks Windows"


def test_a_record_with_the_old_wording_looks_natural(driver, world):
    three_states(world)
    world.rule("옛_*.csv", name="옛 대기")
    world.check(at("09:01"))
    with world.store.db:
        for rule_id, reason, checked in (
                (1, "08:42에 새 파일, 120행: 정상_1.csv", "새로 만들어짐, 비어 있지 않음, 꼭 있어야 할 열 거래처"),
                (2, "09:00까지 새 파일 없음(가장 최근 파일은 1월 13일 (화) 08:42)", ""),
                (3, "엑셀 파일을 열 수 없음(깨졌거나 암호가 걸림): 깨짐.xlsx", "")):
            world.store.db.execute("UPDATE results SET reason=?, checked=? WHERE rule_id=?", (reason, checked, rule_id))
        world.store.db.execute("DELETE FROM results WHERE rule_id=4")
        world.store.db.execute("UPDATE rules SET waiting='마감이 지났지만 다시 확인함. 파일이 아직 바뀌는 중: 옛_1.csv' WHERE id=4")
    world.time = at("09:05")
    driver.show_list()
    assert {row.name: row.result for row in driver.rows()} == {
        "아침 매출 보고서를 만드는 이름이 아주 긴 봇입니다 정말로 아주 깁니다": "09:00까지 새 파일 없음(가장 최근 파일은 1월 13일 (화) 08:42)",
        "재고 엑셀 봇": "엑셀 파일을 열 수 없음(깨졌거나 암호가 걸림): 깨짐.xlsx", "주문 정리 봇": "08:42에 새 파일, 120행: 정상_1.csv",
        "옛 대기": "마감이 지났지만 다시 확인함. 파일이 아직 바뀌는 중: 옛_1.csv"}
    driver.click_row("주문 정리 봇")
    assert driver.facts()["점검한 조건"].startswith("새로 만들어짐, 비어 있지 않음")
    driver.look("옛 문구가 섞인 목록")


def test_late_result_and_missed_deadline_on_screen(driver, world):
    world.rule("늦음_*.csv", name="늦게 나온 봇")
    world.rule("빠짐_*.csv", name="PC가 꺼져 있던 봇")
    world.write("늦음_1.csv", rows(5), at("09:03"))
    world.write("빠짐_1.csv", rows(5), at("08:50"))
    last = world.store.rules()[1]
    world.time = at("09:06")
    engine._settle(world.store, world.store.rules()[0], engine._snapshot_or_empty(world.store.rules()[0]), at("09:06"))
    engine._settle(world.store, last, engine._snapshot_or_empty(last), at("10:00"))
    world.store.set("last_check", at("10:00").isoformat())
    world.time = at("10:01")
    driver.show_list()
    assert "늦게 생성됐습니다. 수정 시각: 09:03" in driver.rows()[0].result and driver.rows()[1].word == "정상 (늦게 점검)"
    assert "마감을 늦추세요" in driver.facts()["조치"]
    driver.look("늦은 결과")


def test_hint_that_the_deadline_may_be_too_early(driver, world):
    path = world.write("알림_1.txt", "배포가 끝났습니다", at("09:20", 13))
    world.time = at("12:00", 13)
    driver.example(path)
    assert "선택한 파일은 09:20에 수정됐고 마감은 09:00입니다." in driver.all_text()
    driver.look("마감 안내")
    driver.app.hour.setCurrentText("10")
    driver.settle()
    assert "마감을 늦추세요" not in driver.all_text()
    driver.press("계속 진행")
    driver.press("저장만 하기")
    assert world.store.rules()[0].time == "10:00"


def test_question_when_the_result_is_already_out(driver, world):
    path = world.write("매출_1.csv", rows(5), at("08:50"))
    world.time = at("08:55")
    driver.example(path)
    driver.press("계속 진행")
    assert "이번 마감의 결과 파일이 이미 있습니다. 점검을 시작할 마감을 선택하세요." in driver.texts()
    assert driver.app.skip.isChecked()
    driver.look("이미 나온 결과")
    driver.press("저장만 하기")
    assert driver.under()[1] == "다음 마감부터 점검" and "정상" not in driver.texts()
    assert "오늘 09:00 마감은 판정하지 않습니다" in driver.rows()[0].result
    driver.look("다음 마감부터 점검")
    world.check(at("09:01", 15))
    world.time = at("09:02", 15)
    driver.show_list()
    assert driver.under()[1] == "문제 있음" and "다음 마감부터 점검" not in driver.all_text()


def test_question_can_be_answered_with_this_deadline(driver, world):
    path = world.write("매출_1.csv", rows(5), at("08:50"))
    world.time = at("08:45")
    driver.example(path)
    driver.press("계속 진행")
    assert "이미 있습니다" not in driver.all_text()
    world.time = at("08:55")  # the result came out while this page was open
    driver.press("저장만 하기")
    assert world.store.rules() == [] and "결과 파일이 이미 있습니다" in driver.all_text()
    assert "마감 정보가 변경되었습니다." in driver.all_text()
    driver.press("이번 마감(오늘 09:00)부터")
    driver.press("저장만 하기")
    assert world.store.rules()[0].skipped == "" and driver.under()[1] == "첫 마감 전"


class Saving:
    """Saving that waits until the test lets it go on."""

    def __init__(self, driver, monkeypatch, error=None):
        self.go, self.calls, save = driver.hold(), [], flow.save

        def slow(*args):
            self.calls.append(args)
            assert self.go.wait(10)
            if error:
                raise error
            return save(*args)
        monkeypatch.setattr(flow, "save", slow)


def pump(driver, seconds=0.1):
    """Like settle, but does not wait for the background work."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        driver.qt.processEvents()
        time.sleep(0.003)


def may_be_pressed(driver):
    app = driver.app
    parts = [*app.links.values(), *app.starts, *(b for b in driver.visible(QAbstractButton) if app.foot.isAncestorOf(b))]
    assert len(parts) >= 9, "the links, both choices and the buttons at the bottom"
    return {part.isEnabled() for part in parts}


def already_out(driver, world):
    """The page before saving, with the question about the file that is there already."""
    path = world.write("매출_1.csv", rows(5), at("08:50"))
    world.time = at("08:55")
    driver.example(path)
    driver.press("계속 진행")
    driver.settle()


@pytest.mark.parametrize("choice,skipped", [("다음 마감(", at("09:00").isoformat()), ("이번 마감(", "")])
@pytest.mark.parametrize("outside", [False, True])
def test_a_rule_is_saved_once_and_as_chosen(driver, world, monkeypatch, choice, skipped, outside):
    already_out(driver, world)
    saving = Saving(driver, monkeypatch)
    app = driver.app
    driver.press(choice)
    chosen = [radio.isChecked() for radio in app.starts]
    button = app.next_buttons[0]
    for _ in range(2):
        QTest.mouseClick(button, Qt.LeftButton)
    app.save(False), app.save(True)  # whatever else could ask for it
    if outside:
        driver.tasks["시험용"] = []
        driver.wait(lambda: "자동 점검이 켜져 있습니다. 저장하면 이 규칙도 점검합니다." in driver.texts())
        assert app.next_buttons[0] is not button, "the buttons were made anew"
    assert may_be_pressed(driver) == {False}
    for radio in app.starts:
        QTest.mouseClick(radio, Qt.LeftButton)
    for link in app.links.values():
        QTest.mouseClick(link, Qt.LeftButton)
    pump(driver)
    assert app.page == "confirm" and [radio.isChecked() for radio in app.starts] == chosen
    saving.go.set()
    driver.settle()
    assert len(saving.calls) == 1 and [rule.skipped for rule in world.store.rules()] == [skipped]
    assert driver.under() == ("매출_1", "다음 마감부터 점검" if skipped else "첫 마감 전") and app.switch.isChecked() == outside


def test_a_failure_to_save_leaves_everything_as_it_was(driver, world, monkeypatch):
    already_out(driver, world)
    saving = Saving(driver, monkeypatch, OSError("디스크가 가득 찼습니다"))
    app = driver.app
    driver.press("이번 마감(")
    app.next_buttons[0].setFocus()
    driver.qt.processEvents()
    QTest.keyClick(app.next_buttons[0], Qt.Key_Space)
    assert may_be_pressed(driver) == {False}
    saving.go.set()
    driver.wait(lambda: driver.errors)
    assert "가득 찼습니다" in str(driver.errors.pop()[1])
    driver.settle()
    assert app.page == "confirm" and world.store.rules() == [] and may_be_pressed(driver) == {True}
    assert [radio.isChecked() for radio in app.starts] == [False, True] and app.focusWidget() is app.next_buttons[0]


def test_a_test_that_stops_in_between_leaves_nothing_to_the_next(world, monkeypatch):
    """What waits for a test must not fail ten seconds later, in another one."""
    driver = Driver(world, monkeypatch.setattr)
    already_out(driver, world)
    saving, before = Saving(driver, monkeypatch), threading.active_count()
    QTest.mouseClick(driver.app.next_buttons[0], Qt.LeftButton)
    driver.wait(lambda: saving.calls)
    driver.close()  # as the fixture does, whatever happened
    assert driver.pending == 0 and driver.errors == [] and threading.active_count() <= before and len(world.store.rules()) == 1


def test_the_page_before_saving_says_that_it_is_trying(driver, world, monkeypatch):
    go, trying = driver.hold(), engine.test_example
    monkeypatch.setattr(engine, "test_example", lambda rule: go.wait(10) and trying(rule))
    driver.example(world.write("매출_1.csv", rows(5), at("08:42", 13)))
    QTest.mouseClick(driver.app.next_buttons[0], Qt.LeftButton)
    driver.wait(lambda: "점검 중..." in driver.texts())
    again = driver.app.links["미리 점검"]
    assert driver.app.page == "confirm" and not again.isEnabled() and driver.app.next_buttons[0].isEnabled()
    go.set()
    driver.settle()
    assert "점검 중..." not in driver.texts() and "통과" in driver.texts() and again.isEnabled()
    assert any(text.startswith("점검한 조건: ") for text in driver.texts())


def test_the_first_deadline_is_not_shown_for_a_wrong_answer(driver, world):
    driver.example(world.write("매출_1.csv", rows(5), at("08:42", 13)))
    app = driver.app
    assert app.first_row.isVisible()
    days = [box for box in driver.visible(QAbstractButton) if box.accessibleName().endswith("요일")]
    for box in days:
        if box.isChecked():
            driver.click(box)
    assert len(days) == 7 and not app.first_row.isVisible() and app.late_hint.text() == ""
    driver.press("평일만")
    assert app.first_row.isVisible()


def test_delete_asks_first(driver, world, monkeypatch):
    path = world.write("매출_1.csv", rows(5), at("08:50", 12))
    world.rule("매출_*.csv", name="잘못 만든 규칙", example=str(path))
    world.check(at("09:01"))
    world.time = at("09:02")
    driver.tasks["시험용"] = []
    driver.watched()
    answers, asked = [False, True], []
    monkeypatch.setattr(driver.app, "ask", lambda *a: (asked.append(a), answers.pop(0))[1])
    driver.show_list()
    driver.press("수정")
    driver.look("규칙 수정과 삭제")
    driver.press("규칙 삭제")
    assert len(world.store.rules()) == 1 and "규칙 수정" in driver.texts()
    assert "잘못 만든 규칙" in asked[0][0] and "점검 기록은 삭제되지 않습니다" in asked[0][1]
    driver.press("규칙 삭제")
    assert world.store.rules() == [] and path.exists()
    assert "등록된 규칙 없음" in driver.texts(), "the list stays reachable to turn automatic checking off"
    driver.look("규칙이 없는 목록")
    driver.press("자동 점검 켜짐")
    assert driver.tasks == {}
    assert not driver.app.switch.isVisible() and driver.app.focusWidget() is driver.app.listing.pick


def test_the_question_has_a_safe_default(driver, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append((box.defaultButton().text(), box.escapeButton().text())))
    assert driver.app.ask("지울까요?", "", "삭제") is False and shown == [("취소", "취소")]


def test_text_from_outside_is_never_formatted(driver, world, monkeypatch):
    from PySide6.QtWidgets import QLabel, QMessageBox
    name, seen = "<b>매출</b> <img src='x'>", []

    def look(widget):
        labels = [label for label in widget.findChildren(QLabel) if label.text()]
        assert labels and all(label.textFormat() == Qt.PlainText for label in labels)
        assert not any(widget.toolTip() for widget in widget.findChildren(QLabel))
        seen.append("\n".join(label.text() for label in labels))
    monkeypatch.setattr(QMessageBox, "exec", look)
    driver.app.ask(f"'{name}' 규칙을 삭제하시겠습니까?", name, "삭제")
    REPORT(driver.app, OSError, OSError(name))
    example = world.write("결과_1.csv", rows(3), at("08:50", 13))
    world.rule("a*.csv", name="처음", folder=str(world.other))
    driver.tasks["시험용"] = []
    driver.watched()
    rule = world.rule("결과*.csv", name=name, columns=[name], sheet=name, example=str(example))
    driver.show_list()
    driver.click_row("처음")
    world.write("결과_2.csv", rows(4), at("08:50"))
    world.check(at("09:01"))
    driver.app.update_page()
    driver.settle()
    look(driver.app)  # the band
    assert "새로 확인이 필요합니다: " + name in seen[-1]
    driver.click_row(name)
    [row] = [row for row in driver.rows() if row.id == rule.id]
    assert row.name == name and row.result == f"필수 열이 없습니다. 없는 열: {name}." and f"{name}, 문제 있음, 결과_2.csv: 필수" in row.spoken
    look(driver.app)  # the part under the table
    model = driver.app.listing.table.model()
    assert model.data(model.index(0, 1), Qt.ToolTipRole) is None and model.headerData(1, Qt.Horizontal, Qt.ToolTipRole) is None
    driver.press("수정")
    look(driver.app)
    driver.press("다음")
    look(driver.app)
    driver.press("취소")
    driver.press("수정")
    driver.press("규칙 삭제")
    assert all(name in text for text in seen) and len(seen) == 7


def two_sheets(world, name, when):
    import openpyxl
    book = openpyxl.Workbook()
    book.active.title = "요약"
    book.create_sheet("실적")
    for sheet in book:
        for row in excel(3):
            sheet.append(row)
    path = world.folder / name
    book.save(path)
    os.utime(path, (when.timestamp(),) * 2)
    return path


@pytest.mark.parametrize("example", ["readable", "locked", "deleted", "broken", "renamed sheet"])
def test_editing_a_rule_keeps_its_sheet(driver, world, example):
    path = two_sheets(world, "기록_13.xlsx", at("08:50", 13))
    rule = world.rule("기록_*.xlsx", name="기록 봇", example=str(path), sheet="실적")
    release = exclusive_handle(path) if example == "locked" else lambda: None
    if example == "deleted":
        path.unlink()
    elif example == "broken":
        path.write_bytes(b"broken")
    elif example == "renamed sheet":
        world.write(path.name, excel(3), at("08:50", 13))  # its only sheet is "요약"
    try:
        driver.app.edit(rule)
        driver.settle()
        assert "'실적' 시트" in driver.all_text(), "shown while the part is folded"
        driver.fold(NAMES)
        assert driver.app.sheet.isVisible() and driver.app.sheet.currentText() == "실적"
        driver.look("시트 유지")
        driver.app.minute.setCurrentText("05")
        driver.click(driver.app.next_buttons[0])
        assert "점검할 시트" in driver.texts() and "실적" in driver.texts(), "said once more before saving"
        driver.look("시트 확인")
        driver.press("저장만 하기")
    finally:
        release()
    [saved] = world.store.rules()
    assert (saved.sheet, saved.time) == ("실적", "09:05")


@pytest.mark.parametrize("choice,sheet", [("요약", "요약"), ("(첫 번째 시트)", "")])
def test_the_user_can_still_choose_another_sheet(driver, world, choice, sheet):
    path = two_sheets(world, "기록_13.xlsx", at("08:50", 13))
    rule = world.rule("기록_*.xlsx", name="기록 봇", example=str(path), sheet="실적")
    driver.app.edit(rule)
    driver.settle()
    driver.fold(NAMES)
    assert [driver.app.sheet.itemText(i) for i in range(driver.app.sheet.count())] == ["(첫 번째 시트)", "요약", "실적"]
    driver.app.sheet.setCurrentText(choice)
    driver.app.sheet.activated.emit(driver.app.sheet.currentIndex())
    driver.settle()
    driver.click(driver.app.next_buttons[0])
    assert choice in driver.texts()
    driver.press("저장만 하기")
    assert world.store.rules()[0].sheet == sheet


def test_another_example_file_keeps_the_sheet(driver, world):
    rule = world.rule("기록_*.xlsx", name="기록 봇", example=str(world.folder / "기록_12.xlsx"), sheet="실적")
    driver.app.edit(rule)
    driver.settle()
    driver.example(two_sheets(world, "기록_13.xlsx", at("08:50", 13)))
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    assert world.store.rules()[0].sheet == "실적"


def source_rule(world, name="원본.xlsx"):
    """A rule that compares with the second sheet of a workbook."""
    source = two_sheets(world, name, at("08:00", 13))
    os.replace(source, world.other / name)
    example = world.write("결과_20260113.csv", rows(5), at("08:50", 13))
    return world.rule("결과_*.csv", name="비교 봇", example=str(example), source=str(world.other / name), source_sheet="실적")


@pytest.mark.parametrize("source", ["readable", "renamed sheet", "locked", "deleted"])
def test_editing_a_rule_keeps_the_sheet_of_its_source(driver, world, source):
    rule = source_rule(world)
    path, release = world.other / "원본.xlsx", lambda: None
    if source == "renamed sheet":
        world.write(path.name, excel(3), at("08:00", 13), world.other)  # its only sheet is "요약"
    elif source == "locked":
        release = exclusive_handle(path)
    elif source == "deleted":
        path.unlink()
    try:
        driver.app.edit(rule)
        driver.settle()
        driver.fold(CONDITIONS)
        assert driver.app.source_sheet.currentText() == "실적"
        assert ("'실적' 시트가 없습니다." in driver.app.source_label.text()) == (source == "renamed sheet")
        driver.look("원본 시트")
        driver.app.minute.setCurrentText("05")
        driver.click(driver.app.next_buttons[0])
        assert ("원본 파일에 '실적' 시트가 없습니다." in driver.all_text()) == (source == "renamed sheet")
        driver.press("저장만 하기")
    finally:
        release()
    [saved] = world.store.rules()
    assert (saved.source_sheet, saved.source, saved.time) == ("실적", rule.source, "09:05")


@pytest.mark.parametrize("choice,sheet", [("요약", "요약"), ("(첫 번째 시트)", "")])
def test_the_user_can_choose_another_sheet_of_the_source(driver, world, choice, sheet):
    rule = source_rule(world)
    world.write("원본.xlsx", excel(3), at("08:00", 13), world.other)
    driver.app.edit(rule)
    driver.settle()
    driver.fold(CONDITIONS)
    combo = driver.app.source_sheet
    combo.setCurrentText(choice)
    driver.settle()
    assert "시트가 없습니다" not in driver.app.source_label.text(), "that was about the other choice"
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    assert world.store.rules()[0].source_sheet == sheet


def confusing(world, name, sheet="(첫 번째 시트)"):
    """A workbook whose second sheet has the name that stands for the first one, and is empty."""
    import openpyxl
    book = openpyxl.Workbook()
    book.active.title = "기준"
    for row in excel(1):
        book.active.append(row)
    book.create_sheet(sheet)
    path = world.other / name
    book.save(path)
    os.utime(path, (at("08:42", 13).timestamp(),) * 2)
    return path


@pytest.mark.parametrize("index,saved", [(0, ""), (1, "기준"), (2, "(첫 번째 시트)")])
def test_a_sheet_that_is_called_the_first_sheet(driver, world, index, saved):
    path = confusing(world, "결과_1.xlsx")
    driver.example(path)
    app = driver.app
    if NAMES not in app.unfolded:
        driver.fold(NAMES)
    assert len({app.sheet.itemText(i) for i in range(3)}) == 3, "each looks different"
    app.sheet.setCurrentIndex(index)
    app.sheet.activated.emit(index)
    driver.settle()
    assert driver.app.sheet.currentIndex() == index and driver.app.draft.sheet == saved
    driver.fold(CONDITIONS)
    app.use_source(str(path))
    app.source_sheet.setCurrentIndex(index)
    assert "없습니다" not in app.source_label.text()
    app.use_source(str(path))
    assert app.source_sheet.currentIndex() == index, "the same choice for another source"
    driver.click(app.next_buttons[0])
    driver.settle()
    assert ("통과" in driver.texts()) == (index < 2)
    driver.press("저장만 하기")
    [rule] = world.store.rules()
    assert (rule.sheet, rule.source_sheet) == (saved, saved)
    app.edit(rule)
    driver.settle()
    assert app.sheet.currentIndex() == index == app.source_sheet.currentIndex()
    driver.click(app.next_buttons[0])
    driver.press("저장만 하기")
    assert (world.store.rules()[0].sheet, world.store.rules()[0].source_sheet) == (saved, saved)


def test_a_time_that_cannot_be_chosen(driver, world):
    """Only something else than this window can have saved it."""
    path = world.write("결과_1.csv", rows(5), at("08:42", 13))
    driver.app.edit(world.rule("결과_*.csv", example=str(path), time="10:07"))
    driver.settle()
    assert (driver.app.hour.value(), driver.app.minute.value(), driver.app.draft.time) == ("10", "00", "10:00")


def test_a_lost_sheet_that_is_called_the_first_sheet(driver, world):
    path = confusing(world, "원본.xlsx", "다른 이름")
    example = confusing(world, "결과_1.xlsx", "다른 이름")
    driver.app.edit(world.rule("결과_*.xlsx", folder=str(world.other), example=str(example), sheet="(첫 번째 시트)",
                               source=str(path), source_sheet="(첫 번째 시트)"))
    driver.settle()
    app = driver.app
    assert app.sheet.currentIndex() == 3 and app.source_sheet.currentIndex() == 3
    assert "'(첫 번째 시트)' 시트가 없습니다." in app.source_label.text()
    app.source_sheet.setCurrentIndex(0)
    assert "없습니다" not in app.source_label.text()


def test_another_source_file_keeps_the_sheet(driver, world):
    rule = source_rule(world)
    new = two_sheets(world, "원본 2.xlsx", at("08:00", 13))
    driver.app.edit(rule)
    driver.settle()
    driver.fold(CONDITIONS)
    driver.app.use_source(str(new))
    driver.settle()
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.source, saved.source_sheet) == (str(new), "실적")


def test_input_mistakes_are_explained_where_they_are(driver, world):
    path = world.write("결과_20260113.csv", rows(5), at("08:50", 13))
    world.write("결과_20260112.csv", rows(4), at("08:50", 12))
    driver.example(path)
    app = driver.app

    def said(text, key, field):
        driver.press("다음")
        [message] = [t for t in app.errors.values() if t.isVisible()]
        assert message is app.errors[key] and text in message.text() and app.focusWidget() is field
        top = message.mapTo(app, QPoint(0, 0)).y()
        assert 0 < top < app.foot.y(), "scrolled into view"
    app.name.setText(" ")
    said("규칙 이름과 파일 이름을 입력하세요.", "name", app.name)
    assert not app.pattern.isVisible() and "결과_*.csv, 파일 2개" in driver.texts(), "nothing is wrong in that part"
    app.name.setText("봇")
    app.pattern.setText(" ")
    said("규칙 이름과 파일 이름을 입력하세요.", "pattern", app.pattern)
    driver.fold(NAMES)
    assert "규칙 이름과 파일 이름을 입력하세요." in driver.texts(), "said in place of the summary, too"
    driver.fold(NAMES)
    app.pattern.setText("결과_*.csv")
    assert "이름 조건에 맞는 파일 2개" in driver.texts()
    for day in app.days:
        day.setChecked(False)
    said("요일을 하나 이상 선택하세요.", "days", app.days[0])
    driver.click(app.days[6]), driver.click(app.days[6])
    assert not app.first_when.isVisible() and "첫 마감" not in driver.texts(), "it was about other days"
    app.days[0].setChecked(True)
    app.limited.setChecked(True)
    app.hours.setText("abc")
    said("1에서 168 사이의 숫자를 입력하세요.", "since", app.hours)
    driver.look("입력 실수")
    app.hours.setText("24")
    driver.fold(CONDITIONS)
    driver.press("필수 단어가 하나라도")
    said("선택한 조건의 열이나 단어를 입력하세요.", "words", app.boxes["words"])
    app.vars["words"].setChecked(False)
    app.vars["min_rows"].setChecked(True)
    app.min_rows.setText("0")
    said("행 수는 1 이상의 숫자로 입력하세요.", "min_rows", app.min_rows)
    app.vars["min_rows"].setChecked(False)
    driver.press("원본 파일보다")
    said("비교할 원본 파일을 선택하세요.", "source", app.vars["source"])
    source = world.write("아주 긴 이름의 원본 " + "a" * 60 + ".xlsx", excel(7), at("08:00", 13), world.other)
    app.use_source(str(source))
    driver.settle()
    assert app.source_sheet.isVisible() and app.source_sheet.count() == 2
    driver.look("원본 고름")
    driver.press("다음")
    assert "결과가 5행으로 원본 7행보다 적습니다." in driver.all_text()


def test_an_example_that_is_too_large_when_unpacked(driver, world, monkeypatch):
    large = world.write("큰 파일.xlsx", excel(5), at("08:50", 13))
    monkeypatch.setattr(files, "MAX_UNPACKED", 1000)
    driver.example(large)
    assert "압축을 풀면 너무 커서 읽을 수 없는 파일입니다." in driver.texts()


def test_unreadable_and_opaque_examples(driver, world):
    broken = world.write("깨짐.xlsx", b"nope", at("08:50", 13))
    driver.example(broken)
    assert "엑셀 파일을 열 수 없습니다. 손상됐거나" in driver.all_text()
    driver.press("취소")
    pdf = world.write("보고서.pdf", b"%PDF-1.7 \xff\x00", at("08:50", 13))
    driver.example(pdf)
    assert "내용을 점검할 수 없는 형식입니다" in driver.all_text()
    driver.fold(CONDITIONS)
    assert "행 수와 단어를 점검할 수 없는 형식입니다" in driver.all_text()
    driver.press("계속 진행")
    assert "내용은 점검할 수 없는 형식입니다" in driver.all_text()


WORD = "보고서.docx"


def word_rule(world):
    """A rule whose content is not looked at, on purpose."""
    example = world.write(WORD, b"PK word", at("08:50", 13))
    return world.rule(WORD, name="보고서 봇", example=str(example), opaque=True)


def choose_kind(driver, name, settle=True):
    driver.app.kind.setCurrentText(name)
    driver.app.kind.activated.emit(driver.app.kind.currentIndex())
    if settle:
        driver.settle()


def unread(world, monkeypatch, why):
    """(example file, what puts it right) for a table that cannot be read for this reason."""
    path = world.write("보고서.csv" if why == "locked csv" else "보고서.xlsx",
                       "이름\n가\n" if why == "locked csv" else excel(5), at("08:50", 13))
    if why.startswith("locked"):
        return path, exclusive_handle(path)
    if why == "too large":
        monkeypatch.setattr(files, "MAX_UNPACKED", limit := 1000)
        return path, lambda: monkeypatch.setattr(files, "MAX_UNPACKED", limit * 1000)
    good = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(good)) as z:
        path.write_bytes(packed({name: z.read(name) for name in z.namelist()}, zipfile.ZIP_BZIP2))
    return path, lambda: path.write_bytes(good)


UNREAD = {
    "locked": ("다른 프로그램에서 사용 중인 파일입니다.", "파일을 사용 중인 프로그램을 닫고"),
    "locked csv": ("다른 프로그램에서 사용 중인 파일입니다.", "파일을 사용 중인 프로그램을 닫고"),
    "too large": ("압축을 풀면 너무 커서 읽을 수 없는 파일입니다.", "다른 파일을 선택하세요."),
    "packing": ("엑셀이 쓰지 않는 방식으로 압축되어", "엑셀에서 다시 저장한 뒤"),
}


@pytest.mark.parametrize("why", UNREAD)
@pytest.mark.parametrize("save", ["저장만 하기", "저장 후 자동 점검 켜기", "저장"])
def test_a_rule_does_not_become_a_table_whose_content_nobody_read(driver, world, monkeypatch, why, save):
    rule = word_rule(world)
    if save == "저장":
        driver.tasks["시험용"] = []
        driver.watched()
    example, put_right = unread(world, monkeypatch, why)
    try:
        driver.app.edit(rule)
        driver.settle()
        driver.example(example)
        for _ in range(2):
            driver.click(driver.app.next_buttons[0])
            assert driver.app.page == "setup" and "예시 파일을 읽지 못해 저장할 수 없습니다." in driver.all_text()
            said = driver.app.unread_text.text()
            assert all(text in said for text in UNREAD[why]) and driver.all_text().count(UNREAD[why][0]) == 1, "said once"
            assert driver.app.focusWidget().text() == "다른 파일 선택" and driver.app.next_buttons[0].text() == "다음"
        driver.look("읽지 못한 예시")
        assert world.store.rules() == [rule]
    finally:
        put_right()
    driver.click(driver.app.next_buttons[0])
    driver.press(save)
    [saved] = world.store.rules()
    assert (saved.name, saved.example, saved.opaque) == (rule.name, str(example), False) and saved.kind != "file"


def test_only_the_kind_is_changed_to_one_the_file_is_not(driver, world):
    """Of a rule that is there, and of a new one."""
    for rule in (word_rule(world), None):
        if rule:
            driver.app.edit(rule)
            driver.settle()
        else:
            driver.press("취소")
            driver.app.draft = None
            driver.example(world.folder / WORD)
        choose_kind(driver, "엑셀")
        driver.click(driver.app.next_buttons[0])
        assert driver.app.page == "setup" and "예시 파일을 읽지 못해" in driver.all_text()
        assert [(r.kind, r.opaque) for r in world.store.rules()] == [("file", True)]
        choose_kind(driver, "일반 파일")
        driver.click(driver.app.next_buttons[0])
        assert driver.app.page == "confirm"


@pytest.mark.parametrize("by,early", [("kind", False), ("example", False), ("kind", True)])
def test_a_table_that_was_something_else_for_a_moment(driver, world, by, early):
    """A rule that looks at the content does not lose that when its own example cannot be read on the way back."""
    path, word = world.write("보고서.xlsx", excel(5), at("08:50", 13)), world.write(WORD, b"PK word", at("08:50", 13))
    rule = world.rule("보고서.xlsx", name="보고서 봇", example=str(path), columns=["매출"])
    driver.app.edit(rule)
    driver.settle()
    if by == "kind":
        choose_kind(driver, "일반 파일")
    else:
        driver.example(word)
    assert driver.app.draft.opaque
    release = exclusive_handle(path)
    try:
        if by == "kind":
            choose_kind(driver, "엑셀", settle=not early)
        else:
            driver.example(path)
        driver.app.leave_setup()
        driver.settle()
        assert driver.app.page == "setup" and "예시 파일을 읽지 못해 저장할 수 없습니다." in driver.all_text()
        assert world.store.rules() == [rule]
    finally:
        release()
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.kind, saved.opaque) == ("excel", False)


@pytest.mark.parametrize("name", [WORD, "묶음.zip", "자료.bin"])
def test_a_file_that_was_never_read_is_not_saved_as_a_text(driver, world, name):
    """Whether its content can be looked at is not known yet: later every result would be one that cannot be read."""
    path = world.write(name, b"PK \xff\xfe\x00 no text", at("08:50", 13))
    release = exclusive_handle(path)
    try:
        driver.example(path)
        for _ in range(2):
            driver.click(driver.app.next_buttons[0])
            assert driver.app.page == "setup" and "예시 파일을 읽지 못해 저장할 수 없습니다." in driver.all_text()
            assert "파일을 사용 중인 프로그램을 닫고 \"다음\"을 다시 누르거나" in driver.all_text()
        assert world.store.rules() == []
    finally:
        release()
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.example, saved.kind, saved.opaque) == (str(path), "file", True)


@pytest.mark.parametrize("old,new,opaque", [(WORD, "글.txt", False), ("글.txt", WORD, True)])
def test_a_file_that_was_never_read_does_not_take_over_how_the_one_before_was_read(driver, world, old, new, opaque):
    example = world.write(old, b"PK word", at("08:50", 13))
    rule = world.rule(old, name="봇", example=str(example), opaque=not opaque)
    path = world.write(new, "끝났습니다", at("08:50", 13))
    driver.app.edit(rule)
    driver.settle()
    release = exclusive_handle(path)
    try:
        driver.example(path)
        driver.click(driver.app.next_buttons[0])
        assert driver.app.page == "setup" and world.store.rules() == [rule]
    finally:
        release()
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.example, saved.opaque) == (str(path), opaque)


@pytest.mark.parametrize("example", ["locked", "readable"])
def test_a_file_that_was_saved_unread_before_can_be_changed(driver, world, example):
    """0.1.1 could save it. Changing it is not blocked, and reading its example puts it right."""
    path = world.write(WORD, b"PK word", at("08:50", 13))
    rule = world.rule(WORD, name="보고서 봇", example=str(path))
    release = exclusive_handle(path) if example == "locked" else lambda: None
    try:
        driver.app.edit(rule)
        driver.settle()
        driver.app.minute.setCurrentText("05")
        driver.click(driver.app.next_buttons[0])
        driver.press("저장만 하기")
    finally:
        release()
    [saved] = world.store.rules()
    assert (saved.time, saved.opaque) == ("09:05", example == "readable")


def test_an_example_of_another_kind_is_explained(driver, world):
    driver.app.edit(word_rule(world))
    driver.settle()
    choose_kind(driver, "엑셀")
    driver.click(driver.app.next_buttons[0])
    assert "종류가 맞는지 확인하거나 다른 파일을 선택하세요." in driver.app.unread_text.text()
    driver.look("종류가 다른 예시")


# --- answers given while the example is read --------------------------------------------------

class Reading:
    """Holds the reading of files until it is let go."""

    def __init__(self, driver, monkeypatch):
        self.driver, self.started, self.go = driver, threading.Event(), driver.hold()
        read = files.read_bytes

        def wait(path):
            self.started.set()
            assert self.go.wait(10)
            return read(path)
        monkeypatch.setattr(files, "read_bytes", wait)

    def press_next(self):
        QTest.mouseClick(self.driver.app.next_buttons[0], Qt.LeftButton)
        assert self.started.wait(5)

    def finish(self):
        self.go.set()
        self.driver.settle()


@pytest.fixture
def unread_table(driver, world):
    """The setup page of a Word rule turned into a table whose example can be read again by now."""
    path = world.write("보고서.xlsx", excel(5), at("08:50", 13))
    driver.app.edit(replace(word_rule(world), check_nonempty=False))
    driver.settle()
    release = exclusive_handle(path)
    driver.example(path)
    release()
    driver.fold(CONDITIONS)
    return path


def click(driver, box):
    driver.app.scroll.ensureWidgetVisible(box, 0, 10)
    driver.qt.processEvents()
    QTest.mouseClick(box, Qt.LeftButton)


CHANGES = {
    "empty": (lambda app: app.vars["check_nonempty"], "check_nonempty", True),
    "new": (lambda app: app.vars["check_new"], "check_new", False),
    "day": (lambda app: app.days[6], "days", [0, 1, 2, 3, 4, 5]),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_box_that_is_clicked_while_the_example_is_read(driver, world, monkeypatch, unread_table, change):
    box, field, value = CHANGES[change]
    reading = Reading(driver, monkeypatch)
    reading.press_next()
    click(driver, box(driver.app))
    reading.finish()
    assert driver.app.page == "setup", "it does not go on with what it was not told"
    assert "5행, 열" in driver.all_text() and getattr(driver.app.draft, field) == value
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.kind, saved.opaque, getattr(saved, field)) == ("excel", False, value)


def test_a_name_typed_while_the_example_is_read(driver, world, monkeypatch, unread_table):
    driver.fold(NAMES)
    reading = Reading(driver, monkeypatch)
    reading.press_next()
    driver.app.name.setFocus()
    driver.app.name.selectAll()
    QTest.keyClicks(driver.app.name, "new name")
    driver.app.pattern.setText("b*.xlsx")
    reading.finish()
    assert driver.app.page == "setup" and (driver.app.name.text(), driver.app.pattern.text()) == ("new name", "b*.xlsx")
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    assert [(r.name, r.pattern) for r in world.store.rules()] == [("new name", "b*.xlsx")]


def test_a_half_typed_answer_stays_as_it_is(driver, world, monkeypatch, unread_table):
    driver.fold(NAMES)
    reading = Reading(driver, monkeypatch)
    reading.press_next()
    driver.app.name.setText("")
    click(driver, driver.app.vars["check_nonempty"])
    reading.finish()
    assert driver.app.page == "setup" and driver.app.name.text() == "" and driver.app.vars["check_nonempty"].isChecked()
    assert "규칙 이름과 파일 이름을 입력하세요." in driver.texts()
    driver.app.name.setText("이름")
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.name, saved.check_nonempty, saved.opaque) == ("이름", True, False)


def test_conditions_of_a_table_are_kept_while_another_kind_is_read(driver, world, monkeypatch):
    """The kind is changed, and the user goes on answering before the file is read."""
    path = world.write("보고서.csv", rows(5), at("08:50", 13))
    driver.app.edit(world.rule("보고서.csv", name="보고서 봇", example=str(path)))
    driver.settle()
    driver.fold(CONDITIONS)
    reading = Reading(driver, monkeypatch)
    choose_kind(driver, "일반 파일", settle=False)
    assert reading.started.wait(5)
    driver.app.vars["words"].setChecked(True)
    driver.app.boxes["words"].setPlainText("합계")
    driver.app.name.setText("새 이름")
    driver.app.hour.setCurrentText("10")
    reading.finish()
    draft = driver.app.draft
    assert (draft.words, draft.name, draft.time, draft.kind) == (["합계"], "새 이름", "10:00", "file")
    assert driver.app.boxes["words"].toPlainText() == "합계" and driver.app.name.text() == "새 이름"


@pytest.mark.parametrize("error", [files.Busy("다른 프로그램에서 사용 중인 파일입니다."), ValueError("뜻밖의 오류")])
def test_answers_can_be_given_after_a_reading_that_failed(driver, world, monkeypatch, unread_table, error):
    def fail(path):
        raise error
    with monkeypatch.context() as patch:
        patch.setattr(files, "read_bytes", fail)
        QTest.mouseClick(driver.app.next_buttons[0], Qt.LeftButton)
        until = time.monotonic() + 5
        while driver.pending and time.monotonic() < until:
            driver.qt.processEvents()
        driver.qt.processEvents()
    assert len(driver.errors) == isinstance(error, ValueError)
    driver.errors.clear()
    assert driver.app.page == "setup"
    click(driver, driver.app.vars["check_nonempty"])
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.kind, saved.opaque, saved.check_nonempty) == ("excel", False, True)


def test_a_reading_that_ends_after_the_page_was_left(driver, world, monkeypatch):
    path = world.write("보고서.csv", rows(5), at("08:50", 13))
    driver.example(path)
    page = driver.app.page
    reading = Reading(driver, monkeypatch)
    choose_kind(driver, "엑셀", settle=False)
    QTest.mouseClick(driver.find("취소"), Qt.LeftButton)
    left = driver.app.page
    reading.finish()
    assert page == "setup" != left == driver.app.page


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("what", ["a rule", "a new file"])
def test_a_reading_begun_in_the_list_is_given_up_with_it(driver, world, monkeypatch, what, back):
    path = world.write("보고서.csv", rows(5), at("08:50", 13))
    rule = world.rule("보고서.csv", name="보고서 봇", example=str(path))
    driver.show_list()
    reading = Reading(driver, monkeypatch)
    driver.app.edit(rule) if what == "a rule" else driver.app.use_example(str(path))
    assert reading.started.wait(5)
    QTest.mouseClick(driver.app.settings_button, Qt.LeftButton)
    assert driver.app.page == "settings"
    if back:
        QTest.mouseClick(driver.app.back_button, Qt.LeftButton)
    reading.finish()
    assert driver.app.page == ("list" if back else "settings")
    driver.show_list()
    driver.app.edit(rule)
    driver.settle()
    assert driver.app.page == "setup" and driver.app.name.text() == "보고서 봇", "it can be asked for again"


def test_only_the_reading_that_is_waited_for_shows_the_busy_pointer(driver, world, monkeypatch):
    app, read, go = driver.app, files.read_bytes, {"가.csv": driver.hold(), "나.csv": driver.hold()}
    paths = [world.write(name, rows(5), at("08:50", 13)) for name in go]
    rule = world.rule("가.csv", name="가", example=str(paths[0]))
    monkeypatch.setattr(files, "read_bytes", lambda path: (go[Path(path).name].wait(10), read(path))[1])
    driver.show_list()

    def busy():
        return app.cursor().shape() == Qt.WaitCursor
    app.edit(rule)
    assert busy()
    app.add_rule()
    assert not busy(), "given up, and no file was picked"
    app.edit(rule)
    app.show_settings()
    assert not busy()
    app.show_list()
    driver.pick = [paths[1]]
    app.add_rule()
    go["가.csv"].set()
    driver.wait(lambda: driver.pending == 1)
    assert busy() and app.page == "list", "the other file is still being read"
    go["나.csv"].set()
    driver.settle()
    assert not busy() and app.page == "setup" and app.name.text() == "나"


def test_a_rule_deleted_elsewhere_does_not_come_back(driver, world, monkeypatch):
    """Its form was asked for and left; what is picked in the empty list then is for a new rule."""
    path = world.write("보고서.csv", rows(5), at("08:50", 13))
    rule = world.rule("보고서.csv", name="보고서 봇", example=str(path))
    driver.show_list()
    reading = Reading(driver, monkeypatch)
    driver.app.edit(rule)
    assert reading.started.wait(5)
    driver.app.show_settings()
    world.store.delete_rule(rule.id, world.time)
    driver.app.show_list()
    reading.finish()
    other = world.write("새 파일.csv", rows(5), at("08:50", 13))
    driver.pick = [other]
    driver.press("결과 파일 선택")
    assert driver.app.page == "setup" and driver.app.draft.id is None and driver.app.name.text() == "새 파일"


@pytest.mark.parametrize("press", ["next", "kind"])
def test_another_file_is_read_before_anything_else_is_done(driver, world, monkeypatch, press):
    """What the page shows then still belongs to the file before. Answers that do not depend on the file stay."""
    driver.app.edit(word_rule(world))
    driver.settle()
    driver.fold(CONDITIONS)
    path = world.write("매출_1.csv", rows(5), at("08:50", 13))
    reading = Reading(driver, monkeypatch)
    driver.app.use_example(str(path))
    assert reading.started.wait(5)
    click(driver, driver.app.vars["check_nonempty"])
    click(driver, driver.app.days[6])
    if press == "next":
        QTest.mouseClick(driver.app.next_buttons[0], Qt.LeftButton)
    else:
        choose_kind(driver, "엑셀", settle=False)
    reading.finish()
    draft = driver.app.draft
    assert driver.app.page == "setup" and (draft.example, draft.kind, draft.opaque) == (str(path), "csv", False)
    assert draft.pattern == driver.app.pattern.text() != WORD
    assert (draft.check_nonempty, draft.days) == (False, [0, 1, 2, 3, 4, 5])
    assert not driver.app.vars["check_nonempty"].isChecked() and "5행, 열" in driver.all_text()


@pytest.mark.parametrize("old,content,kw", [
    ("묶음.zip", b"PK zip", {"opaque": True}), ("예전.csv", "이름\n가\n", {})], ids=["another kind", "same kind"])
@pytest.mark.parametrize("change", ["unfold", "fold", "name", "pattern"])
def test_the_names_of_the_file_before_do_not_get_into_the_rule(driver, world, monkeypatch, old, content, kw, change):
    """The part with the names is opened, closed or typed in while another file is read."""
    example = world.write(old, content, at("08:50", 13))
    driver.app.edit(world.rule(old, name="봇", example=str(example), **kw))
    driver.settle()
    if change != "unfold":
        driver.fold(NAMES)
    path = world.write("매출.csv", rows(5), at("08:50", 13))
    reading = Reading(driver, monkeypatch)
    driver.app.use_example(str(path))
    assert reading.started.wait(5)
    if change in ("unfold", "fold"):
        click(driver, driver.part(NAMES))
    else:
        getattr(driver.app, change).setText("다른 것.csv")
    reading.finish()
    shown = driver.app.name.text(), driver.app.pattern.text(), driver.app.kind.currentText()
    assert shown == ("봇", "매출.csv", "CSV")
    driver.click(driver.app.next_buttons[0])
    assert "매출.csv" in driver.texts()
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.name, saved.pattern, saved.kind, saved.opaque) == ("봇", "매출.csv", "csv", False)


@pytest.mark.parametrize("looked_at", [True, False])
def test_a_reading_that_fails_again_and_again(driver, world, monkeypatch, looked_at):
    """The user can go on without it, but not to a table whose content is not looked at."""
    path = world.write("보고서.xlsx", excel(5), at("08:50", 13))
    driver.app.edit(world.rule("보고서.xlsx", example=str(path)) if looked_at else word_rule(world))
    driver.settle()
    monkeypatch.setattr(files, "read_bytes", lambda path: 1 / 0)

    def failing(work):
        work()
        while driver.pending:
            driver.qt.processEvents()
        driver.qt.processEvents()
        assert isinstance(driver.errors.pop()[1], ZeroDivisionError) and driver.app.page == "setup"
    failing(lambda: choose_kind(driver, "CSV" if looked_at else "엑셀", settle=False))
    if looked_at:
        driver.app.leave_setup()
        assert driver.app.page == "confirm" and not driver.app.draft.opaque
    else:
        failing(driver.app.leave_setup)
        failing(driver.app.leave_setup)


def test_another_file_that_fails_to_be_read_does_not_hold_the_page(driver, world, monkeypatch):
    driver.app.edit(word_rule(world))
    driver.settle()
    path = world.write("보고서.xlsx", excel(5), at("08:50", 13))
    with monkeypatch.context() as patch:
        patch.setattr(files, "read_bytes", lambda path: 1 / 0)
        driver.app.use_example(str(path))
        until = time.monotonic() + 5
        while driver.pending and time.monotonic() < until:
            driver.qt.processEvents()
        driver.qt.processEvents()
    assert isinstance(driver.errors.pop()[1], ZeroDivisionError) and "파일을 읽지 못했습니다." in driver.texts()
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.kind, saved.opaque, saved.pattern) == ("excel", False, "보고서.xlsx")


def test_going_on_before_the_example_is_read(driver, world):
    rule = word_rule(world)
    world.write("보고서.xlsx", excel(5), at("08:50", 13))
    driver.app.edit(replace(rule, example=str(world.folder / "보고서.xlsx")))
    driver.settle()
    choose_kind(driver, "엑셀", settle=False)
    driver.app.leave_setup()
    driver.settle()
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.kind, saved.opaque) == ("excel", False)


@pytest.mark.parametrize("name,content", [
    (WORD, b"PK word"), ("묶음.zip", b"PK zip"), ("표.xls", b"\xd0\xcf"), ("글.txt", "끝"), ("표.csv", "이름\n가\n"),
    ("표.xlsx", [["이름"], ["가"]])])
@pytest.mark.parametrize("example", ["readable", "locked", "deleted"])
def test_a_rule_that_stays_what_it_is_can_always_be_saved(driver, world, name, content, example):
    path = world.write(name, content, at("08:50", 13))
    driver.example(path)
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [made] = world.store.rules()
    assert made.opaque == (made.kind == "file" and name != "글.txt")
    release = exclusive_handle(path) if example == "locked" else lambda: None
    if example == "deleted":
        path.unlink()
    try:
        driver.app.edit(made)
        driver.settle()
        driver.fold(NAMES)
        driver.app.name.setText("새 이름")
        driver.click(driver.app.next_buttons[0])
        driver.press("저장만 하기")
    finally:
        release()
    [saved] = world.store.rules()
    assert saved == replace(made, name="새 이름")


@pytest.mark.parametrize("example", ["deleted", "readable"])
def test_a_rule_that_was_saved_that_way_before(driver, world, example):
    """0.1.0 could save it. Changing it is not blocked, and reading its example puts it right."""
    path = world.write("보고서.xlsx", excel(5), at("08:50", 13))
    rule = world.rule("보고서.xlsx", name="보고서 봇", example=str(path), opaque=True)
    if example == "deleted":
        path.unlink()
    driver.app.edit(rule)
    driver.settle()
    driver.fold(NAMES)
    driver.app.name.setText("새 이름")
    driver.click(driver.app.next_buttons[0])
    driver.press("저장만 하기")
    [saved] = world.store.rules()
    assert (saved.name, saved.opaque) == ("새 이름", example == "deleted")


# --- light and dark ------------------------------------------------------------------

def background(driver):
    return driver.app.grab().toImage().pixelColor(5, 200).name().upper()


def test_the_theme_changes_at_once(driver, world):
    assert theme.current() == "light" and background(driver) == "#FFFFFF" and world.store.get("theme") is None
    driver.press("설정")
    body = driver.app.body
    driver.press("어둡게")
    assert background(driver) == "#12161D" and world.store.get("theme") == "dark" and driver.app.body is body
    driver.close()
    driver.open()
    assert theme.current() == "dark" and background(driver) == "#12161D"
    driver.press("설정")
    choice = driver.app.theme_choices["dark"]
    assert choice.isChecked()
    choice.setFocus()
    QTest.keyClick(choice, Qt.Key_Left)
    driver.settle()
    assert background(driver) == "#FFFFFF" and world.store.get("theme") == "light", "arrow keys work too"


CONTRAST = {5: "#000000", 8: "#ffffff", 13: "#8ee3f0", 14: "#263b50", 17: "#a6a6a6"}


def come_back(driver, size=100, contrast=None):
    """The user was in the settings of Windows and comes back to the window."""
    driver.text_size, driver.contrast = size, contrast
    driver.qt.sendEvent(driver.app, QEvent(QEvent.WindowActivate))
    driver.settle()


@pytest.mark.parametrize("change", [{"size": 150}, {"contrast": CONTRAST}, {"size": 200, "contrast": CONTRAST}])
def test_what_windows_says_changes_nothing_but_the_look(driver, world, change):
    world.write("결과_20260112.csv", rows(4), at("08:50", 12))
    driver.example(world.write("결과_20260113.csv", rows(5), at("08:50", 13)))
    app = driver.app
    driver.fold(NAMES)
    app.name.setText("고친 이름")
    driver.press("평일만")
    app.hour.setCurrentText("11")
    app.pattern.setText(" ")
    driver.press("다음")
    app.resize(720, 489)
    app.scroll.verticalScrollBar().setValue(120)
    driver.settle()
    body, focus, high = app.body, app.focusWidget(), app.name.height()
    assert focus is app.pattern
    come_back(driver, **change)
    assert app.body is body and app.focusWidget() is focus and app.name.text() == "고친 이름" and app.hour.currentText() == "11"
    assert not app.days[6].isChecked() and "names" in app.unfolded and app.scroll.verticalScrollBar().value() == 120
    assert "규칙 이름과 파일 이름을 입력하세요." in driver.texts()
    assert (app.name.height() > high) == ("size" in change) and world.store.get("theme") is None
    assert background(driver) == ("#000000" if "contrast" in change else "#FFFFFF")
    come_back(driver)
    assert background(driver) == "#FFFFFF" and app.name.height() == high


def test_a_contrast_theme_of_windows_comes_first(driver, world):
    driver.press("설정")
    driver.press("어둡게")
    come_back(driver, contrast=CONTRAST)
    assert "Windows 대비 테마를 사용하는 중입니다." in driver.texts()
    assert not any(choice.isEnabled() for choice in driver.app.theme_choices.values())
    driver.look("설정, 대비 테마")
    come_back(driver)
    assert all(choice.isEnabled() for choice in driver.app.theme_choices.values()) and theme.current() == "dark"
    assert "Windows 대비 테마" not in driver.all_text() and world.store.get("theme") == "dark"


@pytest.mark.parametrize("value,expected", [
    (None, 100), (150, 150), (225, 225), (0, 100), (-5, 100), (99, 100), (300, 225), ("150", 100), (b"1", 100)])
def test_the_text_size_of_windows(monkeypatch, value, expected):
    """Read from the registry, never written; what makes no sense is the usual size."""
    import contextlib
    import winreg
    names = []

    def ask(key, name):
        names.append(name)
        if value is None:
            raise FileNotFoundError
        return value, 4
    monkeypatch.setattr(winreg, "OpenKey", lambda root, path: names.append(path) or contextlib.nullcontext())
    monkeypatch.setattr(winreg, "QueryValueEx", ask)
    assert WINDOWS_SAYS[0]() == expected and names == ["Software\\Microsoft\\Accessibility", "TextScaleFactor"]


def test_windows_can_be_asked():
    size, contrast = (ask() for ask in WINDOWS_SAYS)
    assert 100 <= size <= 225 and (contrast is None or set(contrast) == {5, 8, 13, 14, 17})


def test_an_unknown_theme_is_light(driver, world):
    driver.close()
    world.store.set("theme", "보라")
    driver.open()
    assert theme.current() == "light"


def test_every_color_has_enough_contrast():
    def light(value):
        parts = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def contrast(a, b, i):
        x, y = sorted((light(theme.COLORS[a][i]), light(theme.COLORS[b][i])))
        return (y + 0.05) / (x + 0.05)
    for i in (0, 1):
        for ink, fills in (("text", "bg soft toast field button button_hover button_press bad_bg unknown_bg row_on"),
                           ("sub", "bg soft toast bad_bg unknown_bg row_on"), ("on_primary", "primary primary_hover primary_press"),
                           ("ok", "bg soft row_on"), ("bad", "bg soft bad_bg button button_hover button_press row_on"),
                           ("unknown", "bg soft unknown_bg row_on")):
            for fill in fills.split():
                assert contrast(ink, fill, i) >= 4.5, (ink, fill, i)
        for shape, fill in (("edge", "bg"), ("edge", "bad_bg"), ("edge", "unknown_bg"), ("focus", "bg"), ("scroll", "bg")):
            assert contrast(shape, fill, i) >= 3, (shape, fill, i)


def test_colors_and_texts_live_in_one_place():
    for name in ("ui.py", "widgets.py", "summary.py"):
        code = (SRC / name).read_text(encoding="utf-8")
        assert "#" not in "".join(line.split("# ")[0] for line in code.splitlines()), f"a color in {name}"
        hangul = [line for line in code.splitlines() if any("가" <= c <= "힣" for c in line)]
        assert [line.split(" = ")[0] for line in hangul] == (["NAME", "KINDS", "FIRST_SHEET"] if name == "ui.py" else [])


# --- the silent check and the data file --------------------------------------------------

@pytest.mark.parametrize("size,right", [
    ("100", True), ("225", True), ("99", False), ("226", False), ("-1", False), ("0", False), ("1000", False), ("큼", False)])
def test_the_text_size_for_tests_has_the_limits_of_windows(monkeypatch, tmp_path, size, right):
    import main
    opened = []
    monkeypatch.setattr(ui, "run", lambda *args: opened.append((theme.windows_text_size(), args[2])))
    monkeypatch.setattr(windows, "wake_graphics", lambda: None)
    monkeypatch.setattr(theme, "windows_text_size", lambda: 0)
    monkeypatch.setattr(sys, "argv", ["main", "--data-dir", str(tmp_path), "--text-size=" + size])
    if right:
        main.main()
        assert opened == [(int(size), ["--data-dir", str(tmp_path)])], "nothing of it for Task Scheduler"
    else:
        with pytest.raises(SystemExit):
            main.main()
        assert opened == []


def test_the_check_does_not_load_the_window(tmp_path):
    code = ("import sys, main; main.main();"
            "print([m for m in sys.modules if 'PySide' in m or m in ('ui', 'theme', 'widgets', 'shiboken6')])")
    done = subprocess.run([sys.executable, "-c", code, "--check", "--data-dir", str(tmp_path / "data")], timeout=30,
                          capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(SRC), "LOCALAPPDATA": str(tmp_path)})
    assert done.returncode == 0 and done.stdout.strip() == "[]", done.stderr
    assert (tmp_path / "data" / "data.db").exists()


def test_the_data_file_has_the_same_shape_as_before(driver, world):
    driver.press("설정")
    driver.press("어둡게")
    db = sqlite3.connect(world.folder.parent / "data" / "data.db")
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"rules", "known", "results", "log", "settings"}
    assert db.execute("SELECT * FROM settings").fetchall() == [("theme", "dark")]
    db.close()
    before = (SRC.parent / ".work" / "before-qt" / "src" / "store.py")
    if before.exists():
        assert before.read_bytes() == (SRC / "store.py").read_bytes()


@pytest.mark.parametrize("size", [100, 125, 150, 175, 200, 225])
def test_long_names_never_push_the_form_out_of_the_window(driver, world, size):
    import openpyxl
    sheet, folder = "지점별야간실적표" * 3 + "이천이십육년도", world.other / ("아주긴폴더이름" * 5)
    folder.mkdir()
    book = openpyxl.Workbook()
    book.active.title = "가"
    book.create_sheet(sheet)
    for page in book:
        page.append(["띄어쓰지않은아주긴열이름" * 12, "이름", "Longcolumnname" * 12])
        page.append([1, 2, 3])
    path = folder / ("띄어쓰지않은긴파일이름" * 4 + "_20260113.xlsx")
    book.save(path)
    os.utime(path, (at("08:42", 13).timestamp(),) * 2)
    assert len(sheet) == 31, "the longest that Excel allows"
    app = driver.app
    app.unfolded = {NAMES, CONDITIONS, SINCE}
    app.draft = flow.new_draft(str(path))
    app.load_example()
    driver.settle()
    app.name.setText("띄어쓰지않은긴규칙이름" * 9)
    app.use_source(str(path))
    app.source_sheet.choose(sheet)
    app.sheet.choose(sheet)
    app.vars["columns"].setChecked(True)
    come_back(driver, size)
    driver.look("긴 이름")
    app.resize(720, 489)
    driver.settle()
    app.name.setFocus()
    for _ in range(40):
        stop = driver.key(Qt.Key_Tab)
        inner, left = app.scroll.horizontalScrollBar(), stop.mapTo(app, QPoint(0, 0)).x()
        assert inner.maximum() == 0 == inner.value() and 0 <= left and left + stop.width() <= app.width(), stop.accessibleName()
    app.show_lost_sheet(), app.show_mistake(flow.Mistake("틀린답" * 60, "conditions"))
    app.unread_text.show_text("읽지못한까닭" * 60)
    driver.look("긴 안내")
    driver.click(app.next_buttons[0])
    assert app.page == "confirm" and "통과" in driver.texts()
    driver.look("긴 이름의 확인")
    driver.press("저장만 하기")
    driver.look("긴 이름의 목록")


def test_combo_shows_its_choice(driver, world):
    driver.example(world.write("결과_1.csv", rows(5), at("08:50", 13)))
    assert all(c.width() >= c.sizeHint().width() for c in driver.visible(Combo))


@pytest.mark.parametrize("size", [100, 150, 225])
def test_the_open_list_of_a_combo_shows_its_texts(driver, world, size):
    driver.example(two_sheets(world, "결과_1.xlsx", at("08:50", 13)))
    if NAMES not in driver.app.unfolded:
        driver.fold(NAMES)
    come_back(driver, size)
    combos = driver.visible(Combo)
    assert len(combos) == 4, "hours, minutes, kind and sheet"
    for combo in combos:
        combo.showPopup()
        driver.settle(0.02)
        view = combo.view()
        assert view.viewport().width() >= view.sizeHintForColumn(0) > 0, combo.accessibleName()
        combo.hidePopup()
        driver.settle(0.02)


# --- long texts ---------------------------------------------------------------------------------------------------

def word_by_word(runs, width):
    """What wrap must find, looking at every word and, in one longer than a line, at every letter."""
    lines, line, end = [], [], 0
    for number, (text, style, gap) in enumerate(runs):
        measure, start, piece = widgets.metrics(style).horizontalAdvance, end + gap if line else 0, None
        for i, part in enumerate(text.split("\n")):
            if i:
                lines.append([*line, (start, number, piece)])
                line, start, piece = [], 0, None
            for word in part.split(" "):
                trial = word if piece is None else f"{piece} {word}"
                if start + measure(trial) <= width:
                    piece = trial
                    continue
                if piece is not None:
                    line.append((start, number, piece))
                if line:
                    lines.append(line)
                line, start = [], 0
                while measure(word) > width and len(word) > 1:
                    fits = 1
                    while measure(word[:fits + 1]) <= width:
                        fits += 1
                    lines.append([(0, number, word[:fits])])
                    word = word[fits:]
                piece = word
        line.append((start, number, piece))
        end = start + measure(piece)
    return [*lines, line]


def test_lines_break_where_they_do_word_by_word(driver):
    pick = random.Random(3)
    letters = ["가나다라마바사아자차카타파하", "abcWMil.,:()_-", "0123456789", "가b1 .\\/", ["\u1112\u1161\u11ab", "\u1100\u1173\u11af", "\u1106\u1162"], "😀漢é"]

    def text():
        kind = pick.choice(letters)
        words = ("".join(pick.choice(kind) for _ in range(pick.choice([0, 1, 2, 3, 5, 8, 90]))) for _ in range(pick.randrange(25)))
        return "".join(word + pick.choice([" ", " ", " ", "  ", "\n"]) for word in words)
    for _ in range(600):
        runs = tuple((text(), pick.choice(["body", "small", "strong"]), pick.choice([0, 4, 12])) for _ in range(pick.choice([1, 1, 3])))
        for width in (pick.randrange(1, 120), pick.randrange(120, 900), 1 << 24):
            assert widgets.wrap(runs, width) == word_by_word(runs, width), (runs, width)


@pytest.mark.parametrize("text", ["거래처 금액, " * 4000, "가나다라마" * 6000])
def test_a_long_text_is_measured_only_a_few_times(driver, monkeypatch, text):
    """Not again from its beginning for every word or letter, which took most of a minute."""
    real, measured = widgets.metrics("body"), []

    class Counting:
        averageCharWidth = real.averageCharWidth

        def horizontalAdvance(self, part):
            measured.append(len(part))
            return real.horizontalAdvance(part)
    monkeypatch.setattr(widgets, "metrics", lambda _: Counting())
    lines = widgets.wrap(((text, "body", 0),), 611)
    assert len(lines) > 100 and sum(measured) < 12 * len(text)


@pytest.mark.parametrize("names", [[f"거래처 {i}번 금액" for i in range(3000)], ["가나다라마" * 40_000, "금액"]])
def test_a_table_with_endless_names_of_columns(driver, world, names):
    """They are shown as far as anybody would read, and kept whole."""
    path = world.write("표_1.csv", ",".join(names) + "\n" + "1," * (len(names) - 1) + "1\n", at("08:50", 13))
    driver.example(path)
    app = driver.app
    read = next(text for text in driver.visible(widgets.Text) if "1행, 열: " in text.text())
    assert sum(len(text) for text, *_ in read.runs()) < 31_000 and f"외 {len(names) - 1:,}개" in read.text() or len(names) == 3000
    whole = [name for name in names if len(name) <= files.EXCEL_CELL_LIMIT]
    assert app.boxes["columns"].toPlainText() == "\n".join(whole)
    app.name.setText("표")
    app.vars["columns"].setChecked(True)
    driver.press("계속 진행")
    assert app.page == "confirm" and app.draft.columns == whole
    driver.press("저장만 하기")
    [rule] = world.store.rules()
    assert rule.columns == whole
