"""Real file names over several days: the suggested condition may be wrong only if the window asks the user to look.

Wrong is either a new file of the bot that is not recognized (a false alarm every day) or a file of another bot that is
accepted (a missing file looks normal). The tables come from the QA report. Days are in December 2026.
"""

from datetime import datetime

import pytest

import files
import names


def t(*own):
    """The names of one bot on the 20th, 21st, 22nd and 24th."""
    return dict(zip((20, 21, 22, 24), own))


# label, one bot's name on day d, the names of the other bots on day d
SAME_TIME = [
    ("팀", "매출1팀_2026-12-{d}.csv", ["매출2팀_2026-12-{d}.csv"]),
    ("지점 번호", "매출_지점01_202612{d}.csv", ["매출_지점02_202612{d}.csv"]),
    ("호점+한글 날짜", "강남1호점_12월 {d}일.csv", ["강남2호점_12월 {d}일.csv"]),
    ("버전 v2+날짜", "보고서_v2_202612{d}.csv", ["보고서_v1_202612{d}.csv"]),
    ("버전만", "요약_v2.csv", ["요약_v1.csv", "요약_v3.csv"]),
    ("연도만", "연간실적_2026.csv", ["연간실적_2025.csv"]),
    ("날짜+순번 고정", "주문_202612{d}_1.csv", ["주문_202612{d}_2.csv"]),
    ("날짜+오전/오후 시각", "백업_202612{d}_0830.csv", ["백업_202612{d}_1800.csv"]),
    ("날짜+초 단위 시각", "로그 2026-12-{d} 08-30-1{d}.csv", []),
    ("한글 날짜", "매출 2026년 12월 {d}일.csv", []),
    ("월일", "12월 {d}일 매출.csv", []),
    ("주차", "12월 {d}주차 보고.csv", []),
    ("MMDD", "매출_12{d}.csv", []),
    ("YYMMDD", "매출_2612{d}.csv", []),
    ("영문 월", "Sales_Dec{d}_2026.csv", []),
    ("일-월-연", "sales_{d}-12-2026.csv", []),
    ("요일 붙음", "매출_2026.12.{d}(수).csv", []),
    ("괄호 월.일", "매출(12.{d}).csv", []),
    ("날짜+최종", "매출_2026-12-{d}_최종.csv", ["매출_2026-12-{d}_초안.csv"]),
    ("점포 코드", "점포1001_202612{d}.csv", ["점포1002_202612{d}.csv"]),
    ("모델 번호", "model-3_202612{d}.csv", ["model-4_202612{d}.csv"]),
    ("랜덤 ID", "export_202612{d}_a{d}f9.csv", []),
    ("시각 ISO", "result-202612{d}T0830.csv", []),
    ("덮어쓰기", "재고.csv", []),
    ("2호기+날짜", "2호기 점검_2026-12-{d}.csv", ["3호기 점검_2026-12-{d}.csv"]),
]

