"""plan.md section 9, one test per item. Times are virtual; files are real but temporary."""

import ast
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import engine
import files
import flow
from conftest import CREATED, DEADLINE, at, exclusive_handle, state_of
from store import DEFAULT_BANNED, Rule, Store

NORMAL, PROBLEM, UNKNOWN = engine.NORMAL, engine.PROBLEM, engine.UNKNOWN
HEAD = "날짜,거래처,매출\n"


def rows(n, tag="a"):
    return HEAD + "".join(f"2026-01-14,{tag}{i},{i}\n" for i in range(n))


def excel(n, tag="a"):
    return [["날짜", "거래처", "매출"]] + [["2026-01-14", f"{tag}{i}", i] for i in range(n)]


def problem(world, *expected, when="09:01"):
    [(state, reason)] = world.check(at(when))
    assert state == "문제 있음", reason
    for text in expected:
        assert text in reason
    assert len(world.notices) == 1
    return reason


def normal(world, *expected, when="09:01", late=False):
    [(state, reason)] = world.check(at(when))
    assert state == "정상", reason
    for text in expected:
        assert text in reason
    assert world.notices == []
    assert world.last()["checked"]
    assert bool(world.last()["late"]) == late
    return reason


def unknown(world, *expected, when="09:01"):
    [(state, reason)] = world.check(at(when))
    assert state == "확인 불가", reason
    for text in expected:
        assert text in reason
    assert [title for title, _ in world.notices] == ["확인 불가: 시험"]
    return reason


# --- failures: always "문제 있음" with the right reason ------------------------

def test_fail1_no_new_notice_file(world):
    world.write("알림_1.txt", "배포가 끝났습니다", at("08:50", 13))
    world.rule("알림_*.txt")
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.")


def test_fail1_notice_replaced(world):
    world.rule("알림_*.txt")
    world.write("알림_1.txt", "PENDING_DELIVERY_NOTICE", at("08:50"))
    problem(world, "AI 봇 오류 문구가 있습니다")


@pytest.mark.parametrize("pattern,content,reason", [
    ("*.txt", b"", "0바이트"),
    ("*.csv", b"", "0바이트"),
    ("*.xlsx", b"", "0바이트"),
    ("*.txt", " \r\n\t\n ", "공백만"),
    ("*.txt", "\ufeff\u00a0\n", "공백만"),
    ("*.csv", "\n , ,\n\n", "공백만|머리글만"),
    ("*.xlsx", [[" ", None], [None, " "]], "공백만"),
    ("*.csv", HEAD, "머리글만"),
    ("*.csv", HEAD + ",,\n\n", "머리글만"),
    ("*.xlsx", excel(0), "머리글만"),
])
def test_fail2_empty(world, pattern, content, reason):
    world.rule(pattern)
    world.write("결과" + pattern[1:], content, at("08:50"))
    got = problem(world)
    assert any(r in got for r in reason.split("|"))


@pytest.mark.parametrize("ext,make", [("csv", rows), ("xlsx", excel)])
def test_fail3_fewer_rows_than_source(world, ext, make):
    source = world.write("원본." + ext, make(80), at("08:00"), world.other)
    world.rule("*." + ext, source=str(source))
    world.write("결과." + ext, make(50), at("08:50"))
    problem(world, "결과가 50행으로 원본 80행보다")


def test_fail3_below_minimum_rows(world):
    world.rule(min_rows=100)
    world.write("결과.csv", rows(99), at("08:50"))
    problem(world, "99행으로 최소 100행보다 적습니다.")


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
def test_fail3_cell_cut_at_excel_limit(world, ext):
    world.rule("*." + ext)
    long = "가" * 32767
    world.write("결과." + ext, [["메모"], [long]] if ext == "xlsx" else f"메모\n{long}\n", at("08:50"))
    problem(world, "32,767자")


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
def test_fail4_missing_column(world, ext):
    world.rule("*." + ext, columns=["거래처", "매출"])
    data = [["날짜", "매출"], ["1", "2"]]
    world.write("결과." + ext, data if ext == "xlsx" else "날짜,매출\n1,2\n", at("08:50"))
    problem(world, "필수 열이 없습니다. 없는 열: 거래처.")


def test_fail4_missing_word(world):
    world.rule("*.txt", words=["합계"])
    world.write("결과.txt", "내용은 있음", at("08:50"))
    problem(world, "필수 단어가 없습니다. 없는 단어: 합계.")


@pytest.mark.parametrize("name", ["결과.json", "결과.csv", "결과.xlsx"])
def test_fail4_raw_schema(world, name):
    schema = '{"$schema": "https://json-schema.org",\n"type": "object",\n"properties": {"name": {}}}'
    world.rule("*." + name.split(".")[1])
    world.write(name, [["답변"], [schema]] if name.endswith("xlsx") else schema, at("08:50"))
    problem(world, 'AI 봇 오류 문구가 있습니다. 찾은 글자: "$schema", "properties".')
    assert world.store.db.execute("SELECT banned_found FROM results").fetchone()[0] == '"$schema", "properties"'


def test_the_check_for_bot_errors_says_what_it_looks_for(world):
    world.rule("*.txt")
    world.write("결과.txt", "Error: request timed out", at("08:50"))
    normal(world)  # the verdict is as before; only the words are honest about it
    assert world.last()["checked"] == '새 파일, 빈 파일 아님, AI 봇 오류 문구("$schema", "properties", PENDING_DELIVERY_NOTICE) 없음'


def test_only_files_changed_after_the_deadline(world):
    world.rule("결과_*.csv", min_rows=9)
    world.write("결과_1.csv", rows(1), at("09:00") + timedelta(seconds=20))
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다. 마감 후에 수정된 파일만 있습니다.")


