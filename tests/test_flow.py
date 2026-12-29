"""The questions, warnings and texts of flow.py, without any window."""

import ast
import os
import random
import re
import shutil
import subprocess
from dataclasses import fields, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import engine
import files
import flow
import windows
from conftest import at, exclusive_handle, state_of
from store import DEFAULT_BANNED, Rule, Store
from test_engine import rows


def test_flow_does_not_know_any_window_toolkit():
    tree = ast.parse(Path(flow.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= {"os", "dataclasses", "datetime", "re", "sys", "engine", "files", "names", "toast", "windows", "store"}


def test_every_setting_is_either_asked_or_folded():
    shown = [*flow.ASKED, *(f for _, part in flow.FOLDED.values() for f in part)]
    kept_by_the_tool = {"folder", "opaque", "baseline_at", "skipped", "deleted_at", "id", "created_at", "schedule_from"}
    assert len(shown) == len(set(shown)) and set(shown) | kept_by_the_tool == {f.name for f in fields(Rule)}


# --- a file made only once -----------------------------------------------------

def _one_off(world, pattern, example, now):
    rule = Rule("a", str(world.folder), pattern, str(world.folder / example))
    return flow.one_off_reason(world.store, rule, now)


def test_hint_for_a_file_made_only_once(world):
    now = at("12:00", 13)
    world.write("목록.csv", rows(1), at("08:00", 13))
    assert "다른 날짜에 수정된 비슷한 파일이 없습니다" in _one_off(world, "목록.csv", "목록.csv", now)
    world.write("보고서_1.csv", rows(1), at("08:00", 13))
    world.write("보고서_2.csv", rows(2), at("08:10", 13))
    assert "2개가 모두 같은 날 수정됐습니다." in _one_off(world, "보고서_*.csv", "보고서_1.csv", now)
    world.write("보고서_3.csv", rows(3), at("08:00", 6))  # weekly
    assert _one_off(world, "보고서_*.csv", "보고서_1.csv", now) == ""
    assert "1월 13일 (화)에 수정됐고 그 뒤로" in _one_off(world, "보고서_*.csv", "보고서_1.csv", at("12:00", 25))
    assert _one_off(world, "없음_*.csv", "없음_1.csv", now) == ""


def test_hint_ignores_unrelated_files_under_a_wide_pattern(world):
    world.write("20260113.csv", rows(1), at("08:00", 13))
    world.write("가계부.csv", rows(2), at("08:00", 12))
    assert "비슷한 파일이 없습니다" in _one_off(world, "*.csv", "20260113.csv", at("12:00", 13))
    world.write("20260112.csv", rows(3), at("08:00", 12))
    assert _one_off(world, "*.csv", "20260113.csv", at("12:00", 13)) == ""


def test_hint_knows_overwritten_and_downloaded_files(world):
    path = world.write("결과.csv", rows(1), datetime.now() + timedelta(days=2))  # created now, changed later
    now = datetime.now() + timedelta(days=2, hours=1)
    assert _one_off(world, "결과.csv", "결과.csv", now) == ""
    before = state_of(world.folder)
    with open(f"{path}:Zone.Identifier", "w") as f:
        f.write("[ZoneTransfer]\nZoneId=3\n")
    later = (datetime.now() + timedelta(days=2)).timestamp()
    os.utime(path, (later, later))
    assert "인터넷에서 내려받은 파일" in _one_off(world, "결과.csv", "결과.csv", now)
    assert before.keys() == state_of(world.folder).keys()


def test_no_hint_once_the_bot_has_made_a_new_file(world):
    path = world.write("결과.csv", rows(1), at("08:00", 13))
    rule = world.rule("결과.csv", example=str(path))
    assert flow.one_off_reason(world.store, rule, at("12:00", 13))
    world.write("결과.csv", rows(2), at("08:00"))
    world.check(at("09:01"))
    assert world.last()["state"] == "정상" and flow.one_off_reason(world.store, rule, at("12:00")) == ""


def test_no_hint_without_a_folder(world):
    rule = Rule("a", str(world.folder / "없음"), "*.csv", str(world.folder / "없음" / "1.csv"))
    assert flow.one_off_reason(world.store, rule, at("12:00")) == ""


# --- answers ---------------------------------------------------------------------

def test_new_draft_and_another_file_for_it():
    draft = flow.new_draft(r"C:\봇\매출 보고서_2026-01-13.xlsx")
    assert (draft.name, draft.folder, draft.pattern, draft.kind) == ("매출 보고서", "C:\\봇", "매출 보고서_*.xlsx", "excel")
    draft = replace(draft, days=[0], time="11:00", hours=5, push=True, min_rows=9)
    other = flow.new_draft(r"C:\봇\1.csv", draft)
    assert (other.name, other.kind, other.days, other.time, other.hours, other.push) == ("봇", "csv", [0], "11:00", 5, True)
    assert other.min_rows is None, "conditions belong to the old file"
    saved = replace(draft, id=3, sheet="요약")
    other = flow.new_draft(r"C:\봇\1.csv", saved)
    assert (other.id, other.name, other.min_rows, other.sheet) == (3, "매출 보고서", 9, "")


ON = {"check_new": True, "allow_same": False, "check_nonempty": True, "push": False}


@pytest.mark.parametrize("answer,part", [
    (lambda d: flow.with_names(d, " ", "*.csv", "csv", ""), "names"),
    (lambda d: flow.with_names(d, "봇", " ", "csv", ""), "names"),
    (lambda d: flow.with_when(d, [], "09:00"), None),
    (lambda d: flow.with_when(d, [0], "09:00", "abc"), "since"),
    (lambda d: flow.with_when(d, [0], "09:00", "169"), "since"),
    (lambda d: flow.with_when(d, [0], "09:00", "²"), "since"),
    (lambda d: flow.with_conditions(d, {**ON, "min_rows": True}, {"min_rows": "0"}), "conditions"),
    (lambda d: flow.with_conditions(d, {**ON, "words": True}, {"words": " \n"}), "conditions"),
    (lambda d: flow.with_conditions(d, {**ON, "source": True}, {}), "conditions"),
])
def test_mistakes_say_which_folded_part_to_open(answer, part):
    with pytest.raises(flow.Mistake) as mistake:
        answer(Rule("봇", "C:\\봇", "*.csv"))
    assert mistake.value.part == part and str(mistake.value).endswith("하세요.")


def test_answers_become_a_rule():
    rule = flow.with_names(Rule("", "", ""), " 봇 ", " a_*.csv ", "csv", "요약")
    assert (rule.name, rule.pattern, rule.sheet) == ("봇", "a_*.csv", "")
    rule = flow.with_when(rule, [6, 5], "18:30", "24")
    rule = flow.with_conditions(rule, {**ON, "min_rows": True, "columns": True, "banned": False},
                                {"min_rows": "1,200", "columns": "날짜\n\n 거래처 ", "banned": "x"}, "원본.csv", "s")
    assert (rule.days, rule.hours, rule.min_rows, rule.columns) == ([5, 6], 24, 1200, ["날짜", "거래처"])
    assert rule.banned == [] and rule.source == "", "a source that is not switched on is not kept"
    assert flow.when_text(rule) == "주말 18:30까지 새 파일이 있는지 점검합니다."
    assert flow.folded_summary("since", rule) == "마감 24시간 전부터"
    assert flow.folded_summary("conditions", rule) == "새 파일 없음, 빈 파일, 1,200행 미만, 필수 열 없음"
    assert flow.days_text([2, 0]) == "매주 월, 수"


# --- automatic checking -------------------------------------------------------------

@pytest.fixture
def tasks(monkeypatch):
    tasks = {}
    monkeypatch.setattr(windows, "enable_task", lambda name, args: tasks.update({name: args}))
    monkeypatch.setattr(windows, "disable_task", lambda name: tasks.pop(name))
    monkeypatch.setattr(windows, "task_enabled", lambda name: name in tasks)
    return tasks


def test_saving_never_turns_checking_on(world, tasks):
    path = world.write("결과_1.csv", rows(1), at("08:00", 13))
    data_dir = str(world.folder.parent / "data")
    assert flow.save(data_dir, flow.new_draft(str(path)), at("12:00", 13)) == 1
    assert tasks == {} and world.store.rules()[0].name == "결과_1"


def test_auto_check_states(world, tasks):
    world.time = at("09:00")
    auto = flow.AutoCheck(world.store, "시험용", ["--x"], world)
    assert (auto.on, auto.state()) == (False, "off")
    auto.begin()
    assert auto.state() == "switching"
    auto.finish(auto.turn_on())
    assert tasks == {"시험용": ["--x"]} and auto.state() == "starting"
    world.time = at("09:16")
    assert auto.state() == "stalled"
    world.store.set("last_check", at("09:15").isoformat())
    assert auto.state() == "on"
    auto.begin()
    auto.finish()  # failed: nothing changed
    assert auto.on
    auto.begin()
    auto.finish(auto.turn_off())
    assert tasks == {} and auto.state() == "off"


def test_auto_check_follows_the_real_state(world, tasks):
    world.time = at("09:00")
    world.store.set("last_check", at("09:00", 12).isoformat())
    auto = flow.AutoCheck(world.store, "시험용", (), world)
    assert not auto.seen(auto.look())
    tasks["시험용"] = []
    assert auto.seen(auto.look()) and auto.state() == "on", "just switched on, so not stalled"
    assert not auto.seen(auto.look())
    tasks.clear()
    assert auto.seen(auto.look()) and auto.state() == "off"


def test_an_old_look_does_not_undo_our_own_switch(world, tasks):
    auto = flow.AutoCheck(world.store, "시험용", (), world)
    before = auto.look()
    auto.begin()
    tasks["시험용"] = []
    assert not auto.seen(auto.look()), "not while switching"
    auto.finish(True)
    assert not auto.seen(before) and auto.on


@pytest.mark.parametrize("code,xml,on", [
    (0, "<Settings><StartWhenAvailable>true</StartWhenAvailable></Settings>", True),
    (0, "<Settings><Enabled>false</Enabled></Settings>", False), (1, "", False)])
def test_a_task_switched_off_in_windows_counts_as_off(monkeypatch, code, xml, on):
    monkeypatch.setattr(windows, "_schtasks", lambda *a: type("Done", (), {"returncode": code, "stdout": xml}))
    assert windows.task_enabled("시험용") is on


def test_libraries_of_windows_are_not_looked_for(monkeypatch):
    """By name only those that Windows itself takes from its own folder, wherever a program is."""
    loaded = []
    monkeypatch.setattr(windows.ctypes, "WinDLL", lambda name, real=windows.ctypes.WinDLL, **k: (loaded.append(name), real(name, **k))[1])
    windows.wake_graphics()
    [graphics] = [name for name in loaded if "dxgi" in name.lower()]
    assert os.path.isabs(graphics) and os.path.isfile(graphics)
    source = "".join(path.read_text(encoding="utf-8") for path in Path(windows.__file__).parent.glob("*.py"))
    by_name = set(re.findall(r"""(?:WinDLL|OleDLL|CDLL|LoadLibrary)\(\s*["']([^"']+)""", source))
    assert by_name <= {"kernel32", "user32", "shell32", "ole32", "combase"}


def test_task_scheduler_is_called_by_its_full_path(tmp_path, monkeypatch):
    query = ["/query", "/tn", "결과 확인 도구 시험, 없는 작업"]  # only asks, for a task that does not exist
    program = windows.system_program("schtasks.exe")
    real = subprocess.run([program, *query], capture_output=True, text=True, encoding="oem", errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW)  # its language is that of the console it runs in
    shutil.copy(windows.system_program("hostname.exe"), tmp_path / "schtasks.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # some shells set it
    done = windows._schtasks(*query)
    assert (done.returncode, done.stdout, done.stderr) == (real.returncode, real.stdout, real.stderr) and real.stderr
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert windows.system_program("schtasks.exe") == program and os.path.isabs(program)


@pytest.mark.parametrize("length", [0, 5000])
def test_no_program_is_called_when_the_system_folder_is_not_known(monkeypatch, length):
    kernel = type("Kernel", (), {"GetSystemDirectoryW": staticmethod(lambda buffer, size: length)})
    monkeypatch.setattr(windows.ctypes, "WinDLL", lambda *a, **kw: kernel)
    monkeypatch.setattr(windows.subprocess, "run", lambda *a, **kw: pytest.fail("called"))
    with pytest.raises(OSError, match="Windows의 시스템 폴더를 찾지 못했습니다."):
        windows.system_program("schtasks.exe")
    for switch in windows.enable_task, windows.disable_task:
        with pytest.raises(OSError, match="시스템 폴더"):
            switch("시험용")
    assert windows.task_enabled("시험용") is False, "as when the task scheduler does not answer"


# --- the list ----------------------------------------------------------------------

def test_status_of_each_state(world):
    good = world.rule("정상_*.csv")
    world.write("정상_1.csv", rows(3), at("08:42"))
    bad, unknown = world.rule("문제_*.csv"), world.rule("깨짐.xlsx")
    world.write("깨짐.xlsx", b"broken", at("08:42"))
    new = flow.rule_status(world.store, good, at("12:00", 13), True)
    assert (new.state, new.word, new.to_do, new.needs_action) == (None, "첫 마감 전", "없음", False)
    assert new.next_check == "1월 14일 (수) 09:00"
    assert flow.rule_status(world.store, good, at("12:00", 13), False).needs_action
    world.check(at("09:01"))
    now = at("09:05")
    seen = [flow.rule_status(world.store, r, now, True) for r in (good, bad, unknown)]
    assert [s.state for s in seen] == ["정상", "문제 있음", "확인 불가"]
    assert [s.needs_action for s in seen] == [False, True, True]
    assert seen[0].checked and "08:42 수정" in seen[0].reason
    assert "다른 파일을 선택하세요" in seen[1].to_do and "직접 열어" in seen[2].to_do
    assert flow.list_summary(world.store, seen, now) == "문제 있음 1, 확인 불가 1, 정상 1    마지막 점검: 09:01"
    off = flow.rule_status(world.store, bad, now, False)
    assert off.next_check == "없음 (자동 점검 꺼짐)"
    world.store.toggle_false_alarm(seen[1].result_id, now)
    assert flow.rule_status(world.store, bad, now, True).false_alarm


def test_status_after_skipping_a_deadline(world):
    rule = world.rule("*.csv", at=at("08:55"), skip=at("09:00"))
    status = flow.rule_status(world.store, rule, at("08:56"), True)
    assert status.word == "다음 마감부터 점검" and "오늘 09:00 마감은 판정하지 않습니다" in status.reason


# --- words that bots leave by mistake ----------------------------------------------

@pytest.mark.parametrize("banned", [
    DEFAULT_BANNED, [], ["실패"], ["실패", *DEFAULT_BANNED], [DEFAULT_BANNED[0], "실패", *DEFAULT_BANNED[1:]],
    DEFAULT_BANNED[:2], [DEFAULT_BANNED[2], "a"], ["실패", "실패"]])
def test_saving_an_old_rule_keeps_its_banned_words(banned):
    rule = Rule("봇", "C:\\봇", "*.csv", banned=list(banned))
    on, own = engine.split_banned(rule.banned)  # what the screen shows
    saved = flow.with_conditions(rule, {**ON, "bot_errors": on, "banned": bool(own)}, {"banned": "\n".join(own)})
    assert saved.banned == banned
    opaque = flow.with_conditions(replace(rule, opaque=True, words=["합계"]), ON, {})
    assert opaque.banned == banned and opaque.words == ["합계"], "a file without word conditions keeps them"


def test_the_two_choices_about_banned_words():
    rule = Rule("봇", "C:\\봇", "*.csv")
    both = flow.with_conditions(rule, {**ON, "bot_errors": True, "banned": True}, {"banned": "실패\n오류\n실패"})
    assert both.banned == [*DEFAULT_BANNED, "실패", "오류"]
    assert flow.with_conditions(both, {**ON, "bot_errors": False, "banned": True}, {"banned": "실패"}).banned == ["실패"]
    assert flow.with_conditions(both, {**ON, "bot_errors": True, "banned": False}, {}).banned == DEFAULT_BANNED
    assert flow.problem_texts(both)[-2:] == ["AI 봇 오류 문구", "금지 단어 있음(실패, 오류)"]


# --- before and just after the deadline -----------------------------------------------

@pytest.mark.parametrize("name,content,to_do", [
    ("a.csv", b"", "봇은 실행됐지만 내용이 없습니다."),
    ("a.csv", rows(2), "빠진 행이나 열"),
    ("a.csv", rows(5) + "PENDING_DELIVERY_NOTICE", "찾은 글자를 확인하세요"),
    ("a.csv", rows(5) + "실패", "금지 단어가 있는 부분"),
    ("a.csv", rows(9), "이전 결과를 다시 저장했는지"),
    ("a.csv", b"\xff\xfe\x00\xd8\x00", "직접 열어"),
])
def test_a_bad_file_before_the_deadline(world, name, content, to_do):
    world.write("old.csv", rows(9), at("08:00", 13))
    rule = world.rule(min_rows=3, banned=[*DEFAULT_BANNED, "실패"])
    world.write(name, content, at("08:30"))
    assert world.check(at("08:40")) == []
    status = flow.rule_status(world.store, rule, at("08:41"), True)
    assert (status.state, status.phase, status.word) == (None, flow.EARLY, "마감 전, 문제 발견"), status
    assert name in status.reason and to_do in status.to_do and status.needs_action
    assert status.note == "아직 확정되지 않았습니다. 오늘 09:00 마감에 판정합니다."
    late = flow.rule_status(world.store, rule, at("09:01"), True)
    assert late.phase == flow.EARLY and "곧 판정합니다" in late.note, "it does not vanish until the next look"
    assert world.notices == [], "only the deadline decides"
    world.write(name, rows(6), at("08:50"))
    world.check(at("08:55"))
    assert flow.rule_status(world.store, rule, at("08:56"), True).state == "정상"


def test_a_bad_file_after_a_normal_day(world):
    rule = world.rule()
    world.write("a.csv", rows(5), at("08:30"))
    world.check(at("09:01"))
    world.write("b.csv", b"", at("08:30", 15))
    world.check(at("08:40", 15))
    status = flow.rule_status(world.store, rule, at("08:41", 15), True)
    assert (status.state, status.phase) == ("정상", flow.EARLY) and status.last_check.startswith("정상, 1월 14일")
    world.check(at("09:01", 15))
    status = flow.rule_status(world.store, rule, at("09:02", 15), True)
    assert (status.state, status.phase) == ("문제 있음", "")


def test_waiting_for_a_file_is_no_problem(world):
    rule, fixed = world.rule(), world.rule("b.csv", check_new=False)
    unlock = None
    try:
        for step in range(3):
            world.check(at(f"08:{1 + step}0"))
            for r in (rule, fixed):
                status = flow.rule_status(world.store, r, at(f"08:{1 + step}1"), True)
                assert (status.phase, status.word) == ("", "첫 마감 전"), status
            if step == 0:
                world.write("x.csv", rows(3), at("08:00", 13))  # older than the rule
            if step == 1:
                unlock = exclusive_handle(world.write("a.csv", rows(5), at("08:25")))
        assert "사용 중" in world.store.waiting(rule.id), world.store.waiting(rule.id)
        assert world.check(at("09:02")) == [("문제 있음", "이름 조건에 맞는 파일이 없습니다.")]
        again = flow.rule_status(world.store, rule, at("09:03"), True)
        assert (again.state, again.word, again.phase) == (None, "다시 점검 중", flow.AGAIN)
        assert again.next_check == "1월 15일 (목) 09:00" and "오늘 09:00 마감 결과입니다" in again.note
    finally:
        unlock and unlock()


def failed_then_passed(world, **kw):
    """The file of today was emptied after it had passed, and just after the deadline the one of tomorrow came."""
    rule = world.rule("a*.csv", **{"hours": 24, **kw})
    world.write("a1.csv", rows(5), at("08:40"))
    world.check(at("08:45"))
    world.write("a1.csv", b"", at("08:55"))
    world.write("a2.csv", rows(6), at("09:00") + timedelta(seconds=1))
    assert [state for state, _ in world.check(at("09:01"))] == ["문제 있음", "정상"]
    return rule


def test_a_failure_is_not_hidden_by_the_next_result(world):
    import summary
    rule = failed_then_passed(world)
    problem = world.store.last_result(rule.id, at("09:01"))
    for now in (at("09:02"), at("12:00")):
        status = flow.rule_status(world.store, rule, now, True)
        assert (status.state, status.word, status.result_id) == ("문제 있음", "문제 있음", problem["id"])
        assert status.reason == problem["reason"] and "내용이 없습니다" in status.to_do and status.needs_action
        assert status.last_check == "09:01 (09:00 마감)" and status.next_check == "1월 16일 (금) 09:00"
        assert summary.headline([status], "on", at("09:01"), at("09:00", 16), now)[0] == "확인 필요 1건"
    later = flow.rule_status(world.store, rule, at("12:00") + timedelta(seconds=1), True)
    assert (later.state, later.phase) == ("정상", "") and "a2.csv" in later.reason
    world.store.toggle_false_alarm(problem["id"], at("09:03"))
    assert flow.rule_status(world.store, rule, at("09:04"), True).state == "정상", "the user has seen it"


@pytest.mark.parametrize("time,counts", [("09:30", "정상 0, 문제 1"), ("18:00", "정상 1, 문제 0")])
def test_the_daily_notice_counts_what_the_list_shows(world, time, counts):
    failed_then_passed(world)
    world.store.set("alive_time", time)
    world.notices.clear()
    world.check(at(time), scheduled=True)
    assert world.notices == [("결과 확인 도구", f"점검 중: {counts}, 확인 불가 0")]


def test_the_usual_interval_shows_what_it_always_did(world):
    rule = world.rule("a*.csv")
    assert [state for state, _ in world.check(at("09:01"))] == ["문제 있음"]
    world.write("a0.csv", rows(4), at("09:03"))
    world.check(at("09:04"))  # it came late
    engine.save_rule(world.store, replace(rule, time="11:00"), at("09:05"))  # the next deadline is less than 3 hours away
    world.write("a1.csv", rows(5), at("09:10"))
    assert [state for state, _ in world.check(at("09:15"))] == ["정상"]
    assert flow.rule_status(world.store, world.store.rule(rule.id), at("09:16"), True).state == "정상"


def test_a_deadline_that_nobody_has_looked_at(world):
    rule = world.rule()
    status = flow.rule_status(world.store, rule, at("09:02"), True)
    assert (status.word, status.reason) == ("점검 대기 중", "오늘 09:00 마감은 아직 점검하지 않았습니다.")
    assert status.next_check == "1월 15일 (목) 09:00"


def reasons_in(module):
    """Every text that engine.py or files.py can give as a reason, with something in the gaps."""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in (
                "Busy", "Unreadable", "Broken", "Verdict", "append"):
            for arg in node.args:
                parts = arg.values if isinstance(arg, ast.JoinedStr) else [arg]
                text = "".join(p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else "7" for p in parts)
                if text.endswith("."):
                    yield text


def test_every_reason_leads_to_its_own_advice():
    no_file = [text for module in (engine, files) for text in reasons_in(module)
               if flow._to_do(f"빈 파일입니다.csv: {text}") == flow.NO_FILE_TO_DO]
    assert set(no_file) == {
        "이름 조건에 맞는 파일이 없습니다.", "7 이름 조건에 맞는 파일이 없습니다.", "파일이 없어졌습니다.",
        "7: 파일이 없어졌습니다.", "7: 마감 후에 수정된 파일입니다."}, "the last two only explain a normal result"


@pytest.mark.parametrize("reason,to_do", [  # saved by the version before the new wording
    ("09:00까지 새 파일 없음(이름 규칙에 맞는 파일이 하나도 없음)", "봇이 실행됐는지"),
    ("09:00까지 새 파일 없음. a.csv의 내용이 직전 결과(b.csv)와 같음", "이전 결과를 다시"),
    ("파일이 비어 있음(0바이트)", "내용이 없습니다"), ("2행뿐임(최소 3행)", "빠진 행"),
    ("있으면 안 되는 단어가 있음: x", "금지 단어"), ("엑셀 파일을 열 수 없음(깨졌거나 암호가 걸림)", "직접 열어"),
    ("마감 때 점검하지 못함", "PC가 켜져"), ("마감 10분 뒤에도 판정할 수 없음. 다른 프로그램이 파일을 잠그고 있음", "사용 중인 프로그램"),
])
def test_old_reasons_get_the_same_advice(reason, to_do):
    assert to_do in flow._to_do(reason)


OFF_OR_LOOK = "결과에 원래 들어가는 글자이면 \"수정\"에서 \"AI 봇 오류 문구 점검\"을 끄고, 아니면 봇의 실행 기록을 확인하세요."


@pytest.mark.parametrize("reason,first", [
    ('색상.json: AI 봇 오류 문구가 있습니다. 찾은 글자: "properties".', "파일을 열어 찾은 글자를 확인하세요."),
    ("색상.json: AI 봇 오류 문구가 있습니다.",  # saved by 0.1.0, which did not name what it had found
     '파일을 열어 "$schema", "properties", PENDING_DELIVERY_NOTICE 중 어떤 글자가 있는지 확인하세요.'),
])
def test_advice_about_bot_errors_does_not_claim_that_the_bot_failed(reason, first):
    assert flow._to_do(reason) == f"{first} {OFF_OR_LOOK}"
    both = flow._to_do(reason + " 금지 단어가 있습니다. 찾은 단어: 실패.")
    assert both == f"{first} {OFF_OR_LOOK} 파일을 열어 금지 단어가 있는 부분을 확인하세요."


def test_a_normal_result_from_a_file_of_another_kind(world):
    example = world.write("매출_20260113.csv", rows(1), at("08:00", 13))
    rule = world.rule("매출_*.csv", example=str(example))
    world.write("매출_환불_20260114.csv", rows(5), at("08:40"))
    assert [state for state, _ in world.check(at("09:01"))] == ["정상"] and world.notices == [], "the verdict stays"
    status = flow.rule_status(world.store, rule, at("09:02"), True)
    assert (status.state, status.word, status.other_kind) == ("정상", "정상, 파일 이름 확인", "매출_환불_20260114.csv")
    assert status.needs_action and "다른 봇의 파일이면" in status.to_do
    world.rule("재고.csv", at=at("09:03"))
    world.write("재고.csv", rows(7), at("17:00"))
    world.store.set("alive_time", "18:00")
    world.check(at("18:01"), scheduled=True)
    assert world.notices == [("결과 확인 도구", "점검 중: 정상 1, 파일 이름 확인 1, 문제 0, 확인 불가 0")]
    world.write("매출_20260115.csv", rows(6), at("08:40", 15))
    world.check(at("09:01", 15))
    status = flow.rule_status(world.store, rule, at("09:02", 15), True)
    assert (status.word, status.other_kind, status.to_do) == ("정상", "", "없음")


def test_edit_and_list_name_the_same_deadline(world):
    import summary
    rule = world.rule()
    assert flow.next_due(world.store, rule, at("08:00")) == at("09:00")
    world.write("a.csv", rows(5), at("08:30"))
    world.check(at("08:40"))
    now = at("08:45")
    assert flow.rule_status(world.store, rule, now, True).next_check == "1월 15일 (목) 09:00"
    assert summary.first_deadline(world.store, rule, now) == ("다음 마감", "내일 09:00", "")
    for change in ({"time": "10:00"}, {"days": [3]}, {"days": [2, 4], "time": "08:50"}):
        draft = replace(rule, **change)
        shown = flow.next_due(world.store, draft, now)
        flow.save(str(world.folder.parent / "data"), draft, now)
        assert flow.next_due(world.store, world.store.rule(rule.id), now) == shown
        world.store.save_rule(rule, now, [])


# --- which files a rule is for --------------------------------------------------------

def test_a_draft_keeps_the_team_number(world):
    for team in (1, 2):
        world.write(f"매출{team}팀_2026-01-13.csv", rows(team), at("08:00", 13))
    draft = flow.new_draft(str(world.folder / "매출2팀_2026-01-13.csv"))
    assert (draft.pattern, draft.name) == ("매출2팀_*.csv", "매출2팀") and flow.name_doubt(draft) == "number"
    for team in (1, 2):
        world.write(f"매출{team}팀_2026-01-12.csv", rows(team + 3), at("08:00", 12))
    assert flow.name_doubt(draft) == "", "both numbers came back"
    rule = world.rule(draft.pattern)
    world.write("매출1팀_2026-01-14.csv", rows(5), at("08:40"))
    assert [state for state, _ in world.check(at("09:01"))] == ["문제 있음"], "the file of another team is no result"
    alone = flow.new_draft(str(world.write("x1.csv", rows(1), at("08:00", 13))))
    assert (alone.pattern, alone.name) == ("x1.csv", "x1") and flow.name_doubt(alone) == "number"
    assert flow.name_doubt(replace(alone, pattern="x*.csv")) == "", "the user has decided"
    assert world.store.rule(rule.id).pattern == "매출2팀_*.csv"


def test_the_names_of_files_are_no_causes():
    """As the expression below finds them, which takes minutes for a long reason without a name."""
    slowly = re.compile(r"[^:]*\.\w+: ")
    pick = random.Random(7)
    for _ in range(5000):
        reason = "".join(pick.choice(["a", "가", ".", ":", ": ", " ", ".csv: ", "1", "_", "\n"]) for _ in range(pick.randrange(16)))
        assert flow._without_files(reason) == slowly.sub("", reason)
    assert flow._without_files("a.csv: 필수 열이 없습니다. 없는 열: " + "가" * 1_000_000).startswith("필수 열이 없습니다.")


def test_a_great_many_columns_are_not_all_shown():
    columns = [f"거래처 {i}번 금액" for i in range(16_000)]
    assert flow.listed(columns[:1500]) == ", ".join(columns[:1500]) and flow.listed([]) == ""
    text = flow.listed(columns)
    shown = text.count(",") - 1  # the last one is in the number
    assert len(text) < 40_000 and text == ", ".join(columns[:shown + 1]) + f" 외 {16_000 - shown - 1:,}개"
    assert flow.listed(["가" * 1_000_000, "나"]) == "가" * 1_000_000 + " 외 1개"
