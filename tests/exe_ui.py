"""Clicks through the built exe: python tests/hidden.py tests/exe_ui.py <new work folder> <screenshot folder> [percent] [exe]

Presses are mouse messages to the window this script opens; the user's pointer is left alone. Every page is
photographed in light and dark, at the normal and the smallest size. percent shows the window as on such a display.
Registers one Task Scheduler job under a test name, through the window's own button, and removes it again.
"""

import ctypes
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import engine  # noqa: E402
import hidden  # noqa: E402
import toast  # noqa: E402
import words  # noqa: E402
from shot import capture  # noqa: E402
from store import Rule, Store  # noqa: E402
from window import Program, u  # noqa: E402
from windows import system_program  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
hidden.require()
work, shots = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
display = ctypes.windll.user32.GetDpiForSystem() / 96
scale = int(sys.argv[3]) / 100 if len(sys.argv) > 3 else display
EXE = Path(sys.argv[4]).resolve() if len(sys.argv) > 4 else ROOT / "dist-next" / "결과확인도구" / "결과확인도구.exe"
TASK = "결과확인도구-시험-" + work.name
SCHTASKS = system_program("schtasks.exe")
DATA = str(work / "data")
bot, late = work / "봇 결과", work / "멈춘 봇"
bot.mkdir(parents=True)
late.mkdir()
menu = work / "시작 메뉴"
menu.mkdir()
shots.mkdir(parents=True, exist_ok=True)
result = bot / f"매출_{date.today():%Y%m%d}.csv"
result.write_text("날짜,거래처,매출\n1,서울상사,3\n2,부산상사,4\n", encoding="utf-8")
before = (result.read_bytes(), result.stat().st_mtime_ns)