@pytest.mark.parametrize("ext,make", [("csv", rows), ("xlsx", excel)])
def test_fail4_same_as_previous(world, ext, make):
    world.rule(f"결과_*.{ext}")
    world.write(f"결과_14.{ext}", make(5), at("08:50"))
    normal(world)
    if ext == "xlsx":  # Excel stores its save time inside; the content is still the same
        from unittest import mock
        with mock.patch("openpyxl.writer.excel.datetime") as fake:
            fake.datetime.now.return_value = datetime(2026, 1, 15, 8, 50)
            world.write(f"결과_15.{ext}", make(5), at("08:50", 15))
        a, b = (world.folder / f"결과_{d}.{ext}" for d in (14, 15))
        assert a.read_bytes() != b.read_bytes()
    else:
        world.write(f"결과_15.{ext}", make(5), at("08:50", 15))
    [(state, reason)] = world.check(at("09:01", 15))
    assert state == "문제 있음"
    assert "직전 결과" in reason and "내용이 같습니다." in reason


def test_fail5_only_yesterdays_file(world):
    world.write("결과.csv", rows(5), at("08:50", 13))
    world.rule()
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.", "1월 13일 (화) 08:50")


def test_fail5_yesterdays_accepted_file_only(world):
    world.rule("결과_*.csv")
    world.write("결과_14.csv", rows(5), at("08:50"))
    normal(world)
    [(state, reason)] = world.check(at("09:01", 15))
    assert state == "문제 있음" and "09:00까지 새 파일이 생성되지 않았습니다." in reason


def test_fail5_old_content_touched(world):
    path = world.write("결과.csv", rows(5), at("08:50", 13))
    world.rule()
    os.utime(path, (at("08:50").timestamp(),) * 2)
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.", "수정 시각만 바뀌고 내용은 이전과 같습니다.")


def test_new_file_after_deadline_is_a_problem(world):
    world.rule()
    world.write("결과.csv", rows(5), at("09:03"))
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.", "늦게 생성됐습니다. 수정 시각: 09:03, 파일: 결과.csv", when="09:05")


# --- a result that comes late belongs to the deadline it missed ------------------

def daily(world, *days, when="09:01"):
    """Check through each day like the scheduler would; return the states recorded."""
    states = []
    for day in days:
        for t in ("00:05", "08:55", when, "12:05", "20:05"):
            states += [state for state, _ in world.check(at(t, day))]
    return states


def test_late_file_does_not_cover_the_next_day(world):
    world.rule("결과_*.csv")
    assert [s for s, _ in world.check(at("09:01"))] == ["문제 있음"]
    world.write("결과_14.csv", rows(5), at("09:03"))
    assert world.check(at("09:06")) == []
    last = world.last()
    assert last["state"] == "문제 있음" and last["deadline"] == DEADLINE
    assert last["reason"].endswith("늦게 생성됐습니다. 수정 시각: 09:03, 파일: 결과_14.csv")
    assert daily(world, 15) == ["문제 있음"]  # the bot stopped the next day
    assert len(world.notices) == 2


def test_late_file_that_fails_is_not_called_late_result(world):
    world.rule(min_rows=10)
    world.check(at("09:01"))
    world.write("결과.csv", rows(5), at("09:03"))
    world.check(at("09:06"))
    assert "늦게" not in world.last()["reason"]


def test_extra_file_after_a_normal_day_does_not_cover_the_next_day(world):
    world.rule("결과_*.csv")
    world.write("결과_a.csv", rows(5), at("08:50"))
    normal(world)
    world.write("결과_b.csv", rows(6), at("09:03"))
    assert world.check(at("09:06")) == [] and world.last()["state"] == "정상"
    assert daily(world, 15) == ["문제 있음"]


def test_one_failure_then_evening_results_stay_normal(world):
    world.rule("결과_*.csv")
    assert daily(world, 14) == ["문제 있음"]
    for day in (14, 15, 16, 17):
        world.write(f"결과_{day}.csv", rows(5, f"d{day}-"), at("20:00", day))
        [(state, _)] = world.check(at("20:10", day))
        assert state == "정상" and world.last()["deadline"] == at("09:00", day + 1)
        assert world.check(at("09:01", day + 1)) == []
    assert len(world.notices) == 1  # only the first real failure


@pytest.mark.parametrize("seconds,state", [(-1, "문제 있음"), (0, "문제 있음"), (1, "정상")])
def test_three_hour_boundary(world, seconds, state):
    world.rule("결과_*.csv")
    world.write("결과_a.csv", rows(5), at("08:50"))
    normal(world)
    world.write("결과_b.csv", rows(6), DEADLINE + engine.LATE_RESULT + timedelta(seconds=seconds))
    daily(world, 15)
    assert world.last()["state"] == state and world.last()["deadline"] == at("09:00", 15)


def test_user_set_interval_is_used_as_is_on_a_daily_rule(world):
    world.rule("결과_*.csv", hours=24)
    world.check(at("09:01"))
    world.write("결과_14.csv", rows(5), at("09:03"))
    [(state, _)] = world.check(at("09:06"))  # inside the 24 hours the user asked for
    assert state == "정상" and world.last()["deadline"] == at("09:00", 15)


def test_user_set_short_interval(world):
    world.rule("결과_*.csv", hours=2)
    world.write("결과_a.csv", rows(5), at("06:59"))
    assert world.check(at("07:30")) == []
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.")
    world.write("결과_b.csv", rows(6), at("07:01", 15))
    [(state, _)] = world.check(at("07:30", 15))
    assert state == "정상"