OWN_NAMES = [
    ("분이 매일 다른 시각", t("백업_20261220_0831.csv", "백업_20261221_0844.csv", "백업_20261222_0829.csv", "백업_20261224_0852.csv"), []),
    ("초까지 다른 시각", t("로그_20261220_083112.csv", "로그_20261221_084455.csv", "로그_20261222_082907.csv", "로그_20261224_085233.csv"), []),
    ("구분자 있는 시각", t("로그 2026-12-20 08-31-12.csv", "로그 2026-12-21 08-44-55.csv", "로그 2026-12-22 08-29-07.csv", "로그 2026-12-24 08-52-33.csv"), []),
    ("시각 ISO 분 다름", t("result-20261220T0831.csv", "result-20261221T0844.csv", "result-20261222T0829.csv", "result-20261224T0852.csv"), []),
    ("한글 시각", t("보고 12월 20일 8시 31분.csv", "보고 12월 21일 8시 44분.csv", "보고 12월 22일 8시 29분.csv", "보고 12월 24일 8시 52분.csv"), []),
    ("오전 표기", t("보고_2026-12-20 오전 8.31.csv", "보고_2026-12-21 오전 8.44.csv", "보고_2026-12-22 오전 8.29.csv", "보고_2026-12-24 오전 8.52.csv"), []),
    ("날짜+누적 순번", t("주문_20261220_001.csv", "주문_20261221_002.csv", "주문_20261222_003.csv", "주문_20261224_004.csv"), []),
    ("날짜+그날 건수", t("주문_20261220_37.csv", "주문_20261221_52.csv", "주문_20261222_41.csv", "주문_20261224_48.csv"), []),
    ("누적 순번만", t("결과_11.csv", "결과_12.csv", "결과_13.csv", "결과_14.csv"), []),
    ("회차", t("정산 101회.csv", "정산 102회.csv", "정산 103회.csv", "정산 104회.csv"), []),
    ("기간 표기", t("매출_20261214-20261220.csv", "매출_20261215-20261221.csv", "매출_20261216-20261222.csv", "매출_20261218-20261224.csv"), []),
    ("버전이 매일 오름", t("제안서_v1.csv", "제안서_v2.csv", "제안서_v3.csv", "제안서_v4.csv"), []),
    ("팀+월일 4자리", t("1팀_1220.csv", "1팀_1221.csv", "1팀_1222.csv", "1팀_1224.csv"), [t("2팀_1220.csv", "2팀_1221.csv", "2팀_1222.csv", "2팀_1224.csv")]),
    ("지점 4자리 코드(날짜 모양)", t("지점_1201.csv", "지점_1201.csv", "지점_1201.csv", "지점_1201.csv"), [t(*["지점_1202.csv"] * 4)]),
    ("ISO 주", t("report-2026-W49.csv", "report-2026-W50.csv", "report-2026-W51.csv", "report-2026-W52.csv"), []),
    ("FY 분기", t("FY26Q1_실적.csv", "FY26Q2_실적.csv", "FY26Q3_실적.csv", "FY26Q4_실적.csv"), []),
    ("2026년 분기", t("2026년 1분기 실적.csv", "2026년 2분기 실적.csv", "2026년 3분기 실적.csv", "2026년 4분기 실적.csv"), []),
    ("연월", t("월간보고_202609.csv", "월간보고_202610.csv", "월간보고_202611.csv", "월간보고_202612.csv"), []),
    ("초 2자리", t("로그 2026-12-20 08-30-20.csv", "로그 2026-12-21 08-30-21.csv", "로그 2026-12-22 08-30-22.csv", "로그 2026-12-24 08-30-24.csv"), []),
]


def made(day, hhmm="0830"):
    return datetime(2026, 12, day, int(hhmm[:2]), int(hhmm[2:4]))


def verdict(history, chosen, own, others=()):
    """(pattern, doubt, what is wrong with it)."""
    pattern, doubt = names.suggest(chosen, history)
    fits = files.pattern_regex(pattern).fullmatch
    wrong = [] if fits(files.norm(own)) else [f"{own} is not recognized"]
    return pattern, doubt, wrong + [f"{other} is accepted" for other in others if fits(files.norm(other))]


def cases():
    for label, own, others in SAME_TIME:
        yield label, {d: own.format(d=d) for d in (20, 21, 22, 24)}, [{d: o.format(d=d) for d in (20, 21, 22, 24)} for o in others]
    yield from OWN_NAMES


@pytest.mark.parametrize("days", [(20, 21, 22), (22,)], ids=["3 days", "first file"])
@pytest.mark.parametrize("label,own,others", list(cases()), ids=lambda v: v if isinstance(v, str) else "")
def test_never_wrong_without_asking(label, own, others, days):
    history = {name[d]: made(d) for d in days for name in (own, *others)}
    pattern, doubt, wrong = verdict(history, own[22], own[24], [o[24] for o in others])
    assert doubt or not wrong, (pattern, wrong)


@pytest.mark.parametrize("label", [
    "영문 월", "일-월-연", "랜덤 ID", "요일 붙음", "오전 표기", "날짜+그날 건수", "회차", "버전이 매일 오름", "ISO 주", "FY 분기"])
