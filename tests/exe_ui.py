"""Clicks through the built exe:
python tests/hidden.py tests/exe_ui.py <new work folder> <screenshot folder> [--exe E] [--percent N] [--text N] [--dark] [--task]

Presses are mouse messages to the window this script opens; the user's pointer is left alone. Every page is
photographed at the normal and the smallest size. --percent shows the window as on such a display, --text with letters
of that size. Only with --task it registers one Task Scheduler job under a test name, through the window's own button,
and removes it again.
"""

import argparse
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
parser = argparse.ArgumentParser()
parser.add_argument("work", type=Path)
parser.add_argument("shots", type=Path)
parser.add_argument("--exe", type=Path, default=ROOT / "dist-next" / "결과확인도구" / "결과확인도구.exe")
parser.add_argument("--percent", type=int)
parser.add_argument("--text", type=int, default=100)
parser.add_argument("--dark", action="store_true")
parser.add_argument("--task", action="store_true")
args = parser.parse_args()
work, shots, EXE = args.work.resolve(), args.shots.resolve(), args.exe.resolve()
display = ctypes.windll.user32.GetDpiForSystem() / 96
scale = args.percent / 100 if args.percent else display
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
    app, main = Program([str(EXE), "--data-dir", DATA, "--task-name", TASK, "--shortcut-dir", str(menu),
                         "--text-size", str(args.text)], cwd=bot,
                        env={**os.environ, "QT_SCALE_FACTOR": str(scale / display)}), None
    app.letters = scale / display * args.text / 100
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
    """At the normal and the smallest size. The page must survive that."""
    assert [title for h, _, title in app.windows() if h == main] == [f"결과 확인 도구 {words.VERSION}"]
    capture(main, shots / f"{name}.png")
    size(720, 520)
    capture(main, shots / f"{name} 좁은 창.png")
    size(960, 720)


def key(code):
    for message in (0x100, 0x101):
        u.PostMessageW(main, message, code, 0)
    time.sleep(0.3)


def file_dialog(answer=""):
    """Pick a file in the dialog of Windows, or close it."""
    dialog = until(lambda: other("#32770"), "file dialog opens")
    time.sleep(0.7)
    if answer:
        u.SendMessageW(u.GetDlgItem(dialog, 1148), 0xC, 0, answer)
        time.sleep(0.3)
    u.PostMessageW(dialog, 0x111, 1 if answer else 2, 0)
    until(lambda: not other("#32770"), "file dialog closes")