def test_first_interval_starts_at_creation_not_three_hours_later(world):
    world.rule(time="13:00")  # created 12:00
    world.write("결과.csv", rows(5), at("12:30", 13))
    [(state, _)] = world.check(at("12:35", 13))
    assert state == "정상" and world.last()["deadline"] == at("13:00", 13)


@pytest.mark.parametrize("made,deadline,late", [
    ("09:03", "09:00", True), ("12:00", "09:00", True), ("12:01", "09:00", False),
    ("09:00", "09:00", False), ("08:50", "09:00", False), ("00:30", "23:00", True),
])
def test_hint_when_the_example_usually_comes_after_the_deadline(made, deadline, late):
    assert engine.looks_late(Rule("a", "b", "c", time=deadline), at(made)) is late


def test_turning_on_again_is_not_stalled(world):
    world.store.set("last_check", at("09:00", 12).isoformat())
    world.store.set("auto_since", at("09:00").isoformat())
    assert not engine.is_stalled(world.store, at("09:10")) and engine.is_stalled(world.store, at("09:16"))


# --- normal: no alarm at all ---------------------------------------------------

@pytest.mark.parametrize("case", ["notice", "text", "csv", "excel", "source", "columns", "newest"])
def test_ok_each_failure_rule(world, case):
    if case == "notice":
        world.rule("알림_*.txt")
        world.write("알림_2.txt", "배포가 끝났습니다", at("08:42"))
    elif case == "text":
        world.rule("*.md", words=["합계"])
        world.write("보고.md", "합계 12건", at("08:42"))
    elif case == "csv":
        world.rule(min_rows=120)
        world.write("결과.csv", rows(120), at("08:42"))
    elif case == "excel":
        world.rule("*.xlsx", sheet="요약", min_rows=120, columns=["매출"])
        world.write("결과.xlsx", excel(120), at("08:42"))
    elif case == "source":
        source = world.write("원본.xlsx", excel(80), at("08:00"), world.other)
        world.rule(source=str(source))
        world.write("결과.csv", rows(80), at("08:42"))
    elif case == "columns":
        world.rule(columns=["날짜", " 매출"])
        world.write("결과.csv", rows(50), at("08:42"))  # a round 50 is not suspicious
    elif case == "newest":
        world.write("결과_1.csv", rows(5, "old"), at("08:50", 13))
        world.rule("결과_*.csv")
        world.write("결과_2.csv", rows(6, "new"), at("08:42"))
    normal(world, "08:42 수정")


@pytest.mark.parametrize("encoding", ["cp949", "utf-8", "utf-8-sig", "utf-16"])
def test_ok_korean_names_and_encodings(world, encoding):
    world.rule("매출 보고서_*.csv", columns=["날짜", "거래처"], words=["서울상사"])
    world.write("매출 보고서_2026년 1월.csv", (HEAD + "1,서울상사,3\n").encode(encoding), at("08:50"))
    normal(world, "1행")


def test_ok_created_just_before_deadline(world):
    world.rule()
    assert world.check(at("08:58")) == []
    world.write("결과.csv", rows(5), DEADLINE - timedelta(seconds=2))
    [(state, _)] = world.check(DEADLINE + timedelta(seconds=1))
    assert state == "정상" and world.notices == []


def test_ok_exactly_at_deadline(world):
    world.rule()
    world.write("결과.csv", rows(5), DEADLINE)
    normal(world)


def test_ok_still_writing_then_complete(world):
    world.rule(min_rows=100)
    world.write("결과.csv", rows(10), at("08:50"))
    world.during_wait = lambda: world.write("결과.csv", rows(60), world.time)
    assert world.check(at("08:50")) == []
    assert "저장하는 중" in world.store.waiting(1)
    world.during_wait = None
    world.write("결과.csv", rows(100), at("08:54"))
    normal(world, "100행", when="08:55")


def test_ok_same_content_allowed(world):
    world.rule("결과_*.csv", allow_same=True)
    world.write("결과_14.csv", rows(5), at("08:50"))
    normal(world)
    world.write("결과_15.csv", rows(5), at("08:50", 15))
    normal_again = world.check(at("09:01", 15))
    assert normal_again[0][0] == "정상" and world.notices == []


def test_ok_confirmed_before_deadline_then_next_deadline(world):
    world.rule()
    world.write("결과.csv", rows(5), at("08:42"))
    [(state, _)] = world.check(at("08:45"))
    assert state == "정상" and world.last()["deadline"] == DEADLINE
    assert world.check(at("08:50")) == [] and world.check(at("09:01")) == []


def test_ok_failing_content_is_only_waiting_before_deadline(world):
    world.rule(min_rows=10)
    world.write("결과.csv", rows(5), at("08:30"))
    assert world.check(at("08:35")) == [] and world.notices == []
    assert "5행으로 최소 10행보다" in world.store.waiting(1)
    world.write("결과.csv", rows(10), at("08:40"))
    normal(world, when="08:45")


def test_ok_uncalculated_and_calculated_formulas(world):
    world.rule("*.xlsx", min_rows=2, banned=DEFAULT_BANNED)
    world.write("결과.xlsx", [["합계"], ["=1+1"], ["=2+2"]], at("08:50"))
    normal(world, "2행")


def test_ok_pdf_only_existence_and_size(world):
    world.rule("*.pdf", opaque=True)
    world.write("보고서.pdf", b"%PDF-1.7\n\x00\xff\"$schema\"", at("08:50"))
    normal(world)
    assert "내용 점검 안 함" in world.last()["checked"]


# --- unknown: never normal -------------------------------------------------------

