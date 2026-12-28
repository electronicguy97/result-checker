"""Do notifications stay in the notification center? About a minute and a half ON THE USER'S SCREEN, so only when they agreed.

python tests/notice_on_screen.py --ready [exe]      nothing shown: can Windows take notifications from us? Under 30 seconds
python tests/notice_on_screen.py --show [exe]       the real thing; stops at once if it cannot
python tests/notice_on_screen.py --rehearse [exe]   the same steps with nothing shown and nothing in the Start menu

Makes a shortcut under a test name, waits until Windows lists it, sends the three kinds of notification, waits until they have left the screen, asks
Windows whether they are still kept, waits for a click on one of them, and removes everything again.
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
import winreg
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import engine  # noqa: E402
import toast  # noqa: E402
from store import Rule, Store  # noqa: E402
from windows import system_program  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if sys.argv[1:2] not in (["--ready"], ["--show"], ["--rehearse"]):
    sys.exit(__doc__)
REAL, ONLY_READY = sys.argv[1] != "--rehearse", sys.argv[1] == "--ready"
EXE = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else ROOT / "dist-next" / "결과확인도구" / "결과확인도구.exe"
CLICKED = r"C:\Windows\System32\winver.exe"  # a harmless program for the click to open, never the user's own data
GONE_AFTER, CLICK_WITHIN = (30, 40) if REAL else (1, 1)
SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
started = time.monotonic()


def say(text):
    print(f"[{time.monotonic() - started:3.0f}초] {text}")


def history(app_id, clear=False):
    """How many notifications Windows keeps for this sender."""
    with toast._Apartment(), toast._factory(toast._MANAGER, "7ab93c52-0e48-4750-ba9d-1a4113981847") as manager, manager.get(
            6) as kept, toast._Text(app_id) as sender:
        if clear:
            return kept.call(12, sender)
        with kept.ask("3bc3d253-2f31-4092-9129-8ad5abf067da") as newer, newer.get(7, sender) as found:
            count = wintypes.UINT()
            found.call(7, (ctypes.c_void_p, ctypes.addressof(count)))
            return count.value


def winver():
    listed = subprocess.run([system_program("tasklist.exe"), "/fi", "imagename eq winver.exe", "/fo", "csv", "/nh"], capture_output=True,
                            text=True, encoding="oem", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return {line.split('","')[1] for line in listed.splitlines() if line.lower().startswith('"winver.exe"')}


class Now:
    now = staticmethod(datetime.now)
    monotonic = staticmethod(time.monotonic)
    sleep = staticmethod(lambda _: None)


assert EXE.exists(), EXE
passed = []
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
    shortcut = toast.Shortcut(toast._start_menu() if REAL else work, "ResultChecker.ScreenTest", "결과 확인 도구 시험")
    assert not os.path.exists(shortcut.path), f"already there: {shortcut.path}"
    before, sent, tried = winver(), [], []
    store = None
    try:
        toast.write(shortcut, str(EXE))
        say(f"바로 가기를 만들었습니다: {shortcut.path}")

        until = time.monotonic() + 20
        while REAL and not toast.is_listed(shortcut.app_id):
            if time.monotonic() > until:
                say("실패: Windows 앱 목록에 올라오지 않았습니다. 알림은 보내지 않았습니다.")
                sys.exit(1)
            time.sleep(0.25)
        written = toast.read(shortcut)
        assert written == (str(EXE), shortcut.app_id, toast.ACTIVATOR), written
        say("준비됨: 바로 가기의 속성이 맞고 Windows 앱 목록에 있습니다.")
        if ONLY_READY:
            sys.exit(0)

        def notify(title, text):
            if len(sent) < len(tried):
                raise OSError("앞 알림이 실패해 보내지 않음")
            tried.append(title)
            if REAL:
                toast.send(shortcut.app_id, title, text, CLICKED)
            else:
                toast.content(title, text, CLICKED)
            sent.append(title)
            say(f"알림을 보냈습니다: {title}")
        folder, now = Path(work, "봇 결과"), datetime.now()
        folder.mkdir()
        store = Store(os.path.join(work, "data"))
        store.set("alive_time", "00:00")
        due = now - timedelta(minutes=2)
        for name, pattern in (('시험 <1팀> & "매출"', "매출_*.csv"), ("시험 재고 봇", "재고.xlsx")):
            engine.save_rule(store, Rule(name, str(folder), pattern, kind="excel" if "xlsx" in pattern else "csv",
                                         time=f"{due:%H:%M}"), now - timedelta(hours=20))
        (folder / "재고.xlsx").write_bytes(b"broken")
        made = (now - timedelta(minutes=30)).timestamp()
        os.utime(folder / "재고.xlsx", (made, made))
        engine.run_check(store, Now, notify, scheduled=True)
        failures = [tuple(r) for r in store.db.execute("SELECT detail FROM log WHERE what='알림 실패'")]
        passed.append(len(sent) == 3)
        say(f"{'통과' if passed[-1] else '실패'}: 알림 {len(sent)}건을 보냄 {failures or ''}")
        if not passed[-1]:
            sys.exit(1)
        say(f"알림이 화면에서 사라지기를 {GONE_AFTER}초 기다립니다. 알림을 누르거나 닫지 마세요.")
        time.sleep(GONE_AFTER)
        kept = history(shortcut.app_id) if REAL else len(sent)
        passed.append(kept == 3)
        say(f"{'통과' if passed[-1] else '실패'}: 알림 센터에 {kept}건이 남아 있음")
        say("Windows 키 + N을 눌러 알림 센터를 열어 보세요. \"결과 확인 도구 시험\"이라는 이름과 아이콘으로 3건이 보여야 합니다.")
        say(f"그중 하나를 누르세요. \"Windows 정보\" 창이 열리면 누르기도 됩니다. {CLICK_WITHIN}초 뒤 정리합니다.")
        until, opened = time.monotonic() + CLICK_WITHIN, set()
        while time.monotonic() < until and not opened:
            time.sleep(0.5)
            opened = winver() - before
        say("눌러서 열림: " + ("통과" if opened else "확인되지 않음"))
        if opened:
            time.sleep(3)
            for pid in opened:
                subprocess.run([system_program("taskkill.exe"), "/pid", pid], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        if store:
            store.close()
        if sent or tried and REAL:
            try:
                REAL and history(shortcut.app_id, clear=True)
            except OSError as e:
                say(f"알림 센터 비우기 실패: {e}")
        toast.remove(shortcut)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, f"{SETTINGS}\\{shortcut.app_id}")
        except FileNotFoundError:
            pass
        except OSError as e:
            say(f"알림 설정 항목이 남음: {e}")
        say("정리했습니다. 바로 가기 남음: " + ("예" if os.path.exists(shortcut.path) else "아니요"))
sys.exit(not all(passed))
