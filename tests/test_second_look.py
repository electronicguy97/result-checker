"""The look after the deadline at a result that passed before it. Times are virtual; files are real but temporary."""

import os
import sqlite3
from dataclasses import replace
from datetime import timedelta

import openpyxl
import pytest

import engine
import files
import flow
from conftest import DEADLINE, at, exclusive_handle
from store import Store
from test_engine import HEAD, TWO_WAYS, daily, excel, rows

NORMAL, PROBLEM, UNKNOWN = "정상", "문제 있음", "확인 불가"
GONE, NOT_SEEN = "마감 때 다시 점검했을 때는 파일이 없었습니다.", "마감 때 다시 점검하지 못했습니다."


def passed(world, name="결과.csv", content=None, pattern=None, made="08:40", **kw):
    """A rule whose result passed at 08:45, 15 minutes before its deadline."""
    rule = world.rule(pattern or "*." + name.split(".")[1], **kw)
    world.write(name, rows(5) if content is None else content, at(made))
    assert [state for state, _ in world.check(at("08:45"))] == [NORMAL]
    return rule


def row(world):
    [found] = world.store.db.execute("SELECT * FROM results WHERE deadline=?", (DEADLINE.isoformat(),))
    return dict(found)


def stays(world, *times, said=""):
    """No check at these times reports anything, and the result stays normal."""
    for when in times or ("09:01",):
        assert world.check(at(when)) == []
    assert row(world)["state"] == NORMAL and world.notices == []
    assert said in row(world)["reason"]


def becomes_a_problem(world, *expected, when="09:01"):
    [(state, reason)] = world.check(at(when))
    assert state == PROBLEM == row(world)["state"] and reason == row(world)["reason"]
    for text in expected:
        assert text in reason
    assert [title for title, _ in world.notices] == ["문제 있음: 시험"]
    assert row(world)["checked_at"] == world.time.isoformat()
    for later in ("09:06", "09:11", "09:16", "12:05"):
        assert world.check(at(later)) == []
    assert len(world.notices) == 1, "said once"
    return reason


# --- the same file --------------------------------------------------------------------

def test_an_unchanged_file_changes_nothing(world):
    passed(world)
    before = row(world), world.store.known(1)
    stays(world, "09:01", "09:06", "09:11")
    assert (row(world), world.store.known(1)) == before


@pytest.mark.parametrize("touched", [at("08:55"), DEADLINE + timedelta(seconds=30)])
def test_a_file_with_only_a_new_time_changes_nothing(world, touched):
    passed(world)
    before = row(world)
    os.utime(world.folder / "결과.csv", (touched.timestamp(),) * 2)
    stays(world, "09:01", "09:06")
    assert row(world) == before


def test_changed_content_that_passes_is_taken_over(world):
    passed(world)
    world.write("결과.csv", rows(9), at("08:55"))
    stays(world, said="08:55 수정, 9행: 결과.csv")
    new = row(world)
    assert new["row_count"] == 9 and new["sha"] == files.fingerprint(rows(9).encode(), "csv")
    os.utime(world.folder / "결과.csv", (at("08:50", 15).timestamp(),) * 2)
    [(state, reason)] = world.check(at("09:01", 15))
    assert state == PROBLEM and "수정 시각만 바뀌고 내용은 이전과 같습니다." in reason, "not new on the next day"


@pytest.mark.parametrize("content,kw,reason", [
    (b"", {}, "결과.csv: 빈 파일입니다(0바이트)."),
    (HEAD, {}, "머리글만 있고 내용이 없습니다."),
    (rows(2), {"min_rows": 3}, "2행으로 최소 3행보다 적습니다."),
    ("이름\n가\n", {"columns": ["매출"]}, "없는 열: 매출."),
    (rows(5) + "x,PENDING_DELIVERY_NOTICE,1\n", {}, "AI 봇 오류 문구가 있습니다."),
])
def test_a_file_that_no_longer_meets_the_conditions(world, content, kw, reason):
    passed(world, **kw)
    world.write("결과.csv", content, at("08:55"))
    becomes_a_problem(world, reason, "마감 전 점검에서는 정상이었습니다.")
    assert row(world)["file"] == "결과.csv" and flow.rule_status(world.store, world.store.rule(1), world.time, True).to_do


@pytest.mark.parametrize("name,good,bad", [
    ("결과.xlsx", excel(5), b"broken"),
    ("결과.csv", rows(5), (HEAD + '1,"열린 따옴표,3\n').encode()),
    ("결과.txt", "끝났습니다", b"\x00\x01\x02\xff\xfe" * 20),
])
def test_a_broken_file(world, name, good, bad):
    passed(world, name, good)
    world.write(name, bad, at("08:55"))
    becomes_a_problem(world, "손상")


def test_a_sheet_that_disappeared(world):
    passed(world, "결과.xlsx", excel(5), sheet="요약")
    book = openpyxl.Workbook()
    book.active.append(["x"])
    book.save(world.folder / "결과.xlsx")
    os.utime(world.folder / "결과.xlsx", (at("08:55").timestamp(),) * 2)
    becomes_a_problem(world, "'요약' 시트가 없습니다.")


def test_a_file_changed_after_the_deadline_says_nothing_about_it(world):
    passed(world)
    before = row(world)
    world.write("결과.csv", b"", at("09:00") + timedelta(seconds=20))
    stays(world, "09:01", "09:06", "09:11", said=f"{NOT_SEEN} 결과.csv: 마감 후에 수정된 파일입니다.")
    assert {**row(world), "reason": before["reason"]} == before


def test_a_file_changed_exactly_at_the_deadline_counts(world):
    passed(world)
    world.write("결과.csv", b"", DEADLINE)
    becomes_a_problem(world, "빈 파일입니다")


# --- a file that is gone, and other files ------------------------------------------------

def test_a_file_that_is_gone(world):
    passed(world)
    before = row(world)
    (world.folder / "결과.csv").unlink()
    stays(world, "09:01", "09:06", said=GONE)
    assert row(world)["reason"] == before["reason"] + ". " + GONE
    assert {**row(world), "reason": before["reason"]} == before


@pytest.mark.parametrize("first", ["empty", "gone"])
def test_another_new_file_of_the_same_interval(world, first):
    passed(world, "결과_1.csv", pattern="결과_*.csv")
    if first == "gone":
        (world.folder / "결과_1.csv").unlink()
    else:
        world.write("결과_1.csv", b"", at("08:58"))
    world.write("결과_2.csv", rows(7), at("08:55"))
    world.write("결과_3.csv", HEAD, at("08:56"))  # newer, but it fails
    stays(world, "09:01", "09:06", said="08:55 수정, 7행: 결과_2.csv")
    assert (row(world)["file"], row(world)["row_count"]) == ("결과_2.csv", 7)
    assert "결과_2.csv" in [name for name, _ in world.store.known(1).values()]


def test_a_renamed_result_is_still_the_result(world):
    passed(world, "결과_1.csv", pattern="결과_*.csv")
    os.rename(world.folder / "결과_1.csv", world.folder / "결과_최종.csv")
    stays(world, said="08:40 수정, 5행: 결과_최종.csv")


@pytest.mark.parametrize("name,when", [
    ("결과_옛.csv", at("11:00", 13)),  # before the rule
    ("결과_뒤.csv", at("09:00") + timedelta(seconds=30)),
])
def test_a_file_outside_the_interval_does_not_help(world, name, when):
    world.write("결과_옛.csv", rows(3, "old"), at("11:00", 13))
    passed(world, "결과_1.csv", pattern="결과_*.csv")
    world.write("결과_1.csv", b"", at("08:55"))
    world.write(name, rows(7), when)
    [(state, reason)] = world.check(at("09:01"))
    assert state == PROBLEM and "결과_1.csv: 빈 파일입니다" in reason
    assert ("늦게 생성" in reason) == (name == "결과_뒤.csv")