def test_unknown_folder_missing(world):
    world.rule()
    world.folder.rmdir()
    unknown(world, "폴더를 열 수 없습니다.")


def test_unknown_locked_until_ten_minutes_after_deadline(world):
    world.rule()
    release = exclusive_handle(world.write("결과.csv", rows(5), at("08:50")))
    try:
        for when in ("08:55", "09:00", "09:05"):
            assert world.check(at(when)) == []
        unknown(world, "사용 중인 파일입니다.", when="09:10")
    finally:
        release()


def test_locked_then_released_in_time_is_normal(world):
    world.rule()
    release = exclusive_handle(world.write("결과.csv", rows(5), at("08:50")))
    assert world.check(at("09:00")) == []
    release()
    normal(world, when="09:05")


def test_unknown_old_file_locked_by_writer(world):
    path = world.write("결과.csv", rows(5), at("08:50", 13))
    world.rule()
    release = exclusive_handle(path)
    try:
        assert world.check(at("09:01")) == []
        unknown(world, "사용 중인 파일입니다.", when="09:11")
    finally:
        release()


def test_unknown_always_changing(world):
    world.rule()
    world.write("결과.csv", rows(1), at("08:59"))
    counter = iter(range(2, 99))
    world.during_wait = lambda: world.write("결과.csv", rows(next(counter)), world.time)
    for when in ("08:59", "09:00", "09:05"):
        assert world.check(at(when)) == []
    unknown(world, "저장하는 중", when="09:10")


@pytest.mark.parametrize("content", [b"PK\x03\x04 broken", b"not excel at all"])
def test_unknown_broken_excel(world, content):
    world.rule("*.xlsx")
    world.write("결과.xlsx", content, at("08:50"))
    unknown(world, "엑셀 파일을 열 수 없습니다.")


def test_unknown_truncated_excel(world):
    world.rule("*.xlsx")
    path = world.write("결과.xlsx", excel(200), at("08:50"))
    world.write("결과.xlsx", path.read_bytes()[:-200], at("08:50"))
    unknown(world, "엑셀 파일을 열 수 없습니다.")


@pytest.mark.parametrize("content", [
    rows(5, "가나").encode()[:-6] + "가".encode()[:2],
    (HEAD + '1,"열린 따옴표,3\n4,5,6\n').encode(),
    b"\x00\x01\x02\xff\xfe" * 20,
])
def test_unknown_broken_text(world, content):
    world.rule()
    world.write("결과.csv", content, at("08:50"))
    unknown(world)


def test_unknown_over_50mb(world):
    world.rule("*.txt")
    path = world.folder / "큰 파일.txt"
    with open(path, "wb") as f:
        f.seek(files.MAX_BYTES)
        f.write(b"x")
    os.utime(path, (at("08:50").timestamp(),) * 2)
    unknown(world, "50MB")


def test_unknown_source_missing(world):
    world.rule(source=str(world.other / "없음.csv"))
    world.write("결과.csv", rows(5), at("08:50"))
    assert world.check(at("09:01")) == []
    unknown(world, "원본", when="09:11")


def test_unknown_internal_error(world, monkeypatch):
    world.rule()
    world.write("결과.csv", rows(5), at("08:50"))
    monkeypatch.setattr(engine, "check_content", lambda *a: 1 / 0)
    assert world.check(at("09:01")) == []
    unknown(world, "오류", when="09:10")


def test_missed_deadline_without_passing_file(world):
    world.rule()
    unknown(world, "마감 시각에 점검하지 못했습니다.", when="14:00")


def test_missed_deadlines_are_all_backfilled(world):
    world.rule("결과_*.csv", min_rows=3)
    world.write("결과_14.csv", rows(5), at("08:50", 14))
    world.write("결과_15.csv", rows(1), at("08:50", 15))  # bad content, but nobody looked in time
    world.write("결과_17.csv", rows(6), at("08:50", 17))
    got = world.check(at("14:00", 17))
    assert [state for state, _ in got] == ["정상", "확인 불가", "확인 불가", "정상"]
    assert got[1][1] == got[2][1] == "마감 시각에 점검하지 못했습니다."
    assert world.last()["late"]
    assert world.notices == [("확인 불가: 시험", "마감 시각에 점검하지 못했습니다. (마감 2건)")]
    world.check(at("14:05", 17))
    assert len(world.notices) == 1, "never twice for the same deadline"


def test_one_notification_for_everything_missed(world):
    world.rule("가_*.csv", name="가")
    world.rule("나_*.csv", name="나")
    world.rule("다.xlsx", name="다")
    world.write("다.xlsx", b"broken", at("08:50", 16))
    assert len(world.check(at("09:01", 16))) == 9
    [(title, text), (unknown, lines)] = world.notices
    assert title == "문제 있음: 가 외 1건" and "가: 09:00까지" in text
    assert unknown == "확인 불가: 가 외 2건"
    assert lines.split("\n") == [
        "가: 마감 시각에 점검하지 못했습니다. (마감 2건)", "나: 마감 시각에 점검하지 못했습니다. (마감 2건)",
        "다: 마감 시각에 점검하지 못했습니다. (마감 2건)",
        "다: 다.xlsx: 엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다."]
    engine.run_check(world.store, world)  # "check now" in the window sends nothing
    assert len(world.notices) == 2


def test_a_locked_file_is_notified_once_after_ten_minutes(world):
    world.rule()
    unlock = exclusive_handle(world.write("결과.csv", rows(5), at("08:50")))
    try:
        for minute in ("08:55", "09:01", "09:06"):
            assert world.check(at(minute)) == [] and world.notices == []
        [(state, reason)] = world.check(at("09:11"))
        assert state == "확인 불가" and world.notices == [("확인 불가: 시험", reason)]
        world.check(at("09:16"))
        assert len(world.notices) == 1
    finally:
        unlock()