def test_names_that_are_not_understood_are_always_pointed_out(label):
    [own] = [own for name, own, _ in cases() if name == label]
    for days in ((20, 21, 22), (21, 22), (22,)):
        assert names.suggest(own[22], {own[d]: made(d) for d in days})[1] == "number"


@pytest.mark.parametrize("name", [
    "Sales_Dec.csv", "sales-december.csv", "report_Monday.csv", "보고_월요일.csv", "매출(수).csv", "실적 상반기.xlsx", "정산_하순.csv",
    "보고 제12호.pdf", "회의록 3차.docx", "app-1.4.2.log", "2026-W51.csv", "sales_22DEC26.csv", "Q3 실적.xlsx"])
def test_words_and_numbers_without_a_pattern_are_pointed_out(name):
    assert names.suggest(name)[1] == names.suggest(name, {name: made(22)})[1] == "number"


# --- a bot that ran twice --------------------------------------------------------------

SHAPES = ["백업_202612{d}_{t}.csv", "백업_2026-12-{d}_{t}.csv", "백업 2026년 12월 {d}일 {t}.csv", "result-202612{d}T{t}.json",
          "log202612{d}{t}.txt", "202612{d}_{t}_백업.csv", "매출2팀_202612{d}-{t}_최종.xlsx"]
RUNS = [  # (day, time) of each file; the 0829 file of the 22nd is chosen and the bot runs again on the 24th at 0834
    [(20, "0831"), (21, "0844"), (21, "0915"), (22, "0829")],
    [(21, "0844"), (22, "0915"), (22, "0829")],
    [(22, "0811"), (22, "0829")],
    [(20, "0829"), (21, "0829"), (22, "0829"), (22, "1410")],
    [(20, "0829"), (21, "0829"), (21, "0830"), (22, "0829"), (22, "0831")],
    [(d, h) for d in (20, 21, 22) for h in ("0829", f"14{d}")]]


@pytest.mark.parametrize("seconds", ["", "07"], ids=["minutes", "seconds"])
@pytest.mark.parametrize("copied", [False, True], ids=["", "copied"])
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("runs", RUNS, ids=range(len(RUNS)))
def test_a_time_behind_the_date_changes_although_the_bot_ran_twice(runs, shape, copied, seconds):
    history = {shape.format(d=d, t=hm + seconds): made(22, "1700") if copied else made(d, hm) for d, hm in runs}
    pattern, doubt, wrong = verdict(history, shape.format(d=22, t="0829" + seconds), shape.format(d=24, t="0834" + seconds))
    assert not wrong, pattern
    assert doubt == "number", "it could be the number of a shop"


@pytest.mark.parametrize("shape", SHAPES)
def test_one_run_a_day_needs_no_question(shape):
    if "2팀" in shape:
        return  # the number of the team is seen only once a day
    for runs in ([(20, "0831"), (21, "0844"), (22, "0829")], [(20, "0829"), (21, "0829"), (22, "0829")], [(22, "0829")]):
        history = {shape.format(d=d, t=hm): made(d, hm) for d, hm in runs}
        assert verdict(history, shape.format(d=22, t="0829"), shape.format(d=24, t="0834"))[1:] == ("", [])


@pytest.mark.parametrize("one,two", [("1001", "1002"), ("0830", "1800"), ("100203", "100204")])
def test_shops_and_fixed_times_behind_the_date(one, two):
    """Numbers that all come back every day are kept apart, and the user is asked."""
    history = {f"매출_202612{d}_{n}.csv": made(d) for d in (20, 21, 22) for n in (one, two)}
    pattern, doubt, wrong = verdict(history, f"매출_20261222_{one}.csv", f"매출_20261224_{one}.csv", [f"매출_20261224_{two}.csv"])
    assert (pattern, doubt, wrong) == (f"매출_*_{one}.csv", "number", [])
    first = {f"매출_20261222_{n}.csv": made(22) for n in (one, two)}
    assert names.suggest(f"매출_20261222_{one}.csv", first) == ("매출_*.csv", "number"), "one day says nothing"
    alone = f"매출_20261222_{one}.csv"
    assert names.suggest(alone, {alone: made(22, "1700")}) == ("매출_*.csv", "number"), "not the time it was made"