def test_late_result_of_the_day_before_does_not_help(world):
    world.rule("결과_*.csv")
    assert daily(world, 14) == [PROBLEM]
    world.write("결과_14.csv", rows(3, "late"), at("11:00"))
    world.write("결과_15.csv", rows(5), at("08:40", 15))
    assert [s for s, _ in world.check(at("08:45", 15))] == [NORMAL]
    world.write("결과_15.csv", b"", at("08:50", 15))
    assert [s for s, _ in world.check(at("09:01", 15))] == [PROBLEM]


def test_an_older_result_copied_under_a_new_name_does_not_help(world):
    world.write("결과_옛.csv", rows(3, "old"), at("11:00", 13))
    passed(world, "결과_1.csv", pattern="결과_*.csv")
    world.write("결과_1.csv", b"", at("08:55"))
    world.write("결과_복사.csv", rows(3, "old"), at("08:56"))
    becomes_a_problem(world, "결과_1.csv: 빈 파일입니다")


# --- an older file under the same name ------------------------------------------------------

OLDER = "마감 때 다시 점검했을 때는 이전 파일로 바뀌어 있었습니다."


def keeps_the_early_result(world, before, known):
    stays(world, said=OLDER)
    assert row(world) == {**before, "reason": f"{before['reason']}. {OLDER}"} and world.store.known(1) == known
    stays(world, "09:06", "09:11")
    assert row(world)["reason"].count(OLDER) == 1


def test_a_file_from_before_the_interval_is_no_new_result(world):
    passed(world, hours=1)
    before, known = row(world), world.store.known(1)
    world.write("결과.csv", rows(3, "old"), at("09:00", 13))  # copied back with its old time
    keeps_the_early_result(world, before, known)
    world.write("결과.csv", rows(3, "old"), at("08:50", 15))  # the bot really makes this one on the next day
    assert world.check(at("09:01", 15)) == [(NORMAL, "08:50 수정, 3행: 결과.csv")] and world.notices == []


def test_known_content_is_no_new_result(world):
    world.write("결과.csv", rows(3, "old"), at("11:00", 13))
    passed(world)
    before, known = row(world), world.store.known(1)
    world.write("결과.csv", rows(3, "old"), at("08:55"))
    keeps_the_early_result(world, before, known)
    world.write("결과.csv", rows(7), at("08:50", 15))
    assert [s for s, _ in world.check(at("09:01", 15))] == [NORMAL]


def test_the_result_of_the_day_before_is_no_new_result(world):
    passed(world)
    world.write("결과.csv", rows(9), at("08:55"))
    stays(world, said="9행")  # taken over
    world.write("결과.csv", rows(6), at("08:40", 15))
    assert [s for s, _ in world.check(at("08:45", 15))] == [NORMAL]
    world.write("결과.csv", rows(9), at("08:55", 15))
    assert world.check(at("09:01", 15)) == []
    assert world.last()["reason"] == f"08:40 수정, 6행: 결과.csv. {OLDER}" and world.last()["row_count"] == 6


def test_known_content_is_taken_over_where_the_rule_allows_it(world):
    world.write("결과.csv", rows(3, "old"), at("11:00", 13))
    passed(world, allow_same=True)
    world.write("결과.csv", rows(3, "old"), at("08:55"))
    stays(world, said="08:55 수정, 3행: 결과.csv")


@pytest.mark.parametrize("seconds,older", [(0, True), (1, False)])
def test_where_the_interval_begins(world, seconds, older):
    passed(world, hours=1)
    world.write("결과.csv", rows(3), at("08:00") + timedelta(seconds=seconds))
    stays(world, said=OLDER if older else "08:00 수정, 3행")


@pytest.mark.parametrize("content,reason", [
    (b"", "빈 파일입니다"), ((HEAD + '1,"열린,3\n').encode(), "손상"), (rows(3) + "PENDING_DELIVERY_NOTICE", "찾은 글자")])
def test_an_older_file_that_is_bad_is_still_a_problem(world, content, reason):
    passed(world, hours=1)
    world.write("결과.csv", content, at("09:00", 13))
    becomes_a_problem(world, reason)


# --- what cannot be seen --------------------------------------------------------------------

def test_a_locked_file(world):
    passed(world)
    release = exclusive_handle(world.folder / "결과.csv")
    try:
        before = row(world)
        stays(world, "09:01", "09:06")
        assert row(world) == before, "looks again for ten minutes"
        stays(world, "09:11", "09:16", said=f"{NOT_SEEN} 결과.csv: 다른 프로그램에서 사용 중인 파일입니다.")
    finally:
        release()


def test_a_locked_file_that_is_released_in_time(world):
    passed(world)
    world.write("결과.csv", b"", at("08:55"))
    release = exclusive_handle(world.folder / "결과.csv")
    stays(world, "09:01")
    release()
    becomes_a_problem(world, "빈 파일입니다", when="09:06")


def test_a_file_that_is_being_saved(world):
    passed(world)
    world.write("결과.csv", rows(6), at("08:55"))
    counter = iter(range(7, 99))
    world.during_wait = lambda: world.write("결과.csv", rows(next(counter)), at("08:59"))
    stays(world, "09:01", "09:06")
    assert NOT_SEEN not in row(world)["reason"]
    stays(world, "09:11", said=f"{NOT_SEEN} 결과.csv: 파일을 저장하는 중입니다.")


def test_the_same_content_saved_again_during_the_look(world):
    passed(world)
    before = row(world)
    world.during_wait = lambda: world.write("결과.csv", rows(5), at("09:01") + timedelta(seconds=5))
    stays(world, "09:01")
    assert row(world) == before, "nothing is settled while the file is being saved"
    world.during_wait = None
    stays(world, "09:06", "09:11")
    assert row(world) == before


def test_other_content_saved_during_the_look(world):
    passed(world)
    world.during_wait = lambda: world.write("결과.csv", b"", at("09:01") + timedelta(seconds=5))
    stays(world, "09:01")
    world.during_wait = None
    stays(world, "09:06", said=f"{NOT_SEEN} 결과.csv: 마감 후에 수정된 파일입니다.")


def test_a_file_that_is_being_saved_for_ten_minutes_after_the_deadline(world):
    passed(world)
    counter = iter(range(7, 99))
    world.during_wait = lambda: world.write("결과.csv", rows(next(counter)), world.time)
    stays(world, "09:01", "09:06")
    assert NOT_SEEN not in row(world)["reason"]
    stays(world, "09:11", said=f"{NOT_SEEN} 결과.csv: 파일을 저장하는 중입니다.")


def test_a_file_that_disappears_during_the_look_is_looked_for_again(world):
    passed(world)
    world.during_wait = lambda: (world.folder / "결과.csv").unlink(missing_ok=True)
    stays(world, "09:01")
    assert GONE not in row(world)["reason"], "it may be about to be replaced"
    stays(world, "09:06", said=GONE)


def test_a_folder_that_cannot_be_opened_is_not_a_missing_file(world):
    passed(world)
    os.rename(world.folder, world.folder.with_name("옮김"))
    stays(world, "09:01", "09:06")
    stays(world, "09:11", said=f"{NOT_SEEN} 폴더를 열 수 없습니다.")
    assert GONE not in row(world)["reason"]


@pytest.mark.parametrize("message", ["파일을 열 수 없습니다. 권한이 없거나 접근에 실패했습니다.", "50MB를 초과하는 파일입니다."])
def test_a_file_that_cannot_be_read_is_not_broken(world, monkeypatch, message):
    passed(world)
    if "50MB" in message:
        world.write("결과.csv", rows(9), at("08:55"))
        monkeypatch.setattr(files, "MAX_BYTES", 100)
    else:
        def refuse(path):
            raise files.Unreadable(message)
        monkeypatch.setattr(files, "read_bytes", refuse)
    stays(world, "09:01", "09:06")
    stays(world, "09:11", said=f"{NOT_SEEN} 결과.csv: {message}")