# --- saving after this deadline's result is already out ------------------------------

def plan(world, now, rule=None, **kw):
    rule = rule or Rule("시험", str(world.folder), "결과_*.csv", kind="csv")
    return engine.plan_save(world.store, replace(rule, **kw), now)


def saved_after_todays_result(world):
    """The bot finished at 08:50; the rule is saved at 08:55 with the default answer."""
    world.write("결과_14.csv", rows(5, "today"), at("08:50"))
    found = plan(world, at("08:55"))
    assert (found.deadline, found.file, found.modified) == (DEADLINE, "결과_14.csv", at("08:50"))
    return world.rule("결과_*.csv", at=at("08:55"), skip=found.deadline)


def test_saved_after_todays_result_then_normal_next_day(world):
    rule = saved_after_todays_result(world)
    assert daily(world, 14) == [] and world.last() is None  # not judged, and never shown as normal
    assert engine.window(rule, None) == (at("12:00"), at("09:00", 15))
    world.write("결과_15.csv", rows(5, "tomorrow"), at("08:50", 15))
    assert daily(world, 15) == ["정상"]
    assert world.notices == []


def test_saved_after_todays_result_then_the_bot_stops(world):
    saved_after_todays_result(world)
    # one more file for the deadline that is not judged must not cover the next day either
    world.write("결과_14b.csv", rows(6, "again"), at("08:58"))
    assert daily(world, 14, 15) == ["문제 있음"]
    assert world.last()["deadline"] == at("09:00", 15) and len(world.notices) == 1


def test_existing_file_is_still_not_new_after_skipping(world):
    saved_after_todays_result(world)
    os.utime(world.folder / "결과_14.csv", (at("08:50", 15).timestamp(),) * 2)
    assert daily(world, 14, 15) == ["문제 있음"] and "이전과 같습니다" in world.last()["reason"]


def test_choosing_this_deadline_needs_another_new_file(world):
    world.write("결과_14.csv", rows(5), at("08:50"))
    world.rule("결과_*.csv", at=at("08:55"))
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.")


def test_no_question_without_a_result_in_this_interval(world):
    assert plan(world, at("08:55")).deadline is None
    world.write("결과_13.csv", rows(5), at("08:50", 13))
    world.write("결과_13b.csv", rows(6), at("12:00", 13))  # within 3 hours: yesterday's late result
    world.write("다른 봇.csv", rows(6), at("08:50"))
    assert plan(world, at("08:55")).deadline is None
    world.rule("결과_*.csv", at=at("08:55"))
    problem(world, "09:00까지 새 파일이 생성되지 않았습니다.")  # this deadline counts, as before


@pytest.mark.parametrize("made,hours,asked", [
    (at("12:01", 13), None, True), (at("06:59"), 2, False), (at("07:01"), 2, True),
    (at("09:30", 13), 48, True), (at("08:59", 13), 48, False),
])
def test_question_uses_the_interval_of_the_rule(world, made, hours, asked):
    world.write("결과_1.csv", rows(5), made)
    assert (plan(world, at("08:55"), hours=hours).deadline == DEADLINE) is asked


def test_question_for_a_weekly_rule(world):
    world.write("결과_1.csv", rows(5), at("08:00"))  # Wednesday; the rule is for Fridays
    assert plan(world, at("08:55"), days=[4]).deadline == at("09:00", 16)
    assert plan(world, at("08:55"), days=[4], hours=24).deadline is None


def test_question_when_an_edit_makes_the_same_situation(world):
    rule = world.rule("결과_*.csv")
    world.write("새이름_1.csv", rows(5), at("08:30"))
    assert plan(world, at("08:40"), rule, min_rows=3).deadline is None  # the place is the same: nothing to ask
    found = plan(world, at("08:40"), rule, pattern="새이름_*.csv")
    assert found.deadline == DEADLINE
    engine.save_rule(world.store, replace(rule, pattern="새이름_*.csv"), at("08:40"), found.deadline)
    assert daily(world, 14) == []
    # a later edit of a condition keeps the choice
    engine.save_rule(world.store, replace(world.store.rule(rule.id), min_rows=3), at("08:45", 15))
    world.write("새이름_2.csv", rows(6), at("08:50", 15))
    assert daily(world, 15) == ["정상"] and world.notices == []


def test_changing_the_deadline_while_one_is_skipped_asks_again(world):
    rule = saved_after_todays_result(world)
    found = plan(world, at("08:56"), rule, time="10:00")
    assert found.deadline == at("10:00") and found.rule.skipped == ""
    engine.save_rule(world.store, replace(rule, time="10:00"), at("08:56"), found.deadline)
    assert world.check(at("10:01")) == []
    [(state, _)] = world.check(at("10:01", 15))
    assert state == "문제 있음"


def test_changing_the_deadline_does_not_hide_a_failing_new_file(world):
    rule = world.rule("결과_*.csv", min_rows=10)
    world.write("결과_14.csv", rows(5), at("08:30"))  # came after the rule was saved, and is too short
    assert plan(world, at("08:40"), rule, time="10:00").deadline is None


# --- deleting a rule --------------------------------------------------------------------

