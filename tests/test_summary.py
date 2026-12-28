"""The one-line answers of summary.py, without any window."""

import unicodedata
from types import SimpleNamespace

import pytest

import summary
from conftest import at
from store import Rule

NOW = at("09:05")


def status(state, false_alarm=False, phase="", word="", other_kind=""):
    return SimpleNamespace(state=state, false_alarm=false_alarm, phase=phase, word=word, other_kind=other_kind)


GOOD, BAD, ODD, NEW = status("정상"), status("문제 있음"), status("확인 불가"), status(None)
MARKED = status("문제 있음", True)
EARLY, EARLY_GOOD = status(None, phase="early"), status("정상", phase="early")
ODD_FILE = status("정상", other_kind="매출_환불.csv")
AGAIN = status("정상", phase="again", word="다시 점검 중")
OFF_MARKED = status("확인 불가", True)
FINE = "설정한 조건을 모두 충족합니다. 내용의 정확성은 판단하지 않습니다."


@pytest.mark.parametrize("statuses,state,checked,title,detail", [
    ([], "on", True, "등록된 규칙 없음", ""),
    ([], "off", False, "등록된 규칙 없음", ""),
    ([NEW], "off", False, "점검 기록 없음", "자동 점검을 켜거나 \"지금 점검\"을 누르세요."),
    ([BAD, GOOD], "off", True, "이전 점검 결과", "확인 필요 1건, 정상 1건. 오늘 09:01 이후 점검하지 않았습니다."),
    ([GOOD, NEW, EARLY], "off", True, "이전 점검 결과", "마감 전 문제 1건, 정상 1건, 대기 중 1건. 오늘 09:01 이후 점검하지 않았습니다."),
    ([BAD, GOOD], "stalled", True, "이전 점검 결과", "확인 필요 1건, 정상 1건"),
    ([BAD, ODD, GOOD, GOOD], "on", True, "확인 필요 2건", "정상 2건"),
    ([BAD, GOOD, NEW], "on", True, "확인 필요 1건", "정상 1건, 대기 중 1건"),
    ([BAD], "on", True, "확인 필요 1건", ""),
    ([GOOD, GOOD], "on", True, "모두 정상", FINE),
    ([NEW], "starting", False, "첫 마감 대기 중", "가장 빠른 마감은 내일 09:00입니다."),
    ([GOOD, NEW], "on", True, "확인 필요 없음", "정상 1건, 대기 중 1건"),
    ([GOOD, EARLY, EARLY_GOOD, NEW], "on", True, "마감 전 문제 2건", "정상 1건, 대기 중 1건"),
    ([BAD, EARLY, GOOD], "on", True, "확인 필요 1건", "마감 전 문제 1건, 정상 1건"),
    ([GOOD, AGAIN, NEW], "on", True, "다시 점검 중 1건", "정상 1건, 대기 중 1건"),
    ([AGAIN], "on", True, "다시 점검 중 1건", ""),
    ([GOOD, ODD_FILE], "on", True, "파일 이름 확인 1건", "정상 1건"),
    ([BAD, ODD_FILE], "on", True, "확인 필요 1건", "파일 이름 확인 1건"),
    ([BAD, ODD_FILE, GOOD, NEW], "on", True, "확인 필요 1건", "파일 이름 확인 1건, 정상 1건, 대기 중 1건"),
    ([ODD_FILE], "on", True, "파일 이름 확인 1건", ""),
    ([EARLY, ODD_FILE], "on", True, "마감 전 문제 1건", "파일 이름 확인 1건"),
    ([GOOD, MARKED, OFF_MARKED], "on", True, "확인 필요 없음", "정상 1건, 잘못된 알림 2건"),
])
def test_headline(statuses, state, checked, title, detail):
    assert summary.headline(statuses, state, at("09:01") if checked else None, at("09:00", 15), NOW) == (title, detail)


def test_the_order_of_the_list():
    made = [("정상", GOOD), ("불가", ODD), ("이름", ODD_FILE), ("문제 1", BAD), ("표시", MARKED), ("전", EARLY), ("전 정상", EARLY_GOOD),
            ("대기", NEW), ("다시", AGAIN), ("표시 불가", OFF_MARKED), ("문제 2", BAD)]
    assert [name for name, *_ in summary.in_order([(name, found, NOW) for name, found in made])] == [
        "문제 1", "문제 2", "불가", "전", "전 정상", "이름", "표시", "표시 불가", "대기", "다시", "정상"]


