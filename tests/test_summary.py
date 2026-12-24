"""The one-line answers of summary.py, without any window."""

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
LAST = "마지막 점검 오늘 09:01"


@pytest.mark.parametrize("statuses,state,checked,title,detail", [
    ([], "on", True, "등록된 규칙 없음", "\"규칙 추가\"를 눌러 점검할 파일을 선택하세요."),
    ([NEW], "off", False, "점검 기록 없음", "자동 점검을 켜거나 \"지금 점검\"을 누르세요."),
    ([BAD, GOOD], "off", True, "이전 점검 결과", "오늘 09:01 이후 점검하지 않았습니다."),
    ([BAD, GOOD], "stalled", True, "이전 점검 결과", LAST),
    ([BAD, ODD, GOOD, GOOD], "on", True, "확인 필요 2건", "정상 2건, " + LAST),
    ([BAD, GOOD, NEW], "on", True, "확인 필요 1건", "정상 1건, 대기 중 1건, " + LAST),
    ([BAD], "on", True, "확인 필요 1건", LAST),
    ([GOOD, GOOD], "on", True, "모두 정상", "설정한 조건을 모두 충족합니다. 내용의 정확성은 판단하지 않습니다. " + LAST),
    ([NEW], "starting", False, "첫 마감 대기 중", "가장 빠른 마감은 내일 09:00입니다."),
    ([GOOD, NEW], "on", True, "확인 필요 없음", "정상 1건, 대기 중 1건, " + LAST),
    ([GOOD, EARLY, EARLY_GOOD, NEW], "on", True, "마감 전 문제 2건", "정상 1건, 대기 중 1건, " + LAST),
    ([BAD, EARLY, GOOD], "on", True, "확인 필요 1건", "마감 전 문제 1건, 정상 1건, " + LAST),
    ([GOOD, AGAIN, NEW], "on", True, "다시 점검 중 1건", "정상 1건, 대기 중 1건, " + LAST),
    ([AGAIN], "on", True, "다시 점검 중 1건", LAST),
    ([GOOD, ODD_FILE], "on", True, "파일 이름 확인 1건", "정상 1건, " + LAST),
    ([BAD, ODD_FILE], "on", True, "확인 필요 1건", "파일 이름 확인 1건, " + LAST),
    ([BAD, ODD_FILE, GOOD, NEW], "on", True, "확인 필요 1건", "파일 이름 확인 1건, 정상 1건, 대기 중 1건, " + LAST),
    ([ODD_FILE], "on", True, "파일 이름 확인 1건", LAST),
    ([GOOD, MARKED], "on", True, "확인 필요 없음", "정상 1건, 잘못된 알림 1건, " + LAST),
])
def test_headline(statuses, state, checked, title, detail):
    assert summary.headline(statuses, state, at("09:01") if checked else None, at("09:00", 15), NOW) == (title, detail)


def test_recent_times_and_the_usual_time():
    def matched(*moments):
        return {f"매출_{i}.csv": (1, int(m.timestamp() * 1e9)) for i, m in enumerate(moments)}
    rule = Rule("a", "C:\\봇", "매출_*.csv", "C:\\봇\\매출_0.csv")
    times = summary.recent_times(rule, matched(at("08:42", 13), at("08:00", 13), at("08:40", 12), at("08:41", 9),
                                               at("08:40", 8), at("08:39", 7)))
    assert times == [at("08:42", 13), at("08:40", 12), at("08:41", 9), at("08:40", 8)], "one a day, at most four"
    assert summary.usual_time(times) == "08:40" and summary.recent_title(times, False) == "최근 생성 기록"
    assert summary.usual_time([at("08:00", 12), at("09:30", 13)]) == "" and summary.usual_time(times[:1]) == ""
    assert summary.recent_title(times[:1], False) == "최근 생성 시각" and summary.recent_title(times, True) == "생성 기록"


def test_recent_times_leave_out_unrelated_files():
    stat = (1, int(at("08:00", 13).timestamp() * 1e9))
    other = (1, int(at("08:00", 12).timestamp() * 1e9))
    rule = Rule("a", "C:\\봇", "*.csv", "C:\\봇\\20260113.csv")
    assert summary.recent_times(rule, {"20260113.csv": stat, "가계부.csv": other}) == [at("08:00", 13)]