@pytest.mark.parametrize("source", ["gone", "broken", "locked"])
def test_a_source_that_cannot_be_read_is_not_a_broken_result(world, source):
    path = world.write("원본.xlsx", excel(5), at("08:00"), world.other)
    passed(world, source=str(path))
    world.write("결과.csv", rows(6), at("08:55"))
    release = lambda: None  # noqa: E731
    if source == "gone":
        path.unlink()
    elif source == "broken":
        world.write(path.name, b"broken", at("08:56"), world.other)
    else:
        release = exclusive_handle(path)
    try:
        stays(world, "09:01", "09:06")
        stays(world, "09:11", said=f"{NOT_SEEN} 결과.csv: 원본 파일을 확인하지 못했습니다.")
    finally:
        release()


def compared(world, content=None):
    """A result that passed against a source of 5 rows and then changed. Returns the source."""
    source = world.write("원본.csv", rows(5), at("08:00"), world.other)
    passed(world, "결과_1.csv", pattern="결과_*.csv", source=str(source))
    world.write("결과_1.csv", rows(6) if content is None else content, at("08:55"))
    return source


SOURCE_LATER = "원본 파일이 마감 후에 수정되어 행 수를 비교하지 못했습니다."


def test_a_source_changed_after_the_deadline_is_not_compared(world):
    compared(world)
    before = row(world)
    world.write("원본.csv", rows(9), DEADLINE + timedelta(seconds=1), world.other)
    stays(world, said=f"{NOT_SEEN} 결과_1.csv: {SOURCE_LATER}")
    assert row(world) == {**before, "reason": row(world)["reason"]}
    stays(world, "09:06")


@pytest.mark.parametrize("content", [b"", rows(6) + "PENDING_DELIVERY_NOTICE"])
def test_what_is_wrong_without_the_source_is_still_a_problem(world, content):
    compared(world, content)
    world.write("원본.csv", rows(9), DEADLINE + timedelta(seconds=1), world.other)
    assert SOURCE_LATER not in becomes_a_problem(world, "결과_1.csv: ")


def test_a_source_changed_up_to_the_deadline_is_compared(world):
    compared(world)
    world.write("원본.csv", rows(9), DEADLINE, world.other)
    becomes_a_problem(world, "결과가 6행으로 원본 9행보다 적습니다.")


def test_a_source_that_grows_does_not_judge_an_unchanged_result(world):
    source = world.write("원본.csv", rows(5), at("08:00"), world.other)
    passed(world, source=str(source))
    before = row(world)
    world.write("원본.csv", rows(9), at("08:58"), world.other)
    stays(world)
    assert row(world) == before


def test_the_first_verdict_compares_with_the_source_of_now(world):
    source = world.write("원본.csv", rows(9), at("09:00") + timedelta(seconds=30), world.other)
    world.rule(source=str(source))
    world.write("결과.csv", rows(6), at("08:50"))
    [(state, reason)] = world.check(at("09:01"))
    assert state == PROBLEM and "원본 9행보다" in reason


def test_another_file_that_cannot_be_compared_leaves_it_open(world):
    compared(world, b"")
    world.write("결과_2.csv", rows(7), at("08:56"))
    world.write("원본.csv", rows(9), DEADLINE + timedelta(seconds=1), world.other)
    stays(world, said=f"{NOT_SEEN} 결과_2.csv: {SOURCE_LATER}")


def test_a_text_that_only_looks_cut_off_is_no_damage(world):
    passed(world)
    world.write("결과.csv", "h\n채元".encode("cp949"), at("08:58"))
    stays(world, "09:01", "09:06")
    stays(world, "09:11", said=f"{NOT_SEEN} 결과.csv: 글자를 읽을 수 없습니다.")


NOT_COUNTED = "CSV 파일을 읽을 수 없습니다. 칸을 나누는 기호가 분명하지 않습니다."


@pytest.mark.parametrize("name", ["결과.csv", "결과.tsv"])
@pytest.mark.parametrize("text", TWO_WAYS.values(), ids=TWO_WAYS)
def test_a_csv_that_divides_in_two_ways_keeps_the_early_result(world, name, text):
    passed(world, name, kind="csv")
    before = row(world), world.store.known(1)
    world.write(name, text.encode(), at("08:58"))
    stays(world, "09:01", "09:06")
    assert (row(world), world.store.known(1)) == before
    stays(world, "09:11", said=f"{NOT_SEEN} {name}: {NOT_COUNTED}")
    after = row(world)
    assert [after[k] for k in ("sha", "file", "row_count")] == [before[0][k] for k in ("sha", "file", "row_count")]
    assert world.store.known(1) == before[1]


@pytest.mark.parametrize("min_rows", [0, 2])
@pytest.mark.parametrize("text", TWO_WAYS.values(), ids=TWO_WAYS)
def test_a_csv_that_divides_in_two_ways_gets_no_first_verdict(world, text, min_rows):
    world.rule("*.csv", min_rows=min_rows)
    world.write("결과.csv", text.encode(), at("08:56"))
    [(state, reason)] = world.check(at("09:01"))
    assert state == "확인 불가" and NOT_COUNTED in reason


def test_a_loose_csv_that_was_cut_keeps_the_early_result(world):
    cut = TWO_WAYS["an inch sign and a cut"]
    passed(world, content=cut + ' 중,다음주 입고"\n', min_rows=2)
    before = row(world)
    assert before["row_count"] == 2
    world.write("결과.csv", cut.encode(), at("08:58"))
    stays(world, "09:01", "09:06", "09:11", said=NOT_COUNTED)
    assert row(world)["sha"] == before["sha"]


@pytest.mark.parametrize("early", [True, False])
def test_the_rows_of_a_source_that_divides_in_two_ways_are_not_compared(world, early):
    source = world.write("원본.tsv", "h\n1\n", at("08:35"), world.other)
    if early:
        passed(world, content="h\n1\n2\n", source=str(source))
    else:
        world.rule("*.csv", source=str(source))
    world.write("원본.tsv", TWO_WAYS["one row of a tsv"].encode(), at("08:56"), world.other)
    world.write("결과.csv", "h\nx\n", at("08:57"))
    if early:
        return stays(world, "09:01", "09:11", said="원본 파일을 확인하지 못했습니다.")
    [(state, reason)] = world.check(at("09:01"))
    assert state == "확인 불가" and "원본 파일을 확인하지 못했습니다." in reason