@pytest.mark.parametrize("pattern,reason,short", [
    ("재고_*.xlsx", "재고_1.xlsx: 필수 열이 없습니다. 없는 열: 단가", "필수 열이 없습니다. 없는 열: 단가"),
    ("재고.csv", "재고.csv: 빈 파일입니다(0바이트).", "빈 파일입니다(0바이트)."),
    ("*", "열이 없습니다. 없는 열: 단가", "열이 없습니다. 없는 열: 단가"),
    ("*", "없는 열: 단가", "없는 열: 단가"),
    ("*", "a.csv: 필수 열이 없습니다.", "필수 열이 없습니다."),
    ("재고_*.xlsx", "매출_1.xlsx: 필수 열이 없습니다.", "매출_1.xlsx: 필수 열이 없습니다."),
    ("재고_*.xlsx", "파일이 없습니다.", "파일이 없습니다."),
    ("결과[1].xlsx", "결과[1].xlsx: 필수 열이 없습니다.", "필수 열이 없습니다."),
    ("결과[1]_*.csv", "결과[1]_0114.CSV: 필수 열이 없습니다.", "필수 열이 없습니다."),
    ("결과[1].xlsx", "결과1.xlsx: 필수 열이 없습니다.", "결과1.xlsx: 필수 열이 없습니다."),
    ("결과?.csv", "결과1.csv: 필수 열이 없습니다.", "결과1.csv: 필수 열이 없습니다."),
    (" 재고.csv ", "재고.csv: 필수 열이 없습니다.", "필수 열이 없습니다."),
    ("재고.csv", unicodedata.normalize("NFD", "재고.csv") + ": 필수 열이 없습니다.", "필수 열이 없습니다."),
    ("*.csv", "09:00까지 새 파일이 생성되지 않았습니다. 가장 최근 파일: 1.csv", "09:00까지 새 파일이 생성되지 않았습니다. 가장 최근 파일: 1.csv"),
])
def test_the_row_leaves_out_only_the_name_of_the_file(pattern, reason, short):
    rule = Rule("재고", "C:\\봇", pattern)
    found = SimpleNamespace(**{**vars(BAD), "reason": reason})
    assert summary.result_texts(rule, found, NOW, NOW, True) == (short, reason), "read aloud with everything"
    found = SimpleNamespace(**{**vars(MARKED), "reason": reason})
    assert summary.result_texts(rule, found, NOW, NOW, True)[0] == "잘못된 알림으로 표시됨. " + short


def test_recent_times_and_the_usual_time():
    def matched(*moments):
        return {f"매출_{i}.csv": (1, int(m.timestamp() * 1e9)) for i, m in enumerate(moments)}
    rule = Rule("a", "C:\\봇", "매출_*.csv", "C:\\봇\\매출_0.csv")
    times = summary.recent_times(rule, matched(at("08:42", 13), at("08:00", 13), at("08:40", 12), at("08:41", 9),
                                               at("08:40", 8), at("08:39", 7)))
    assert times == [at("08:42", 13), at("08:40", 12), at("08:41", 9), at("08:40", 8)], "one a day, at most four"
    assert summary.usual_time(times) == "08:40" and summary.recent_title(times, False) == "최근 수정 기록"
    assert summary.usual_time([at("08:00", 12), at("09:30", 13)]) == "" and summary.usual_time(times[:1]) == ""
    assert summary.recent_title(times[:1], False) == "최근 수정 시각" and summary.recent_title(times, True) == "수정 기록"


def test_recent_times_leave_out_unrelated_files():
    stat = (1, int(at("08:00", 13).timestamp() * 1e9))
    other = (1, int(at("08:00", 12).timestamp() * 1e9))
    rule = Rule("a", "C:\\봇", "*.csv", "C:\\봇\\20260113.csv")
    assert summary.recent_times(rule, {"20260113.csv": stat, "가계부.csv": other}) == [at("08:00", 13)]