def until(condition, what, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := condition():
            return found
        time.sleep(0.1)
    raise SystemExit(f"FAIL: {what}\n{app.text(main) if main else ''}")


def task_exists():
    return subprocess.run([SCHTASKS, "/query", "/tn", TASK], capture_output=True).returncode == 0


def rows(sql):
    store = Store(DATA)
    try:
        return [tuple(r) for r in store.db.execute(sql)]
    finally:
        store.close()


def start():
    global app, main
    app, main = Program([str(EXE), "--data-dir", DATA, "--task-name", TASK, "--shortcut-dir", str(menu)], cwd=bot,
                        env={**os.environ, "QT_SCALE_FACTOR": str(scale / display)}), None
    main = until(app.windows, "window opens")[0][0]
    time.sleep(0.6)


def says(text, seconds=20):
    until(lambda: text in app.text(main), f"the window says {text!r}", seconds)


def other(kind=""):
    return next((h for h, name, _ in app.windows() if h != main and kind in name), None)


def size(width, height):
    u.SetWindowPos(main, None, 0, 0, round(width * scale), round(height * scale), 0x16)  # no move, order, activation
    time.sleep(0.35)


def shot(name):
    """Four pictures: light and dark, normal and smallest. The page must survive all of it."""
    assert [title for h, _, title in app.windows() if h == main] == [f"결과 확인 도구 {words.VERSION}"]
    for theme, folder in (("밝게", "light"), ("어둡게", "dark")):
        app.press(main, theme)
        (shots / folder).mkdir(exist_ok=True)
        capture(main, shots / folder / f"{name}.png")
        size(720, 520)
        capture(main, shots / folder / f"{name} 좁은 창.png")
        size(960, 720)


app = main = None
assert not task_exists()
now = datetime.now()
store = Store(DATA)
store.set("alive_sent", str(date.today()))  # no daily notice from a test
store.close()
try:
    start()
    size(960, 720)
    assert not rows("SELECT * FROM settings WHERE key='theme'")
    shot("1 첫 화면")
    app.press(main, "결과 파일 선택")
    dialog = until(lambda: other("#32770"), "file dialog opens")
    time.sleep(0.7)
    u.SendMessageW(u.GetDlgItem(dialog, 1148), 0xC, 0, str(result))
    time.sleep(0.3)
    u.PostMessageW(dialog, 0x111, 1, 0)
    until(lambda: not other("#32770"), "file dialog closes")
    says("한 번만 생성된 파일로 보입니다")
    print("ok   picked a file in the Windows dialog; warned that it looks made only once")
    shot("2 마감 설정")
    x, y, w, h = next(p[2] for p in app.parts(main) if p[0] == "분" and p[1] == "ComboBox")
    app.press_at(main, x + w / 2, y + h / 2)
    popup = until(other, "the list of minutes opens")
    time.sleep(0.4)
    capture(popup, shots / "dark" / "2 선택 목록.png")
    x, y, w, h = next(p[2] for p in app.parts(popup) if p[0] == "05")
    app.press_at(popup, x + w / 2, y + h / 2)
    until(lambda: not other(), "the list closes")
    app.press(main, "문제 판정 조건...")
    says("금지 단어가 있으면 문제로 표시")
    shot("2 마감 설정 펼침")
    app.press(main, "계속 진행")
    says("저장 전 확인")
    says("통과")
    shot("3 저장 전 확인")
    assert not task_exists() and not rows("SELECT id FROM rules")

    app.press(main, "저장 후 자동 점검 켜기")
    until(lambda: rows("SELECT id FROM rules"), "rule saved")
    until(task_exists, "task registered")
    assert toast.read(toast.Shortcut(str(menu))) == (str(EXE), "ResultChecker.Test", toast.ACTIVATOR)
    says("시작 메뉴에 \"결과 확인 도구\"를 추가했습니다.")
    [rule] = Store(DATA).rules()
    assert rule.name == "매출" and rule.pattern == "매출_*.csv" and rule.skipped and rule.time == "09:05", rule
    print("ok   saved and turned on with one answer, at the picked minute; this deadline is not judged:", rule.skipped)
    until(lambda: rows("SELECT value FROM settings WHERE key='last_check'"), "Task Scheduler runs the exe", 40)
    says("마감은 판정하지 않습니다", 40)
    print("ok   Task Scheduler ran the exe")
    shot("4 목록 켜짐")
    subprocess.run([SCHTASKS, "/change", "/tn", TASK, "/disable"], capture_output=True, check=True)
    says("자동 점검을 켜야 점검이 시작됩니다.")
    subprocess.run([SCHTASKS, "/change", "/tn", TASK, "/enable"], capture_output=True, check=True)
    until(lambda: "자동 점검을 켜야" not in app.text(main), "switched on in Windows, and the open window says so")
    print("ok   the open window follows a switch made outside it")
    app.press(main, "자동 점검 켜짐")
    until(lambda: not task_exists(), "task removed")
    until(lambda: not any(menu.iterdir()), "shortcut removed")
    says("자동 점검을 켜야 점검이 시작됩니다.")

    # Two bots with a problem. Only now: Task Scheduler works on the user's desktop, where it would show a notice.
    store = Store(DATA)
    engine.save_rule(store, Rule("멈춘 봇", str(late), "보고_*.csv", kind="csv", push=True,
                                 time=f"{now - timedelta(minutes=2):%H:%M}"), now - timedelta(hours=20))
    engine.save_rule(store, Rule("빈 파일 봇", str(late), "표_*.csv", kind="csv",
                                 time=f"{now - timedelta(minutes=30):%H:%M}"), now - timedelta(minutes=20))
    store.close()
    (late / "표_1.csv").write_bytes(b"")
    app.press(main, "지금 점검")
    says("마감 전, 문제 발견", 40)
    says("새 파일이 생성되지 않았습니다")
    shot("4 목록 문제")
    app.press(main, "잘못된 알림으로 표시")
    says("잘못된 알림으로 표시됨")
    app.press(main, "표시 취소")
    until(lambda: "잘못된 알림으로 표시됨" not in app.text(main), "the mark is gone")
    assert rows("SELECT count(*) FROM log WHERE what LIKE '알림%'") == [(0,)]
    print("ok   problems shown, one of them before its deadline; false alarm marked and unmarked")
    app.press(main, "매출...")
    says("조치")
    app.press(main, "알림 설정...")
    says("방해 금지 설정")
    shot("5 목록 꺼짐")
    print("ok   automatic check turned off, task is gone; the settings open")

    app.press(main, "어둡게")
    app.close()
    start()
    size(960, 720)
    assert rows("SELECT value FROM settings WHERE key='theme'") == [("dark",)]
    capture(main, shots / "dark" / "6 다시 연 화면.png")
    print("ok   opened again in the dark theme")
    app.press(main, "매출...")
    app.press(main, "매출 수정")
    says("규칙 수정")
    shot("7 규칙 수정")
    for answer, left in (("취소", 3), ("삭제", 2)):
        app.press(main, "규칙 삭제")
        question = until(other, "delete asks first")
        time.sleep(0.4)
        capture(question, shots / "dark" / "7 삭제 확인.png")
        _, _, (x, y, w, h), _, _ = app.find(question, answer)
        app.press_at(question, x + w / 2, y + h / 2)
        until(lambda: not other(), "question closes")
        time.sleep(0.5)
        assert len(Store(DATA).rules()) == left
    says("이전 점검 결과")
    assert len(rows("SELECT id FROM rules")) == 3
    print("ok   deleted after a question; log kept:", [r[0] for r in rows("SELECT what FROM log")])
    app.press(main, "규칙 추가")
    app.press(main, "목록")
    says("이전 점검 결과")
    assert (result.read_bytes(), result.stat().st_mtime_ns) == before
    print("ok   watched file unchanged")
finally:
    app.close()
    if task_exists():
        subprocess.run([SCHTASKS, "/delete", "/tn", TASK, "/f"], capture_output=True)
        print("removed a leftover test task")