def test_deleted_rule_is_silent_but_its_history_stays(world):
    gone, kept = world.rule("a*.csv", name="지울 규칙"), world.rule("b*.csv", name="남길 규칙")
    world.write("b.csv", rows(5), at("08:50"))
    assert [s for s, _ in world.check(at("09:01"))] == ["문제 있음", "정상"]
    world.store.toggle_false_alarm(world.last(gone)["id"], at("09:02"))
    before = state_of(world.folder)
    world.store.delete_rule(gone.id, at("09:05"))
    assert state_of(world.folder) == before
    assert [r.name for r in world.store.rules()] == ["남길 규칙"]
    world.notices.clear()
    world.write("b2.csv", rows(6), at("08:50", 15))
    assert [s for s, _ in world.check(at("09:01", 15))] == ["정상"]  # the deleted rule would have failed
    world.check(at("18:01", 15), scheduled=True)
    assert world.notices == [("결과 확인 도구", "점검 중: 정상 1, 문제 0, 확인 불가 0")]
    old = world.last(gone)
    assert old["state"] == "문제 있음" and old["false_alarm_at"] and old["deadline"] == DEADLINE
    log = [r[0] for r in world.store.db.execute("SELECT what FROM log WHERE rule_id=?", (gone.id,))]
    assert log == ["규칙 만듦", "잘못된 경보 표시", "규칙 삭제"]
    assert world.store.rule(gone.id).name == "지울 규칙" and kept.id != gone.id


def test_rule_deleted_during_a_check_is_not_recorded(world):
    rule = world.rule()
    world.write("결과.txt", "x", at("08:50"))
    world.write("결과.csv", b"", at("08:50"))
    world.during_wait = lambda: world.store.delete_rule(rule.id, world.time)
    assert world.check(at("09:01")) == [] and world.last(rule) is None and world.notices == []


# --- the rest of section 9, and sections 5 and 6 -----------------------------------

def test_weekly_rule_looks_only_at_the_last_24_hours(world):
    world.rule(days=[4], hours=24)  # Friday
    world.write("결과.csv", rows(5), at("10:00", 14))
    assert world.check(at("10:05", 14)) == []
    [(state, reason)] = world.check(at("09:01", 16))
    assert state == "문제 있음" and "09:00까지 새 파일이 생성되지 않았습니다." in reason


def test_weekly_rule_without_limit_uses_the_whole_interval(world):
    world.rule(days=[4])
    world.write("결과.csv", rows(5), at("10:00", 14))
    [(state, _)] = world.check(at("10:05", 14))
    assert state == "정상" and world.last()["deadline"] == at("09:00", 16)


def test_new_condition_off_is_judged_at_the_deadline(world):
    world.write("결과.csv", rows(5), at("08:50", 10))
    world.rule(check_new=False)
    assert world.check(at("08:00")) == []
    normal(world)


def test_alive_notice_once_a_day(world):
    world.rule("a*.csv"), world.rule("b*.csv"), world.rule("c*.xlsx")
    world.write("a.csv", rows(5), at("08:50"))
    world.write("b.csv", rows(6), at("08:50"))
    world.write("c.xlsx", b"broken", at("08:50"))
    world.check(at("09:01"), scheduled=True)
    world.check(at("17:59"), scheduled=True)
    assert [t for t, _ in world.notices] == ["확인 불가: 시험"]
    world.notices.clear()
    world.check(at("18:01"), scheduled=False)  # a manual check proves nothing about the schedule
    assert world.notices == []
    world.check(at("18:02"), scheduled=True)
    world.check(at("18:07"), scheduled=True)
    assert world.notices == [("결과 확인 도구", "점검 중: 정상 2, 문제 0, 확인 불가 1")]
    world.store.set("alive_time", "07:30")
    world.check(at("07:31", 15), scheduled=True)
    assert len(world.notices) == 2


def test_stalled_after_fifteen_minutes(world):
    assert not engine.is_stalled(world.store, at("09:00"))
    world.rule()
    world.check(at("09:00"))
    assert not engine.is_stalled(world.store, at("09:15"))
    assert engine.is_stalled(world.store, at("09:16"))


def test_waits_ten_seconds_between_two_looks(world):
    world.rule()
    world.write("결과.csv", rows(5), at("08:50"))
    world.check(at("09:01"))
    assert world.slept == 10


def test_edit_keeps_history_and_takes_new_baseline(world):
    rule = world.rule()
    world.write("결과.csv", rows(5), at("08:42"))
    world.check(at("08:45"))
    world.write("새이름.txt", "예전 파일", at("08:46"))
    world.time = at("08:47")
    edited = world.store.rule(rule.id)
    edited.pattern, edited.kind, edited.time = "*.txt", "file", "10:00"
    engine.save_rule(world.store, edited, world.time)
    assert world.check(at("10:01")) == []  # today was already confirmed
    os.utime(world.folder / "새이름.txt", (at("09:30", 15).timestamp(),) * 2)
    [(state, reason)] = world.check(at("10:01", 15))
    assert state == "문제 있음" and "이전과 같습니다" in reason
    log = [r["what"] for r in world.store.db.execute("SELECT what FROM log")]
    assert log == ["규칙 만듦", "규칙 수정"]


def test_two_runs_record_and_notify_once(world, tmp_path):
    world.rule()
    other = Store(str(tmp_path / "data"))
    assert len(world.check(at("09:01"))) == 1
    assert engine.run_check(other, world) == []
    other.close()


def test_false_alarm_mark(world):
    world.rule()
    world.check(at("09:01"))
    world.store.toggle_false_alarm(world.last()["id"], at("09:02"))
    assert world.last()["false_alarm_at"]
    world.store.toggle_false_alarm(world.last()["id"], at("09:03"))
    assert world.last()["false_alarm_at"] is None


def test_notification_failure_does_not_stop_the_check(world):
    world.rule()

    def refuse(*_):
        raise OSError("refused")
    world.time = at("09:01")
    assert len(engine.run_check(world.store, world, refuse)) == 1
    assert world.store.get("last_check")