def test_a_counter_of_the_runs_of_one_day():
    history = {f"결과_202612{d}_{n}.csv": made(d) for d, n in ((20, 1), (21, 1), (22, 1), (22, 2))}
    for n in (1, 2):
        assert names.suggest(f"결과_20261222_{n}.csv", history) == (f"결과_*_{n}.csv", "number")


def test_names_of_numbers_only():
    assert names.suggest("01.csv", {f"0{i}.csv": made(22) for i in (1, 2, 3)}) == ("*.csv", "number"), "three bots?"
    assert names.suggest("22.csv", {f"{d}.csv": made(d) for d in (20, 21, 22)}) == ("*.csv", "")
    assert names.suggest("20261222.csv", {f"202612{d}.csv": made(d) for d in (21, 22)}) == ("*.csv", "")


@pytest.mark.parametrize("example,pattern,file,odd", [
    ("매출_20261222.csv", "매출_*.csv", "매출_환불_20261224.csv", True),
    ("매출_20261222.csv", "매출_*.csv", "매출_20261222 - 복사본.csv", True),
    ("12월 22일 매출.csv", "* 매출.csv", "강남 매출.csv", True),
    ("20261222.csv", "*.csv", "가계부.csv", True),
    ("매출_20261222.csv", "매출_*.csv", "매출_20270101.csv", False),
    ("12월 22일 매출.csv", "* 매출.csv", "1월 3일 매출.csv", False),
    ("20261222.csv", "*.csv", "20261224.csv", False),
    ("재고.csv", "재고.csv", "재고.CSV", False),
    ("다른 이름.csv", "매출_*.csv", "매출_환불_20261224.csv", False),  # the user wrote a condition of their own
])
def test_an_accepted_file_of_another_kind(example, pattern, file, odd):
    from store import Rule
    assert names.is_another_kind(Rule("a", "C:\\봇", pattern, "C:\\봇\\" + example), file) == odd


# --- numbers that may name a period or a bot -------------------------------------------------

@pytest.mark.parametrize("name,other", [
    ("3분기_매출_20261222.csv", "4분기_매출_20261222.csv"), ("1주차 과제_20261222.csv", "2주차 과제_20261222.csv"),
    ("3분기.xlsx", "4분기.xlsx"), ("매출 3 분기.csv", "매출 4 분기.csv"), ("정산 3회차_20261222.csv", "정산 4회차_20261222.csv")])
def test_a_bare_period_is_always_asked_about(name, other):
    for history in ({}, {name: made(22)}, {name: made(22), other: made(22)}, {name: made(22), other: made(21)}):
        assert names.suggest(name, history)[1] == "number"


@pytest.mark.parametrize("name,other", [
    ("2026년 3분기 실적.csv", "2026년 4분기 실적.csv"), ("11월 매출.csv", "12월 매출.csv"), ("월간_202611.csv", "월간_202612.csv"),
    ("월간_2026-11.csv", "월간_2026-12.csv"), ("12월 2주차 보고.csv", "12월 3주차 보고.csv"), ("11월_매출_20261222.csv", "12월_매출_20261222.csv")])
def test_a_period_is_asked_about_if_files_of_one_day_differ_in_it(name, other):
    assert names.suggest(name, {name: made(22), other: made(22)})[1] == "number"
    if "20261222" not in name:
        assert names.suggest(name, {name: made(22), other: made(15)})[1] == ""


def test_days_are_not_asked_about_although_the_files_were_copied():
    for form in ("매출_202612{}.csv", "매출 12월 {}일.csv", "매출_2026-12-{}.csv"):
        assert names.suggest(form.format(22), {form.format(d): made(22) for d in (20, 21, 22)})[1] == ""