def under(name):
    until(lambda: any(p[0].startswith(name + ", ") and p[1] == "Text" for p in app.parts(main)), f"{name} is under the table")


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
    says("등록된 규칙 없음")
    shot("1 규칙 없음")
    app.press(main, "설정")
    says("방해 금지 설정")
    if args.dark:
        app.press(main, "어둡게")
    shot("2 설정")
    app.press(main, "목록")
    app.press(main, "결과 파일 선택")
    file_dialog(str(result))
    says("한 번만 생성된 파일로 보입니다")
    print("ok   picked a file in the Windows dialog; warned that it looks made only once")
    shot("3 마감 설정")
    app.press(main, "분")
    popup = until(other, "the list of minutes opens")
    time.sleep(0.4)
    capture(popup, shots / "3 선택 목록.png")
    x, y, w, h = next(p[2] for p in app.parts(popup) if p[0] == "05")
    app.press_at(popup, x + w / 2, y + h / 2)
    until(lambda: not other(), "the list closes")
    app.press(main, "문제 판정 조건...")
    says("금지 단어가 있으면 문제로 표시")
    shot("3 마감 설정 펼침")
    app.press(main, "계속 진행")
    says("저장 전 확인")
    says("통과")
    shot("4 저장 전 확인")
    assert not task_exists() and not rows("SELECT id FROM rules")

    app.press(main, "저장 후 자동 점검 켜기" if args.task else "저장만 하기")
    until(lambda: rows("SELECT id FROM rules"), "rule saved")
    [rule] = Store(DATA).rules()
    assert rule.name == "매출" and rule.pattern == "매출_*.csv" and rule.time == "09:05", rule
    first = rule.created_at.replace(hour=9, minute=5, second=0, microsecond=0)
    first += timedelta(days=first <= rule.created_at)
    # A file made up to three hours after a deadline is for that one, and then there is nothing to skip.
    out = datetime.fromtimestamp(result.stat().st_mtime) > first - timedelta(days=1) + engine.LATE_RESULT
    assert rule.skipped == (first.isoformat() if out else ""), rule
    print("ok   saved with one answer, at the picked minute; the deadline that is not judged:", rule.skipped or "none")
    if args.task:
        until(task_exists, "task registered")
        says("창을 닫아도 5분마다 점검합니다", 40)
        assert toast.read(toast.Shortcut(str(menu))) == (str(EXE), "ResultChecker.Test", toast.ACTIVATOR)
        until(lambda: rows("SELECT value FROM settings WHERE key='last_check'"), "Task Scheduler runs the exe", 40)
        says("마감은 판정하지 않습니다" if out else "첫 마감 전", 40)
        print("ok   Task Scheduler ran the exe")
        shot("5 목록 켜짐")
        subprocess.run([SCHTASKS, "/change", "/tn", TASK, "/disable"], capture_output=True, check=True)
        says("자동 점검을 켜야 점검이 시작됩니다.")
        subprocess.run([SCHTASKS, "/change", "/tn", TASK, "/enable"], capture_output=True, check=True)
        until(lambda: "자동 점검을 켜야" not in app.text(main), "switched on in Windows, and the open window says so")
        print("ok   the open window follows a switch made outside it")
        app.press(main, "자동 점검 켜짐")
        until(lambda: not task_exists(), "task removed")
    says("자동 점검을 켜야 점검이 시작됩니다.")
    assert not task_exists() and not any(menu.iterdir())
    shot("5 목록 꺼짐")

    # Two bots with a problem. Only now: Task Scheduler works on the user's desktop, where it would show a notice.
    store = Store(DATA)
    engine.save_rule(store, Rule("멈춘 봇", str(late), "보고_*.csv", kind="csv", push=True,
                                 time=f"{now - timedelta(minutes=2):%H:%M}"), now - timedelta(hours=20))
    engine.save_rule(store, Rule("다른 봇", str(late), "집계_*.csv", kind="csv",
                                 time=f"{now - timedelta(minutes=2):%H:%M}"), now - timedelta(hours=20))
    engine.save_rule(store, Rule("빈 파일 봇", str(late), "표_*.csv", kind="csv",
                                 time=f"{now - timedelta(minutes=30):%H:%M}"), now - timedelta(minutes=20))
    store.close()
    (late / "표_1.csv").write_bytes(b"")
    app.press(main, "지금 점검")
    until(lambda: all(text in app.text(main) for text in ("마감 전 문제", "새 파일이 생성되지 않았습니다", "확인 필요 2건")), "all of it is shown", 40)
    app.press(main, "다음 문제...")
    under("멈춘 봇")
    app.press(main, "멈춘 봇,...")
    shot("6 목록 문제")
    key(0x28)  # down
    under("다른 봇")
    key(0x26)  # up
    under("멈춘 봇")
    key(0x09), key(0x20)  # Tab to "다음 문제", and press it
    under("다른 봇")
    key(0x20)
    under("멈춘 봇")
    print("ok   the arrows and the Tab key choose a rule")
    app.press(main, "멈춘 봇 잘못된 알림으로 표시")
    says("잘못된 알림으로 표시됨")
    app.press(main, "멈춘 봇 표시 취소")
    until(lambda: "잘못된 알림으로 표시됨" not in app.text(main), "the mark is gone")
    assert rows("SELECT count(*) FROM log WHERE what LIKE '알림%'") == [(0,)]
    print("ok   problems shown, one of them before its deadline; false alarm marked and unmarked")

    app.close()
    start()
    size(960, 720)
    assert rows("SELECT value FROM settings WHERE key='theme'") == [("dark",)] * args.dark
    capture(main, shots / "7 다시 연 화면.png")
    print("ok   opened again with the same colors")
    app.press(main, "멈춘 봇,...")
    key(0x23)  # End
    under("매출")
    app.press(main, "매출 수정")
    says("규칙 수정")
    shot("8 규칙 수정")
    for answer, left in (("취소", 4), ("삭제", 3)):
        app.press(main, "규칙 삭제")
        question = until(other, "delete asks first")
        time.sleep(0.4)
        capture(question, shots / "8 삭제 확인.png")
        _, _, (x, y, w, h), _, _ = app.find(question, answer)
        app.press_at(question, x + w / 2, y + h / 2)
        until(lambda: not other(), "question closes")
        time.sleep(0.5)
        assert len(Store(DATA).rules()) == left
    says("이전 점검 결과")
    assert len(rows("SELECT id FROM rules")) == 4
    print("ok   deleted after a question; log kept:", [r[0] for r in rows("SELECT what FROM log")])
    app.press(main, "규칙 추가")
    file_dialog()
    says("이전 점검 결과")
    assert (result.read_bytes(), result.stat().st_mtime_ns) == before
    print("ok   the file dialog opens at once and can be left; watched file unchanged")
finally:
    if app:
        app.close()
    if task_exists():
        subprocess.run([SCHTASKS, "/delete", "/tn", TASK, "/f"], capture_output=True)
        print("removed a leftover test task")