def test_no_file_content_is_stored(world, tmp_path):
    world.rule(words=["서울상사"])
    world.write("결과.csv", HEAD + "1,서울상사,비밀메모XYZ\n", at("08:50"))
    normal(world)
    world.store.close()
    assert "비밀메모XYZ".encode() not in (tmp_path / "data" / "data.db").read_bytes()
    world.store = Store(str(tmp_path / "data"))


# --- names, parsing, reading ----------------------------------------------------------

@pytest.mark.parametrize("name,pattern", [
    ("매출_2026-01-14.csv", "매출_*.csv"), ("[보고] 결과1.txt", "[보고] 결과1.txt"), ("결과.csv", "결과.csv")])
def test_a_pattern_matches_its_example(tmp_path, name, pattern):
    (tmp_path / name).write_text("x")
    (tmp_path / "~$결과.csv").write_text("x")
    assert list(files.snapshot(tmp_path, pattern)) == [name]


def test_wrong_recorded_excel_size_does_not_hide_rows(world):
    import io
    import zipfile
    path = world.write("a.xlsx", excel(30), CREATED)
    out = io.BytesIO()
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(out, "w") as dst:
        for n in src.namelist():
            data = src.read(n)
            if n.endswith("sheet1.xml"):
                assert b'ref="A1:C31"' in data
                data = data.replace(b'ref="A1:C31"', b'ref="A1:C2"')
            dst.writestr(n, data)
    assert files.parse(out.getvalue(), "excel").rows == 30


def test_reading_does_not_block_the_bot(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("old")
    with files.open_shared(path) as f:
        path.write_text("overwritten")
        os.rename(path, tmp_path / "b.txt")
        assert f.read() == b"overwritten"
        with pytest.raises(OSError):
            f.write(b"x")
    # Windows refuses to replace a file that anyone has open, so the file must be closed right after reading.
    files.read_bytes(tmp_path / "b.txt")
    (tmp_path / "c.txt").write_text("new")
    os.replace(tmp_path / "c.txt", tmp_path / "b.txt")
    assert (tmp_path / "b.txt").read_text() == "new"


@pytest.mark.parametrize("name,content", [("결과.xlsx", [["이름"]]), ("결과.csv", "이름\n"), ("결과.xlsx", b"broken")])
def test_a_table_whose_content_is_not_looked_at_says_so(world, name, content):
    """0.1.0 could save such a rule by mistake. The verdict stays; the reason says what to do."""
    rule = world.rule("*." + name.split(".")[1], opaque=True)
    world.write(name, content, at("08:50"))
    [(state, reason)] = world.check(at("09:01"))
    assert state == "정상" and reason == (
        f"08:50 수정: {name}. 표의 내용은 점검하지 않았습니다. \"수정\"에서 예시 파일을 다시 선택하세요")
    assert world.notices == [] and world.store.rule(rule.id) == rule, "what is saved is not changed"


def test_a_file_that_is_no_table_is_as_before(world):
    world.rule("*.docx", opaque=True)
    world.write("결과.docx", b"PK word", at("08:50"))
    assert world.check(at("09:01")) == [("정상", "08:50 수정: 결과.docx")]


BAD = "나_\ud800.csv"  # half of a letter: Windows takes such a name, and the database does not


@pytest.mark.parametrize("content", [rows(5), b""])
def test_a_name_with_half_a_letter_stops_only_its_own_rule(world, content):
    first = world.rule("가_*.csv", name="가")
    bad, last = world.rule("나_*.csv", name="나"), world.rule("다_*.csv", name="다")
    world.write("가_1.csv", rows(5), at("08:50"))
    world.write(BAD, content, at("08:50"))
    world.check(at("08:55"))
    assert "깨진 글자" in world.store.waiting(bad.id)
    assert sorted(state for state, _ in world.check(at("09:01"))) == [PROBLEM, UNKNOWN]
    assert [world.last(rule)["state"] for rule in (first, bad, last)] == [NORMAL, UNKNOWN, PROBLEM]
    assert world.last(bad)["reason"] == "나_\ufffd.csv: 파일 이름에 깨진 글자가 있어 점검하지 못했습니다."
    assert [title for title, _ in world.notices] == ["문제 있음: 다", "확인 불가: 나"]
    status = flow.rule_status(world.store, bad, at("09:02"), True)
    assert (status.state, status.to_do) == (UNKNOWN, "탐색기에서 파일 이름을 바꾸세요. 봇이 만든 이름이면 봇의 설정을 고치세요.")


def test_half_a_letter_in_what_is_said_about_a_file(world):
    """Of a file that is still being written after the deadline, or that is there when the rule is saved."""
    world.write(BAD, rows(5), at("08:00", 13))
    rule = world.rule("나_*.csv", name="나")
    assert [name for name, _ in world.store.known(rule.id).values()] == ["나_\ufffd.csv"]
    world.during_wait = lambda: world.write(BAD, rows(6), at("09:03"))
    world.check(at("09:02"))
    assert world.last(rule) is None and "나_\ufffd.csv: 파일을 저장하는 중입니다." in world.store.waiting(rule.id)


def test_real_slow_writer_is_seen_while_the_file_is_still_open(tmp_path):
    code = ("import sys,time\nf=open(sys.argv[1],'w')\n"
            "for i in range(40): f.write('x'*100); f.flush(); time.sleep(0.05)")
    bot = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "a.csv")])
    try:
        import time
        time.sleep(1)
        first = files.snapshot(tmp_path, "*.csv")
        time.sleep(0.5)
        assert first and files.snapshot(tmp_path, "*.csv") != first
    finally:
        bot.wait()


