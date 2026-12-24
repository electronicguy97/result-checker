"""Which parts of a file name become "*". A wrong "*" makes a missing file look normal, so most of these are about not doing it."""

from datetime import datetime

import pytest

import names
from conftest import at
from names import NUMBER, OTHERS


def folder(*items):
    """{name: when it was made} from ("name", day of January 2026[, "HH:MM"])."""
    return {name: at(*(time or ["08:40"]), day) for name, day, *time in items}


@pytest.mark.parametrize("name,pattern", [
    ("매출_2026-01-14.csv", "매출_*.csv"),
    ("매출_20260114.csv", "매출_*.csv"),
    ("매출2026.01.14.csv", "매출*.csv"),
    ("보고서 2026년 1월 14일.xlsx", "보고서 *.xlsx"),
    ("보고서(2026년 1월).xlsx", "보고서(*).xlsx"),
    ("1월 14일 매출.xlsx", "* 매출.xlsx"),
    ("12월 매출 보고.xlsx", "* 매출 보고.xlsx"),
    ("26년 1월 3주차 회의록.docx", "* 회의록.docx"),
    ("2026년 1분기 실적.pdf", "* 실적.pdf"),
    ("월간보고_202601.pdf", "월간보고_*.pdf"),
    ("월간보고_2026-01.pdf", "월간보고_*.pdf"),
    ("매출_2026-01-14 08-30-15.csv", "매출_*.csv"),
    ("매출_20260114T0830.csv", None), ("매출_202601140830.csv", None), ("매출_20260114_083015.csv", None),
    ("녹음 2026년 1월 14일 8시 30분.m4a", "녹음 *.m4a"),
    ("매출.csv", "매출.csv"),
    ("[보고] 결과.txt", "[보고] 결과.txt"),
    ("20260114.csv", "*.csv"), ("2026-01-14 (2).csv", "*.csv"),
])
def test_dates_and_times_change(name, pattern):
    if pattern:
        assert names.suggest(name) == (pattern, "")
    else:  # digits behind a date are surely a time only if the file was made then
        assert names.suggest(name) == ("매출_*.csv", NUMBER)
        assert names.suggest(name, {name: at("08:31")}) == ("매출_*.csv", "")


@pytest.mark.parametrize("name,pattern", [
    ("매출2팀_2026-01-14.csv", "매출2팀_*.csv"),
    ("2팀 매출 20260114.xlsx", "2팀 매출 *.xlsx"),
    ("x1.csv", "x1.csv"),
    ("3호기 점검표.xlsx", "3호기 점검표.xlsx"),
    ("강남1호점_1월 14일.xlsx", "강남1호점_*.xlsx"),
    ("30일 매출.csv", "30일 매출.csv"),
    ("Q3 v1.2 보고_20260114.pdf", "Q3 v1.2 보고_*.pdf"),
    ("지점_1201.csv", "지점_1201.csv"),
    ("결과_7.csv", "결과_7.csv"),
    ("거래처 1234567890.csv", "거래처 1234567890.csv"),
    ("매출 (1).csv", "매출 (1).csv"), ("03.json", "*.json"), ("1.csv", "*.csv"),
])
def test_a_number_that_nothing_explains_stays_and_is_pointed_out(name, pattern):
    assert names.suggest(name) == (pattern, NUMBER)
    assert names.suggest(name, {name: at("08:40", 20)}) == (pattern, NUMBER)


def test_teams_are_kept_apart():
    seen = folder(("매출1팀_2026-01-13.csv", 13), ("매출2팀_2026-01-13.csv", 13), ("매출1팀_2026-01-12.csv", 12),
                  ("매출2팀_2026-01-12.csv", 12))
    assert names.suggest("매출2팀_2026-01-13.csv", seen) == ("매출2팀_*.csv", "")
    assert [names.suggest(f"x{i}.csv", folder(("x1.csv", 13), ("x2.csv", 13), ("x3.csv", 13)))[0] for i in (1, 2, 3)] == [
        "x1.csv", "x2.csv", "x3.csv"]
    # Even when the bots happen to run on different days, in order.
    assert names.suggest("x1.csv", folder(("x1.csv", 11), ("x2.csv", 12), ("x3.csv", 13))) == ("x1.csv", NUMBER)
    assert names.suggest("지점_2.csv", folder(("지점_1.csv", 12), ("지점_2.csv", 13))) == ("지점_2.csv", NUMBER)


