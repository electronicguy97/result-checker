"""No text may be cut off, at every display scale, in both themes and in four window sizes.

Each scale needs a process of its own, so the test starts this file: python tests/test_scales.py <percent> <new folder> [shots]
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("percent", [100, 125, 150, 175, 200])
def test_text_fits_at_each_display_scale(percent, tmp_path):
    done = subprocess.run([sys.executable, __file__, str(percent), str(tmp_path / "work"), *(
        [os.path.abspath(os.environ["SHOTS"])] if "SHOTS" in os.environ else [])], capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "QT_SCALE_FACTOR": str(percent / 100), "PYTHONIOENCODING": "utf-8"}, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def walk(driver, world, look):
    from conftest import at
    from test_engine import excel, rows
    from test_ui import CONDITIONS, NAMES, SINCE, three_states
    import toast
    path = world.write("매출 보고서_1.xlsx", excel(120), at("09:20", 13))
    world.time = at("12:00", 13)
    look("1 첫 화면")
    driver.example(path)
    look("2 마감 설정")
    for part in (CONDITIONS, SINCE):  # the names are open already: a number in them needs a look
        driver.fold(part)
    look("3 자세한 설정")
    driver.press("계속 진행")
    look("4 저장 전 확인")
    driver.press("저장만 하기")
    look("5 자동 점검 꺼짐")
    three_states(world)
    driver.tasks["시험용"] = []
    world.check(at("09:01"))
    world.time = at("09:05")
    driver.settle(0.3)
    driver.show_list()
    look("6 목록")
    driver.click_row("주문 정리 봇")
    look("7 정상인 줄을 고름")
    driver.press("설정")
    look("7 설정")
    driver.press("목록")
    world.time = at("09:25")
    driver.show_list()
    look("8 점검 중단")
    world.write("정상_2.csv", b"", at("08:30", 15))
    world.time = at("08:40", 15)
    world.check(world.time)
    driver.settle(0.3)
    driver.show_list()
    look("9 마감 전 문제")
    world.write("정상_2.csv", rows(9), at("08:45", 15))
    world.check(at("08:50", 15))
    (world.folder / "정상_2.csv").unlink()  # gone, and the other one is damaged after it had passed
    world.write("문제_2.csv", rows(9, "PENDING_DELIVERY_NOTICE"), at("08:55", 15))
    world.check(at("09:01", 15))
    setattr(toast, "switched_off", lambda _: True)
    driver.app.auto.shortcut = toast.Shortcut(str(world.other), "ResultChecker.Test")
    driver.settle(0.4)
    assert "알림이 꺼져 있습니다" in driver.all_text() and "파일이 없었습니다" in driver.all_text()
    driver.click_row("아침 매출 보고서를 만드는 이름이 아주 긴 봇입니다 정말로 아주 깁니다")
    assert "찾은 글자: PENDING_DELIVERY_NOTICE" in driver.all_text()
    look("10 마감 뒤 다시 본 결과와 꺼진 알림")
    driver.app.edit(world.rule("매출 보고서_*.xlsx", name="시트 봇", example=str(path), sheet="아주 긴 이름의 시트 2026년 지점별 야간 실적표"))
    driver.settle()
    look("11 읽어 온 목록에 없는 시트")
    driver.fold(NAMES)
    look("12 시트 고르기")
    driver.click(driver.app.next_buttons[0])
    look("13 저장 전 시트 확인")


if __name__ == "__main__":
    percent, work = int(sys.argv[1]), Path(sys.argv[2])
    shots = Path(sys.argv[3], str(percent)) if len(sys.argv) > 3 else None
    from conftest import World  # first: it makes src importable
    from PySide6.QtGui import QFontInfo
    from qt_driver import Driver

    import theme
    for name in ("light", "dark"):
        (work / name).mkdir(parents=True)
        world = World(work / name)
        world.store.set("theme", name)
        shown_by_python = sys.excepthook
        driver = Driver(world, setattr)
        sys.excepthook = shown_by_python  # a failed check must say why
        assert driver.app.devicePixelRatio() == percent / 100
        assert QFontInfo(theme.font("body")).family() == "Pretendard"
        folder = shots and shots / name
        if folder:
            folder.mkdir(parents=True, exist_ok=True)
        walk(driver, world, lambda page: driver.look(page, folder and str(folder)))
        driver.close()
    sys.stdout.flush()
    os._exit(0)