TWO_WAYS = {  # an open quote for the delimiter that the first line suggests, but every line divides evenly by another one
    "semicolons in the header": 'A,B;C;D\nfoo,"x;"""\n',
    "tabs in the header": '가,나\t다\t라\n1,"x\t"""\n',
    "one row of a tsv": '팀,담당\t작업(등록;수정;삭제)\r\n운영,김\t"실패\n재실행, ""SELECT 1;"""\r\n',
    "an inch sign and a cut": '상품,메모;상태\nA,27";완료\nB,"추가 발주;대기',
    "an inch sign and a cut row": '품목;코드,비고\n사과;10"형,"설명 시작',
    "a whole file with an inch sign": 'a,b;c\n10"형,"20;30\n',
}


@pytest.mark.parametrize("text", TWO_WAYS.values(), ids=TWO_WAYS)
def test_a_csv_that_divides_in_two_ways_is_neither_damaged_nor_counted(text):
    with pytest.raises(files.Unreadable) as error:
        files.parse(text.encode(), "csv")
    assert not isinstance(error.value, files.Broken)


@pytest.mark.parametrize("data", [
    "가,나\n1,다".encode()[:-1], "가,나\n1,다".encode()[:-2], "\ufeffa,b\n1,다".encode()[:-1],
    "a,b\n25°C·,다".encode()[:-1],  # only signs before the first Korean letter
    '가,나;다\n1,"열린;3\n'.encode(), '가;나,다\n1,"열린;3\n'.encode(),  # the other delimiter would fit every line
    '가\n"열린\n'.encode(),
])
def test_a_csv_that_was_cut_off_is_still_damaged(data):
    with pytest.raises(files.Broken):
        files.parse(data, "csv")


@pytest.mark.parametrize("data", ["h\n채元".encode("cp949"), "café,가".encode()[:-1]])
def test_a_text_that_can_be_either_is_neither_damaged_nor_fine(data):
    data.decode("cp949")
    with pytest.raises(files.Unreadable) as error:
        files.parse(data, "csv")
    assert not isinstance(error.value, files.Broken)


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_every_place_where_a_csv_can_be_cut(delimiter):
    lines = ['날짜|메모|금액', '1|"가,나;다"|3', '2|"그가 ""네"" 라고, 했다;"|4', '3|"두\n줄;,"|5', '']
    whole = "\n".join(lines).replace("|", delimiter).encode()
    for end in range(3, len(whole) + 1):
        cut = whole[:end]
        try:
            damaged = cut.decode().count('"') % 2 == 1
        except UnicodeDecodeError:
            damaged = True
        try:
            files.parse(cut, "csv")
            assert not damaged, cut
        except files.Broken:
            assert damaged, cut


def test_try_it_now_checks_content_only(world):
    path = world.write("예시.csv", rows(5), at("08:50", 1))
    rule = Rule("시험", str(world.folder), "*.csv", example=str(path), kind="csv", min_rows=10)
    assert engine.test_example(rule).reason.startswith("5행으로 최소 10행보다")
    rule.min_rows = 5
    assert engine.test_example(rule).outcome == "pass"


def test_source_code_has_no_network_module():
    banned = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "requests", "asyncio", "xmlrpc", "webbrowser"}
    for path in (Path(__file__).parent.parent / "src").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) else []
            assert not banned & {n.split(".")[0] for n in names}, path.name


# --- how the sentences fit together ----------------------------------------------

def test_reasons_read_as_sentences(world):
    world.rule("매출.csv", columns=["거래처", "잔액"], min_rows=100)
    world.write("매출.csv", rows(90), at("08:42"))
    assert problem(world) == "매출.csv: 90행으로 최소 100행보다 적습니다. 필수 열이 없습니다. 없는 열: 잔액."


def test_reason_of_a_late_file(world):
    world.rule("매출_*.xlsx")
    world.write("매출_13.xlsx", excel(3), at("08:42", 13))
    world.write("매출_14.xlsx", excel(4), at("09:20"))
    [(state, reason)] = world.check(at("09:01")) or [(None, "")]
    world.check(at("09:21"))
    assert state == "문제 있음" and world.last()["reason"] == (
        "09:00까지 새 파일이 생성되지 않았습니다. 최근 파일: 1월 13일 (화) 08:42. 늦게 생성됐습니다. 수정 시각: 09:20, 파일: 매출_14.xlsx")


def test_a_reason_saved_by_an_older_version_can_be_continued(world):
    world.rule("매출_*.csv")
    world.check(at("09:01"))
    with world.store.db:
        world.store.db.execute("UPDATE results SET reason='09:00까지 새 파일 없음(이름 규칙에 맞는 파일이 하나도 없음)'")
    world.write("매출_14.csv", rows(4), at("09:20"))
    world.check(at("09:21"))
    assert world.last()["reason"] == (
        "09:00까지 새 파일 없음(이름 규칙에 맞는 파일이 하나도 없음). 늦게 생성됐습니다. 수정 시각: 09:20, 파일: 매출_14.csv")


def test_a_notice_names_the_rule_once(world):
    world.rule("가_*.csv", name="가 봇")
    world.check(at("09:01"))
    [(title, text)] = world.notices
    assert title == "문제 있음: 가 봇" and text == world.last()["reason"]
    world.rule("나_*.csv", name="나 봇", at=at("10:00"))
    world.check(at("09:01", 15))
    title, text = world.notices[-1]
    assert title == "문제 있음: 가 봇 외 1건" and [line[:4] for line in text.split("\n")] == ["가 봇:", "나 봇:"]