def test_shops_with_numbers_that_look_like_dates_or_times():
    shops = folder(("지점_0113.csv", 13), ("지점_0114.csv", 13), ("지점_0115.csv", 13))
    assert names.suggest("지점_0113.csv", shops)[0] == "지점_0113.csv"
    shops = folder(("매출_20260113_0840.csv", 13), ("매출_20260113_0841.csv", 13), ("매출_20260112_0840.csv", 12))
    assert names.suggest("매출_20260113_0840.csv", shops) == ("매출_*.csv", NUMBER)
    assert names.suggest("매출_2001.csv", folder(("매출_2001.csv", 13), ("매출_2002.csv", 13)))[0] == "매출_2001.csv"


@pytest.mark.parametrize("name,pattern", [
    ("매출_0113.csv", "매출_*.csv"), ("매출_01-13.csv", "매출_*.csv"), ("매출 1.13.csv", "매출 *.csv"),
    ("매출_260113.csv", "매출_*.csv"), ("매출_26.01.13.csv", "매출_*.csv"), ("매출_13일.csv", "매출_*일.csv"),
    ("연간_2026.csv", "연간_*.csv"), ("log-1768261200.txt", "log-*.txt")])
def test_a_short_date_counts_when_the_file_was_made_then(name, pattern):
    assert names.suggest(name, {name: at("08:40", 13)}) == (pattern, "")
    assert names.suggest(name, {name: datetime(2025, 6, 1)})[1] == NUMBER


def test_a_running_number_needs_days_in_order():
    runs = folder(("결과_1.csv", 10), ("결과_2.csv", 11), ("결과_3.csv", 12), ("결과_4.csv", 13))
    assert names.suggest("결과_4.csv", runs) == ("결과_*.csv", "")
    del runs["결과_1.csv"]
    assert names.suggest("결과_4.csv", runs) == ("결과_*.csv", NUMBER), "likely, but the user should look"
    runs["결과_2.csv"] = at("08:40", 13)
    assert names.suggest("결과_4.csv", runs)[0] == "결과_4.csv"
    copies = folder(("매출 (1).csv", 10), ("매출 (2).csv", 11), ("매출 (3).csv", 12), ("매출 (4).csv", 13))
    assert names.suggest("매출 (4).csv", copies)[0] == "매출 (*).csv"


def test_a_running_number_behind_a_date():
    runs = folder(*((f"결과_202601{10 + i}_{i}.csv", 10 + i) for i in range(1, 5)))
    assert names.suggest("결과_20260114_4.csv", runs) == ("결과_*.csv", "")
    same = folder(*((f"결과_202601{10 + i}_1.csv", 10 + i) for i in range(1, 5)))
    assert names.suggest("결과_20260114_1.csv", same) == ("결과_*_1.csv", "")


def test_other_files_under_the_condition_are_pointed_out():
    seen = folder(("매출_20260113.csv", 13), ("매출_환불_20260113.csv", 13))
    assert names.suggest("매출_20260113.csv", seen) == ("매출_*.csv", OTHERS)
    assert names.suggest("매출_환불_20260113.csv", seen) == ("매출_환불_*.csv", "")
    assert names.suggest("20260113.csv", folder(("20260113.csv", 13), ("가계부.csv", 13))) == ("*.csv", OTHERS)


def test_decomposed_korean_names_are_the_same():
    import unicodedata
    name = unicodedata.normalize("NFD", "매출2팀_2026-01-14.csv")
    assert names.suggest(name)[0] == "매출2팀_*.csv"