def test_a_password_is_no_damage(world):
    passed(world, "결과.xlsx", excel(5))
    world.write("결과.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(500) + "EncryptedPackage".encode("utf-16-le"), at("08:55"))
    stays(world, "09:01", "09:06")
    stays(world, "09:11", said=NOT_SEEN)


def test_an_error_of_the_program_is_not_a_problem_of_the_file(world, monkeypatch):
    passed(world)
    world.write("결과.csv", rows(6), at("08:55"))
    monkeypatch.setattr(engine, "check_content", lambda *a: 1 / 0)
    stays(world, "09:01", "09:06")
    stays(world, "09:11", said=NOT_SEEN)


def test_an_empty_result_next_to_a_locked_new_file(world):
    passed(world, "결과_1.csv", pattern="결과_*.csv")
    world.write("결과_1.csv", b"", at("08:55"))
    release = exclusive_handle(world.write("결과_2.csv", rows(7), at("08:56")))
    try:
        stays(world, "09:01", "09:06")
        becomes_a_problem(world, "결과_1.csv: 빈 파일입니다", when="09:11")
    finally:
        release()


# --- when, and how often -----------------------------------------------------------------------

@pytest.mark.parametrize("when,looks", [("09:00", True), ("09:14", True), ("09:16", False), ("14:00", False)])
def test_only_within_fifteen_minutes(world, when, looks):
    passed(world)
    before = row(world)
    world.write("결과.csv", b"", at("08:55"))
    got = world.check(at(when))
    assert [s for s, _ in got] == [PROBLEM] * looks and (row(world) == before) != looks
    assert len(world.notices) == looks


def test_a_computer_that_was_off_for_days_leaves_old_results_alone(world):
    passed(world)
    before = row(world)
    world.write("결과.csv", b"", at("08:55"))
    assert [state for state, _ in world.check(at("14:00", 17))] == ["확인 불가"] * 3
    assert row(world) == before


def test_only_once_for_each_deadline(world):
    passed(world)
    stays(world, "09:01")
    before = row(world)
    world.write("결과.csv", b"", at("08:59"))  # a wrong clock or a restored file: too late
    stays(world, "09:06")
    assert row(world) == before
    world.write("결과.csv", rows(8), at("08:40", 15))
    assert [s for s, _ in world.check(at("08:45", 15))] == [NORMAL]
    world.write("결과.csv", b"", at("08:55", 15))
    assert [s for s, _ in world.check(at("09:01", 15))] == [PROBLEM], "the next deadline has its own look"


def test_a_clock_that_goes_back_does_not_open_an_old_deadline(world):
    passed(world, "결과_14.csv", pattern="결과_*.csv")
    stays(world, "09:01")
    world.write("결과_15.csv", rows(6), at("08:40", 15))
    assert [s for s, _ in world.check(at("08:45", 15))] == [NORMAL]
    assert world.check(at("09:01", 15)) == []
    results = [tuple(r) for r in world.store.db.execute("SELECT * FROM results")]
    for name in ("결과_14.csv", "결과_15.csv"):
        world.write(name, b"", at("08:50"))
    for day in (14, 15):  # back to the day before, and right again
        assert world.check(at("09:02", day)) == [] and world.notices == []
        assert world.store.second_look_at(1) == at("09:00", 15)
    assert [tuple(r) for r in world.store.db.execute("SELECT * FROM results")] == results


def test_the_mark_never_goes_back(world):
    passed(world)
    last = world.last()
    assert world.store.second_look({**last, "deadline": at("09:00", 15)}, at("09:01", 15), NORMAL, last["reason"])
    assert not world.store.second_look(last, at("09:01"), PROBLEM, "x")
    assert world.store.second_look_at(1) == at("09:00", 15) and row(world)["reason"] == last["reason"]


@pytest.mark.parametrize("edit_at", ["08:50", "09:30"])
@pytest.mark.parametrize("time", ["08:00", "00:10"])
def test_an_earlier_deadline_still_gets_its_look(world, edit_at, time):
    """The mark of the old deadline is later in the day than every new one."""
    rule = passed(world)
    if edit_at > "09:00":
        stays(world, "09:01")
        assert world.store.second_look_at(1) == DEADLINE
    edited(world, rule, edit_at, time=time)
    deadline = at(time, 15)
    world.write("결과.csv", rows(8), deadline - timedelta(minutes=20))
    assert [s for s, _ in world.check(deadline - timedelta(minutes=15))] == [NORMAL]
    world.write("결과.csv", b"", deadline - timedelta(minutes=5))
    assert [s for s, _ in world.check(deadline + timedelta(minutes=1))] == [PROBLEM]
    assert world.last()["deadline"] == deadline == world.store.second_look_at(1)


def test_two_checks_at_the_same_time_notify_once(world, tmp_path):
    passed(world)
    world.write("결과.csv", b"", at("08:55"))
    other, nested = Store(str(tmp_path / "data")), []

    def second():  # the other check runs through while this one waits
        world.during_wait = None
        nested.extend(engine.run_check(other, world, lambda *a: world.notices.append(a)))
    world.during_wait = second
    world.time = at("09:01")
    first = engine.run_check(world.store, world, lambda *a: world.notices.append(a))
    other.close()
    assert [state for _, state, _ in nested] == [PROBLEM] and first == [] and len(world.notices) == 1


def test_two_checks_that_judged_before_either_wrote(world, tmp_path):
    rule = passed(world)
    world.write("결과.csv", b"", at("08:55"))
    before, other = engine._snapshot_or_empty(rule), Store(str(tmp_path / "data"))
    real, nested = world.store.second_look, []

    def late(*a):
        nested.extend(engine._settle(other, rule, before, at("09:01")))
        return real(*a)
    world.store.second_look = late
    assert engine._settle(world.store, rule, before, at("09:01")) == [] and [s for _, s, _ in nested] == [PROBLEM]
    other.close()


def test_a_deadline_with_the_new_condition_off_is_judged_once(world):
    world.rule(check_new=False)
    world.write("결과.csv", rows(5), at("08:40"))
    assert world.check(at("08:45")) == [] and "마감에 맞춰" in world.store.waiting(1)
    assert [s for s, _ in world.check(at("09:01"))] == [NORMAL]
    world.write("결과.csv", b"", at("08:59"))
    stays(world, "09:06")


def test_a_result_first_judged_after_the_deadline_is_not_looked_at_again(world):
    world.rule()
    world.write("결과.csv", rows(5), at("08:40"))
    assert [s for s, _ in world.check(at("09:01"))] == [NORMAL]
    world.write("결과.csv", b"", at("08:59"))
    stays(world, "09:06")


def test_an_interval_that_starts_at_the_deadline(world):
    """With 24 hours the next result can pass while the last one is still being looked at."""
    passed(world, "결과_1.csv", pattern="결과_*.csv", hours=24)
    world.write("결과_1.csv", b"", at("08:55"))
    release = exclusive_handle(world.folder / "결과_1.csv")
    world.write("결과_2.csv", rows(7), at("09:00") + timedelta(seconds=20))
    assert [s for s, _ in world.check(at("09:01"))] == [NORMAL] and world.last()["deadline"] == at("09:00", 15)
    release()
    becomes_a_problem(world, "결과_1.csv: 빈 파일입니다", when="09:06")
    assert world.last()["state"] == NORMAL


# --- what follows ---------------------------------------------------------------------------------

def test_the_same_content_can_still_come_late(world):
    """The bot is run again and makes what had passed before it was destroyed."""
    passed(world)
    world.write("결과.csv", b"", at("08:55"))
    assert [s for s, _ in world.check(at("09:01"))] == [PROBLEM]
    world.write("결과.csv", rows(5), at("09:20"))
    assert world.check(at("09:21")) == []
    last = world.last()
    assert last["state"] == PROBLEM and last["late_file"] == "결과.csv" and "늦게 생성됐습니다" in last["reason"]
    assert daily(world, 15) == [PROBLEM], "and it does not cover the next day"


def test_marking_and_the_next_interval_work_as_before(world):
    rule = passed(world, "결과_1.csv", pattern="결과_*.csv")
    world.write("결과_1.csv", b"", at("08:55"))
    world.check(at("09:01"))
    last = world.last()
    world.store.toggle_false_alarm(last["id"], at("09:02"))
    assert world.last()["false_alarm_at"] and flow.rule_status(world.store, rule, at("09:03"), True).false_alarm
    assert engine.window(rule, last["deadline"]) == (at("12:00"), at("09:00", 15))
    world.write("결과_2.csv", rows(6), at("08:40", 15))
    assert daily(world, 15) == [NORMAL]
    assert len(world.notices) == 1


# --- a rule that was changed between the two looks ----------------------------------------------------

def edited(world, rule, when="08:50", **changes):
    engine.save_rule(world.store, replace(world.store.rule(rule.id), **changes), at(when))


def test_new_conditions_do_not_judge_an_unchanged_file(world):
    edited(world, passed(world), min_rows=100)
    stays(world, "09:01", "09:06")
    assert NOT_SEEN not in row(world)["reason"]


def test_a_changed_file_is_judged_by_the_conditions_of_now(world):
    edited(world, passed(world), min_rows=100)
    world.write("결과.csv", rows(50), at("08:55"))
    becomes_a_problem(world, "50행으로 최소 100행보다 적습니다.")


@pytest.mark.parametrize("kind", ["csv", "file"])
def test_reading_the_same_file_in_another_way_does_not_change_it(world, kind):
    edited(world, passed(world, "결과.xlsx", excel(5)), kind=kind)
    before = row(world)
    stays(world, "09:01", "09:11")
    assert row(world) == before


def test_another_folder_or_name_is_not_a_missing_file(world):
    rule = passed(world)
    before = row(world)
    edited(world, rule, folder=str(world.other))
    stays(world, "09:01", "09:11")
    assert row(world) == before


@pytest.mark.parametrize("changes", [{"time": "09:05"}, {"time": "08:55"}, {"days": [0, 1]}])
def test_a_deadline_the_rule_no_longer_has(world, changes):
    rule = passed(world)
    before = row(world)
    edited(world, rule, **changes)
    world.write("결과.csv", b"", at("08:52"))
    stays(world, "09:01", "09:06", "09:11")
    assert row(world) == before


def test_turning_off_the_new_condition_does_not_skip_the_look(world):
    edited(world, passed(world), check_new=False)
    world.write("결과.csv", b"", at("08:55"))
    becomes_a_problem(world, "빈 파일입니다")


def test_a_deleted_rule_is_silent(world):
    passed(world)
    world.write("결과.csv", b"", at("08:55"))
    world.store.delete_rule(1, at("08:56"))
    assert world.check(at("09:01")) == [] and world.notices == []


def test_a_rule_deleted_while_its_file_is_read_is_silent(world, tmp_path):
    passed(world)
    before = row(world)
    world.write("결과.csv", b"", at("08:55"))
    other, real = Store(str(tmp_path / "data")), world.store.second_look

    def delete_first(*a):
        other.delete_rule(1, at("09:01"))
        return real(*a)
    world.store.second_look = delete_first
    assert world.check(at("09:01")) == [] and world.notices == [] and row(world) == before
    assert world.store.get("second_look_1") is None, "nothing is written about it"
    other.close()


def test_the_mark_is_kept_in_the_settings(world):
    passed(world)
    stays(world)
    db = sqlite3.connect(world.folder.parent / "data" / "data.db")
    assert ("second_look_1", DEADLINE.isoformat()) in db.execute("SELECT * FROM settings").fetchall()
    db.close()


# --- many files at one deadline ------------------------------------------------------

def slow(world, monkeypatch, minutes, only=""):
    """Every file, or only this one, takes so long to read. Returns the names in the order in which they are read."""
    read, names = files.read_bytes, []

    def read_slowly(path):
        names.append(os.path.basename(path))
        if only in names[-1]:
            world.time += timedelta(minutes=minutes)
        return read(path)
    monkeypatch.setattr(files, "read_bytes", read_slowly)
    return names


def emptied(world, *names):
    """Rules whose results passed early and are empty by now."""
    rules = [world.rule(f"{name}.csv", name=name) for name in names]
    for name in names:
        world.write(f"{name}.csv", rows(5, name), at("08:40"))
    assert len(world.check(at("08:45"))) == len(names)
    for name in names:
        world.write(f"{name}.csv", b"", at("08:55"))
    return rules


def states(world, rules):
    return [world.store.last_result(rule.id, DEADLINE)["state"] for rule in rules]


def test_first_verdicts_come_before_second_looks(world, monkeypatch):
    emptied(world, "가")
    world.rule("나.csv", name="나")
    world.write("나.csv", b"", at("08:58"))
    names = slow(world, monkeypatch, 0)
    assert [state for state, _ in world.check(at("09:01"))] == [PROBLEM, PROBLEM]
    assert names == ["나.csv", "가.csv"] and [title for title, _ in world.notices] == ["문제 있음: 나", "문제 있음: 가"]


def test_second_looks_that_take_too_long_go_on_at_the_next_check(world, monkeypatch):
    rules = emptied(world, "가", "나", "다")
    names = slow(world, monkeypatch, 3)
    assert len(world.check(at("09:01"))) == 2 and names == ["가.csv", "나.csv"]
    assert states(world, rules) == [PROBLEM, PROBLEM, NORMAL] and len(world.notices) == 1
    before = world.store.last_result(rules[2].id)
    assert "다시 점검" not in before["reason"]
    assert len(world.check(at("09:08"))) == 1 and names[2:] == ["다.csv"]
    assert states(world, rules) == [PROBLEM] * 3 and len(world.notices) == 2


def test_a_second_look_that_never_had_its_turn_is_noted(world, monkeypatch):
    rules = emptied(world, "가", "나")
    known = world.store.known(rules[1].id)
    before = world.store.last_result(rules[1].id)
    slow(world, monkeypatch, 6)
    assert len(world.check(at("09:05"))) == 1
    after = world.store.last_result(rules[1].id)
    assert after == {**before, "reason": f"{before['reason']}. {NOT_SEEN} 점검할 파일이 많아 시간이 모자랐습니다."}
    assert world.store.known(rules[1].id) == known
    assert world.check(at("09:14")) == [] and states(world, rules) == [PROBLEM, NORMAL]


def day_rule_that_waits(world, monkeypatch, today):
    """A rule for the last 24 hours, whose result passed early and then became this, next to a rule that takes six minutes.
    The first file for the next deadline is there. Returns the results of the first rule, oldest first, on demand."""
    rule = passed(world, "오늘.csv", pattern="*.csv", hours=24)
    world.write("오늘.csv", today, at("08:55"))
    world.write("다음.csv", rows(7), DEADLINE + timedelta(seconds=30))
    world.rule("느림.txt", name="느림", folder=str(world.other))
    world.write("느림.txt", "x", at("08:58"), world.other)
    slow(world, monkeypatch, 6, "느림.txt")
    return lambda: [(r["state"], r["file"], r["reason"]) for r in world.store.db.execute(
        "SELECT * FROM results WHERE rule_id=? ORDER BY deadline", (rule.id,))]


def test_the_next_deadline_does_not_wait_for_a_second_look(world, monkeypatch):
    results = day_rule_that_waits(world, monkeypatch, b"")
    before = results()
    world.check(at("09:01"))
    today, following = results()
    assert [today] == before and following[:2] == (NORMAL, "다음.csv") and world.notices == []
    assert world.store.second_look_at(1) is None

    (world.folder / "다음.csv").unlink()  # taken away before the next check
    [(state, _)] = world.check(at("09:08"))
    assert state == PROBLEM and [state for state, *_ in results()] == [PROBLEM, NORMAL] and results()[1] == following
    assert [title for title, _ in world.notices] == ["문제 있음: 시험"]
    for later in ("09:13", "09:18", "12:05"):
        assert world.check(at(later)) == []
    assert results()[1] == following and len(world.notices) == 1
    world.check(at("09:01", 15))
    assert [state for state, *_ in results()] == [PROBLEM, NORMAL] and GONE in results()[1][2], "its own second look"


def test_content_that_came_again_for_the_next_deadline_is_not_an_older_file(world, monkeypatch):
    results = day_rule_that_waits(world, monkeypatch, rows(7))  # what the file for the next deadline has, too
    world.check(at("09:01"))
    assert [file for _, file, _ in results()] == ["오늘.csv", "다음.csv"]
    known = set(world.store.known(1))
    assert world.check(at("09:08")) == [] and world.notices == []
    today, following = results()
    assert today == (NORMAL, "오늘.csv", "08:55 수정, 7행: 오늘.csv") and following[:2] == (NORMAL, "다음.csv")
    assert set(world.store.known(1)) == known, "both fingerprints stay"


@pytest.mark.parametrize("today,again,said", [
    (7, 7, "직전 결과(다음.csv)와 내용이 같습니다."),
    (9, 7, "직전 결과(다음.csv)와 내용이 같습니다."),
    (9, 9, "이전 파일(오늘.csv)과 내용이 같습니다."),
])
def test_a_late_second_look_does_not_pass_for_the_latest_result(world, monkeypatch, today, again, said):
    """The next deadline had passed before this one was looked at again. What repeats either is a problem as before; the
    reason names the file of the latest deadline."""
    results = day_rule_that_waits(world, monkeypatch, rows(today))
    world.check(at("09:01"))
    assert world.check(at("09:08")) == [] and [file for _, file, _ in results()] == ["오늘.csv", "다음.csv"]
    world.write("셋째.csv", rows(again), at("08:50", 16))
    world.check(at("09:01", 15))
    [(state, reason)] = [r for r in world.check(at("09:01", 16)) if "셋째" in r[1]]
    assert state == PROBLEM and reason.endswith("셋째.csv: " + said)


def test_the_next_deadline_does_not_wait_when_the_second_look_is_given_up(world, monkeypatch):
    results = day_rule_that_waits(world, monkeypatch, b"")
    world.check(at("09:05"))
    today, following = results()
    assert today[0] == NORMAL and "시간이 모자랐습니다." in today[2] and following[:2] == (NORMAL, "다음.csv")
    assert world.check(at("09:14")) == [] and results() == [today, following] and world.notices == []


def test_first_verdicts_have_no_time_limit(world, monkeypatch):
    for name in "가나다":
        world.rule(f"{name}.csv", name=name)
        world.write(f"{name}.csv", b"", at("08:58"))
    slow(world, monkeypatch, 4)
    assert [state for state, _ in world.check(at("09:01"))] == [PROBLEM] * 3
    assert [title for title, _ in world.notices] == ["문제 있음: 가", "문제 있음: 나", "문제 있음: 다"]


def many_candidates(world, n=6):
    """A rule whose result passed early and is empty by now, next to n files that do not meet its conditions either."""
    passed(world, "결과_0.csv", pattern="결과_*.csv")
    world.write("결과_0.csv", b"", at("08:55"))
    for i in range(1, n + 1):
        world.write(f"결과_{i}.csv", HEAD, at("08:50") + timedelta(minutes=i))


def test_a_second_look_stops_between_files_and_says_nothing_yet(world, monkeypatch):
    many_candidates(world)
    new_problems(world, "나")
    before = world.store.last_result(1), world.store.known(1)
    with monkeypatch.context() as patch:
        names = slow(world, patch, 2, "결과_")
        assert len(world.check(at("09:01"))) == 1, "only the other rule"
    assert names == ["나.csv", "결과_0.csv", "결과_6.csv", "결과_5.csv"], "no more after five minutes"
    assert (world.store.last_result(1), world.store.known(1)) == before and world.store.second_look_at(1) is None
    [(state, reason)] = world.check(at("09:08"))
    assert state == PROBLEM and "결과_0.csv: 빈 파일입니다" in reason and len(world.notices) == 2


def test_a_second_look_that_never_gets_through_its_files_is_noted(world, monkeypatch):
    many_candidates(world)
    before = world.store.last_result(1), world.store.known(1)
    slow(world, monkeypatch, 2)
    assert world.check(at("09:01")) == [] and world.store.second_look_at(1) is None
    assert world.check(at("09:08")) == [] and world.notices == []
    assert world.store.last_result(1) == {
        **before[0], "reason": f"{before[0]['reason']}. {NOT_SEEN} 점검할 파일이 많아 시간이 모자랐습니다."}
    assert world.store.known(1) == before[1] and world.store.second_look_at(1) == DEADLINE


def test_a_second_look_that_finds_its_answer_late_keeps_it(world, monkeypatch):
    """The limit is for going on to another file. What is known by then is enough here."""
    passed(world)
    world.write("결과.csv", b"", at("08:55"))
    slow(world, monkeypatch, 7)
    assert [state for state, _ in world.check(at("09:01"))] == [PROBLEM] == [row(world)["state"]]


def test_the_next_deadline_does_not_wait_for_a_second_look_that_stops_between_files(world, monkeypatch):
    passed(world, "결과_0.csv", pattern="결과_*.csv", hours=24)
    world.write("결과_0.csv", b"", at("08:55"))
    for i in range(1, 6):
        world.write(f"결과_{i}.csv", HEAD, at("08:50") + timedelta(minutes=i))
    world.write("결과_다음.csv", rows(7), DEADLINE + timedelta(seconds=30))
    slow(world, monkeypatch, 2)
    assert [state for state, _ in world.check(at("09:01"))] == [NORMAL] and world.last()["file"] == "결과_다음.csv"
    assert row(world)["state"] == NORMAL and world.store.second_look_at(1) is None and world.notices == []


@pytest.mark.parametrize("jump", [-60, 60])
def test_the_limit_does_not_follow_the_clock_of_the_computer(world, monkeypatch, jump):
    """The clock is put right by minutes while the first of two results is looked at again."""
    rules = emptied(world, "가", "나")
    monkeypatch.setattr(world, "monotonic", lambda: 0, raising=False)
    slow(world, monkeypatch, jump, "가.csv")
    assert len(world.check(at("09:01"))) == 2 and states(world, rules) == [PROBLEM] * 2


# --- a check that is stopped --------------------------------------------------------------

class Stopped(BaseException):
    """Windows ends the check, or the computer is switched off."""


def stopped_at(world, monkeypatch, name):
    """The next check is stopped when it reads this file."""
    read = files.read_bytes

    def stop(path):
        if os.path.basename(path) == name:
            raise Stopped
        return read(path)
    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(files, "read_bytes", stop)
        world.check(at("09:01"))


def new_problems(world, *names):
    for name in names:
        world.rule(f"{name}.csv", name=name)
        world.write(f"{name}.csv", b"", at("08:58"))


def test_first_verdicts_are_notified_before_second_looks_begin(world, monkeypatch):
    emptied(world, "가")
    new_problems(world, "나", "다")
    world.rule("라.csv", name="라")
    release = exclusive_handle(world.write("라.csv", rows(5), at("08:58")))
    stopped_at(world, monkeypatch, "가.csv")
    assert [title for title, _ in world.notices] == ["문제 있음: 나", "문제 있음: 다"]
    [(state, _)] = world.check(at("09:06"))
    assert state == PROBLEM and [title for title, _ in world.notices[2:]] == ["문제 있음: 가"], "each is said once"
    world.check(at("09:11"))
    release()
    assert [title for title, _ in world.notices[3:]] == ["확인 불가: 라"]


def test_every_first_verdict_has_a_notification_of_its_own(world):
    new_problems(world, "가", "나", "다")
    release = exclusive_handle(world.write("나.csv", rows(5), at("08:58")))
    world.check(at("09:01"))  # 가 and 다 are problems, 나 waits
    release()
    assert [title for title, _ in world.notices] == ["문제 있음: 가", "문제 있음: 다"]
    assert [text for _, text in world.notices] == [world.store.last_result(i)["reason"] for i in (1, 3)]
    world.check(at("09:06"))
    assert len(world.notices) == 2, "each is said once"


def test_a_check_that_is_stopped_has_said_what_it_found(world, monkeypatch):
    new_problems(world, "가", "나", "다")
    world.write("나.csv", b"PK\xff\x00", at("08:58"))
    stopped_at(world, monkeypatch, "다.csv")
    assert [title for title, _ in world.notices] == ["문제 있음: 가", "확인 불가: 나"]
    world.check(at("09:06"))
    assert [title for title, _ in world.notices[2:]] == ["문제 있음: 다"], "nothing twice, nothing left out"


def test_nothing_new_is_no_notification(world):
    passed(world)
    world.rule("나.csv", name="나")
    world.write("나.csv", rows(5), at("08:58"))
    assert [state for state, _ in world.check(at("09:01"))] == [NORMAL] and world.notices == []


def test_first_verdicts_that_take_long_are_notified_in_between(world, monkeypatch):
    new_problems(world, "가", "나", "다", "라")
    slow(world, monkeypatch, 4)
    stopped_at(world, monkeypatch, "라.csv")
    assert [title for title, _ in world.notices] == ["문제 있음: 가", "문제 있음: 나", "문제 있음: 다"]
    monkeypatch.undo()
    assert len(world.check(at("09:14"))) == 1 and [title for title, _ in world.notices[3:]] == ["문제 있음: 라"]


def many_missing(world, count, seconds):
    """So many rules without a file, next to one whose file passed early and is empty by now. Every notification takes
    so many seconds. Returns the check to run at a time, which returns that last rule and how long it took."""
    [rule] = emptied(world, "비워짐")
    for i in range(count):
        world.rule(f"없음{i:03}_*.csv", name=f"없음{i:03}")

    def check(when):
        def notify(title, text):
            world.notices.append((title, text))
            world.sleep(seconds)
        started = world.time = at(when)
        engine.run_check(world.store, world, notify)
        return rule, (world.time - started).total_seconds()
    return check


def one_takes(world, monkeypatch, seconds):
    """The first look at the first of them takes so long."""
    judge, left = engine.evaluate, [seconds]

    def slowly(rule, *args):
        if rule.name == "없음000" and left:
            world.sleep(left.pop())
        return judge(rule, *args)
    monkeypatch.setattr(engine, "evaluate", slowly)


def told(world):
    """How often each of the rules without a file was in a notification."""
    text = "\n".join(f"{title}\n{text}" if " 외 " not in title else text for title, text in world.notices)
    return [text.count(rule.name) for rule in world.store.rules() if rule.name != "비워짐"]


@pytest.mark.parametrize("count,seconds,notices", [(38, 8, 6), (301, 1, 32), (3, 8, 4), (12, 1, 13), (1, 60, 2), (115, 8, 6)])
@pytest.mark.parametrize("when", ["09:01", "09:04", "09:05", "09:14"])
def test_slow_notifications_leave_time_for_the_second_looks(world, count, seconds, notices, when):
    """Each first verdict has its own notification until that took half a minute. The others are told together."""
    rule, took = many_missing(world, count, seconds)(when)
    after = world.store.last_result(rule.id)
    assert after["state"] == PROBLEM and "빈 파일입니다(0바이트)" in after["reason"]
    assert told(world) == [1] * count and len(world.notices) == notices
    assert world.notices[-1][0] == "문제 있음: 비워짐" and took <= 10 + 30 + 3 * seconds
    assert world.store.get("last_check") >= at(when).isoformat()
    del world.notices[:]
    world.check(world.time + timedelta(minutes=5))
    assert world.notices == [], "each is said once"


def test_a_check_that_is_stopped_among_slow_notifications_leaves_little_unsaid(world, monkeypatch):
    check, read = many_missing(world, 20, 8), files.read_bytes

    def stop(path):
        raise Stopped
    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(files, "read_bytes", stop)
        check("09:01")
    assert told(world) == [1] * 20 and read is files.read_bytes, "all of them before the second look"
    world.check(at("09:09"))
    assert told(world) == [1] * 20 and world.notices[-1][0] == "문제 있음: 비워짐"


@pytest.mark.parametrize("taking,state", [(4.5, PROBLEM), (4.8, PROBLEM), (5.2, NORMAL)])
def test_notifications_do_not_use_up_the_five_minutes(world, monkeypatch, taking, state):
    """A rule takes so many minutes, and four notifications half a minute more: as if they had taken no time."""
    check = many_missing(world, 5, 8)
    with monkeypatch.context() as patch:
        one_takes(world, patch, taking * 60)
        rule, _ = check("09:01")
    assert world.store.last_result(rule.id)["state"] == state and told(world) == [1] * 5
    assert (world.store.second_look_at(rule.id) is None) == (state == NORMAL), "not done: it is open for the next check"
    if state == NORMAL:
        assert [found for found, _ in world.check(at("09:11"))] == [PROBLEM]


@pytest.mark.parametrize("when,done", [("09:04", False), ("09:09", False), ("09:10", True)])
def test_notifications_do_not_use_up_the_ten_minutes(world, monkeypatch, when, done):
    """After them a second look without its turn is given up only by a check that begins ten minutes after the deadline."""
    check = many_missing(world, 5, 8)
    with monkeypatch.context() as patch:
        one_takes(world, patch, 5.5 * 60)
        rule, _ = check(when)
    assert world.time > at("09:10"), "with the notifications it is past that"
    after = world.store.last_result(rule.id)
    assert ("시간이 모자랐습니다" in after["reason"]) == done and (world.store.second_look_at(rule.id) is not None) == done
    assert [state for state, _ in world.check(at("09:19"))] == ([] if done else [PROBLEM])


@pytest.mark.parametrize("when,state", [(at("09:14") + timedelta(seconds=40), PROBLEM), (at("09:15"), NORMAL)])
def test_the_fifteen_minutes_count_from_the_beginning_of_a_check(world, when, state):
    [rule] = emptied(world, "비워짐")
    for i in range(6):
        world.rule(f"없음{i}_*.csv", name=f"없음{i}")
    world.time = when
    engine.run_check(world.store, world, lambda *notice: (world.notices.append(notice), world.sleep(8)))
    assert world.store.last_result(rule.id)["state"] == state
    assert {found["state"] for found in map(world.last, world.store.rules()[1:])} == {PROBLEM if state == PROBLEM else "확인 불가"}


def test_a_check_that_is_stopped_while_it_notifies_says_nothing_twice(world):
    emptied(world, "가")
    new_problems(world, "나")
    said, world.time = [], at("09:01")

    def notify(title, _):
        said.append(title)
        raise Stopped
    with pytest.raises(Stopped):
        engine.run_check(world.store, world, notify)
    assert said == ["문제 있음: 나"]
    assert len(world.check(at("09:06"))) == 1 and [title for title, _ in world.notices] == ["문제 있음: 가"]


def test_another_check_that_runs_during_a_notification(world, tmp_path):
    """It finds what is left to do; what is said already, or found by the other, is not said again."""
    emptied(world, "가", "나")
    new_problems(world, "다")
    other, said, world.time = Store(str(tmp_path / "data")), [], at("09:01")

    def notify(title, _):
        said.append(title)
        if len(said) == 1:
            engine.run_check(other, world, notify)
    first = engine.run_check(world.store, world, notify)
    other.close()
    assert said == ["문제 있음: 다", "문제 있음: 가 외 1건"] and [state for _, state, _ in first] == [PROBLEM]


@pytest.mark.parametrize("change,then", [
    (None, []), ({"name": "새 이름", "min_rows": 1}, [NORMAL]), ({"min_rows": 5}, [PROBLEM])])
def test_a_rule_changed_during_a_notification_in_between(world, monkeypatch, tmp_path, change, then):
    """It is not judged by what it was when the check began."""
    new_problems(world, "가")
    rule = world.rule("나.csv", name="나", min_rows=1 if change == {"min_rows": 5} else 3)
    world.write("나.csv", rows(1), at("08:58"))
    slow(world, monkeypatch, 6, "가.csv")
    other, said, world.time = Store(str(tmp_path / "data")), [], at("09:01")

    def notify(title, _):
        said.append(title)
        if change:
            engine.save_rule(other, replace(rule, **change), world.time)
        else:
            other.delete_rule(rule.id, world.time)
    assert len(engine.run_check(world.store, world, notify)) == 1 and said == ["문제 있음: 가"]
    assert world.store.last_result(rule.id) is None
    assert [state for state, _ in world.check(at("09:09"))] == then
    other.close()


def test_a_rule_edited_during_a_notification_is_left_to_the_next_check(world):
    [rule] = emptied(world, "가")
    new_problems(world, "나")
    said, world.time = [], at("09:01")

    def notify(title, _):
        said.append(title)
        edited(world, rule, "09:01", check_nonempty=False)
    engine.run_check(world.store, world, notify)
    assert said == ["문제 있음: 나"] and world.store.second_look_at(rule.id) is None


# --- a check every five minutes, but not while another one runs ------------------------------------

def every_five_minutes(world, first, notice=0, until="09:30"):
    """What Task Scheduler does: a check that would begin while another runs is left out, and after 15 minutes, just when
    the next one would begin, a check is stopped. Every notification takes so many seconds. Returns when they began, and how long they took."""
    slot, runs, sleep, end = at(first), [], world.sleep, None

    def sleeping(seconds):
        if world.time + timedelta(seconds=seconds) > end:
            world.time = end
            raise Stopped
        sleep(seconds)

    def notify(title, text):
        world.notices.append((title, text))
        world.sleep(notice)
    world.sleep = sleeping
    while slot < at(until):
        if world.time < slot:
            world.time, end = slot, slot + timedelta(minutes=15)
            try:
                engine.run_check(world.store, world, notify)
            except Stopped:
                pass
            runs.append((f"{slot:%H:%M}", (world.time - slot).total_seconds()))
        slot += timedelta(minutes=5)
    world.sleep = sleep
    return runs


def each_takes(world, monkeypatch, seconds):
    """The first look at every rule without a file takes so long."""
    judge = engine.evaluate

    def slowly(rule, start, *args):
        if rule.name.startswith("없음") and start < DEADLINE:
            world.sleep(seconds)
        return judge(rule, start, *args)
    monkeypatch.setattr(engine, "evaluate", slowly)


def busy_until(world, monkeypatch, when, *paths):
    read, shared = files.read_bytes, files.open_shared

    def check(path):
        if str(path) in map(str, paths) and world.time < when:
            raise files.Busy("다른 프로그램에서 사용 중인 파일입니다.")
    monkeypatch.setattr(files, "read_bytes", lambda path: (check(path), read(path))[1])
    monkeypatch.setattr(files, "open_shared", lambda path: (check(path), shared(path))[1])


@pytest.mark.parametrize("notice", [1, 8])
def test_a_second_look_left_open_has_another_chance_after_a_check_that_was_left_out(world, monkeypatch, notice):
    """The file is replaced between the two looks of the first check. Without the notifications that one would end in time
    for the check of 09:10, where 0.1.1 found it."""
    many_missing(world, 35, notice)
    each_takes(world, monkeypatch, 270 / 35)
    world.write("비워짐.csv", rows(5), at("08:40"))
    world.during_wait = lambda: world.write("비워짐.csv", b"", at("08:58"))
    runs = every_five_minutes(world, "09:05", notice)
    assert [when for when, _ in runs[:2]] == ["09:05", "09:15"] and runs[0][1] > 300
    after = world.store.last_result(1)
    assert after["state"] == PROBLEM and "빈 파일입니다(0바이트)" in after["reason"]
    assert world.notices[-1][0] == "문제 있음: 비워짐" and told(world) == [1] * 35


@pytest.mark.parametrize("why", ["busy", "no time"])
def test_the_other_chance_is_the_last(world, monkeypatch, why):
    """What cannot be looked at then does not go on to look like a result that was confirmed."""
    [rule] = emptied(world, "가")
    if why == "busy":
        busy_until(world, monkeypatch, at("10:00"), world.folder / "가.csv")
    else:
        monkeypatch.setattr(engine, "SECOND_LOOKS_FOR", -1)
    assert world.check(at("09:06")) == [] and world.store.second_look_at(rule.id) is None
    assert world.check(at("09:16")) == []
    noted = world.store.last_result(rule.id)
    assert noted["state"] == NORMAL and "마감 때 다시 점검하지 못했습니다." in noted["reason"]
    assert world.store.second_look_at(rule.id) is not None
    monkeypatch.undo()
    assert world.check(at("09:21")) == [] and world.store.last_result(rule.id)["reason"] == noted["reason"]


def test_what_was_left_open_is_looked_at_however_late_the_next_check_is(world, monkeypatch):
    [rule] = emptied(world, "가")
    busy_until(world, monkeypatch, at("09:08"), world.folder / "가.csv")
    assert world.check(at("09:06")) == []
    assert [state for state, _ in world.check(at("14:00"))] == [PROBLEM]


def test_a_check_that_comes_too_late_leaves_nothing_open_for_the_next(world):
    [rule] = emptied(world, "가")
    before = world.store.last_result(rule.id)
    for when in ("09:16", "09:21", "14:00"):
        assert world.check(at(when)) == [] and world.store.last_result(rule.id) == before


@pytest.mark.parametrize("again,state", [("09:16", PROBLEM), ("09:35", PROBLEM), ("14:00", UNKNOWN)])
def test_a_first_verdict_left_open_has_another_chance_too(world, monkeypatch, again, state):
    rule = world.rule("가.csv", name="가")
    path = world.write("가.csv", b"", at("08:50"))
    busy_until(world, monkeypatch, at("09:12"), path)
    assert world.check(at("09:06")) == [] and world.store.last_result(rule.id) is None
    [(found, reason)] = world.check(at(again))
    assert found == state and ("빈 파일입니다" in reason) == (state == PROBLEM)


def test_a_long_check_says_what_it_found_before_it_is_stopped(world, monkeypatch):
    """35 rules at 24.6 seconds each: 0.1.1 got through in 885 seconds. The notifications of single verdicts take longer."""
    many_missing(world, 35, 8)
    each_takes(world, monkeypatch, 24.6)
    runs = every_five_minutes(world, "09:01", 8)
    assert runs[0][1] < 900 and runs[1][0] == "09:16", "it left the last ones to the next check"
    assert told(world) == [1] * 35 and {world.last(rule)["state"] for rule in world.store.rules()[1:]} == {PROBLEM}
    assert world.last(world.store.rules()[0])["reason"] != "08:40 수정, 5행: 비워짐.csv", "found, or noted that it was not looked at"


def test_what_cannot_wait_for_the_next_check_is_not_left_to_it(world, monkeypatch):
    """What the check of 09:14 leaves is too old for another one after that of 09:19, however long that takes."""
    many_missing(world, 40, 8)
    each_takes(world, monkeypatch, 10)
    monkeypatch.setattr(engine, "FIRST_LOOKS_FOR", 60)
    first, second = every_five_minutes(world, "09:14", 8, until="09:20")
    assert first[1] < 100 and second[1] > 350
    assert told(world) == [1] * 40 and {world.last(rule)["state"] for rule in world.store.rules()[1:]} == {PROBLEM}


@pytest.mark.parametrize("notice", [0, 8])
def test_a_long_check_without_new_problems_gets_to_every_rule(world, monkeypatch, notice):
    """Only notifications make it longer than it was in 0.1.1. Without them nothing is left out, check after check."""
    looked = []
    judge = engine.evaluate

    def slowly(rule, *args):
        looked.append(rule.name)
        world.sleep(200)
        return judge(rule, *args)
    for name in "가나다라":
        world.rule(f"{name}_*.csv", name=name, time="10:00")
    monkeypatch.setattr(engine, "evaluate", slowly)
    every_five_minutes(world, "09:01", notice, until="09:02")
    assert looked == ["가", "나", "다", "라"]


def test_a_file_that_takes_minutes_does_not_take_the_others_along(world, monkeypatch):
    """The check is stopped while it looks at that file. What it found is said by then, and what it did not reach, a
    deadline of 09:05 included, is judged as in time by the next check, which begins after 09:20."""
    many_missing(world, 20, 8)
    for name, time in (("오래", "09:00"), ("뒤", "09:00"), ("다음", "09:05")):
        world.rule(f"{name}_*.csv", name=name, at=at("08:46"), time=time)
    judge = engine.evaluate

    def slowly(rule, start, *args):
        if start < DEADLINE:
            world.sleep({"오래": 400}.get(rule.name, 25 if rule.name.startswith("없음") else 0))
        return judge(rule, start, *args)
    monkeypatch.setattr(engine, "evaluate", slowly)
    runs = every_five_minutes(world, "09:01", 8)
    assert runs[0] == ("09:01", 900) and runs[1][0] == "09:21"
    assert told(world) == [1] * 23 and {world.last(rule)["state"] for rule in world.store.rules()[1:]} == {PROBLEM}
    assert NOT_SEEN in world.last(world.store.rules()[0])["reason"], "that file took the time of the second look again"
