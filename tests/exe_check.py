"""Runs the built exe once against temporary files with the real clock: python tests/hidden.py tests/exe_check.py <work folder> [exe]"""

import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import engine  # noqa: E402
import hidden  # noqa: E402
import toast  # noqa: E402
from conftest import exclusive_handle, state_of  # noqa: E402
from store import Rule, Store  # noqa: E402
from windows import system_program  # noqa: E402
from test_engine import HEAD, excel, rows  # noqa: E402

hidden.require()
EXE = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else ROOT / "dist-next" / "결과확인도구" / "결과확인도구.exe"
sys.stdout.reconfigure(encoding="utf-8")
work = Path(sys.argv[1]).resolve()
work.mkdir(parents=True)
now = datetime.now()
deadline = now - timedelta(minutes=2)
made, created = now - timedelta(minutes=30), now - timedelta(hours=20)
store = Store(str(work / "data"))
store.set("alive_time", "00:00")
expected, folders, releases = {}, [], []


def put(path, content, when):
    if isinstance(content, list):
        import openpyxl
        book = openpyxl.Workbook()
        for row in content:
            book.active.append(row)
        book.save(path)
    else:
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    os.utime(path, (when.timestamp(),) * 2)


def case(name, state, reason, filename, content, old=None, touch=False, at=None, lock=False, missing=False, then=None, **kw):
    folder = work / name
    folder.mkdir()
    old_time = now - timedelta(hours=26)
    if old is not None:
        put(folder / filename.replace("새", "옛"), old, old_time)
    rule = Rule(**{"name": "시험 " + name, "folder": str(folder), "pattern": "*" + Path(filename).suffix,
                   "kind": {".csv": "csv", ".xlsx": "excel"}.get(Path(filename).suffix, "file"),
                   "time": f"{deadline:%H:%M}", **kw})
    engine.save_rule(store, rule, created)
    if touch:
        os.utime(folder / filename.replace("새", "옛"), (made.timestamp(),) * 2)
    if content is not None:
        put(folder / filename, content, at or made)
    if then is not None:  # passes before the deadline, and is different at the deadline
        rule = store.rules()[-1]
        assert engine._settle(store, rule, engine._snapshot_or_empty(rule), now - timedelta(minutes=20))[0][1] == N
        put(folder / filename, then, now - timedelta(minutes=10))
    if lock:
        releases.append(exclusive_handle(folder / filename))
    if missing:
        folder.rmdir()
    else:
        folders.append(folder)
    expected["시험 " + name] = (state, reason)


P, N, U = engine.PROBLEM, engine.NORMAL, engine.UNKNOWN
source = work / "원본.xlsx"
put(source, excel(80), made)
case("1 알림 없음", P, "새 파일이 생성되지 않았습니다.", "새.txt", None, old="끝났습니다")
case("1 알림 치환", P, "AI 봇 오류 문구가 있습니다.", "새.txt", "PENDING_DELIVERY_NOTICE")
case("2 0바이트", P, "0바이트", "새.txt", b"")
case("2 공백뿐", P, "공백만", "새.txt", " \n\t")
case("2 머리글 CSV", P, "머리글만", "새.csv", HEAD)
case("2 머리글 엑셀", P, "머리글만", "새.xlsx", excel(0))
case("3 원본 80 결과 50", P, "결과가 50행으로 원본 80행보다 적습니다.", "새.csv", rows(50), source=str(source))
case("3 칸 잘림", P, "32,767자", "새.xlsx", [["메모"], ["가" * 32767]])
case("4 열 없음", P, "필수 열이 없습니다. 없는 열: 잔액.", "새.csv", rows(5), columns=["잔액"])
case("4 스키마", P, "AI 봇 오류 문구가 있습니다.", "새.json", '{"$schema": "x", "properties": {}}')
case("4 같은 내용", P, "내용이 같습니다.", "새.csv", rows(5), old=rows(5))
case("5 어제 파일", P, "새 파일이 생성되지 않았습니다.", "새.csv", None, old=rows(5))
case("5 시각만 갱신", P, "시각만 바뀌고", "새.csv", None, old=rows(5), touch=True)
case("정상 한글 CP949", N, "5행", "새 보고서.csv", rows(5).encode("cp949"), columns=["거래처"])
case("정상 UTF-8", N, "5행", "새.csv", rows(5))
case("정상 엑셀", N, "80행", "새.xlsx", excel(80), source=str(source), min_rows=80)
case("정상 마감 직전", N, "수정: 새.txt", "새.txt", "끝", at=deadline.replace(second=0, microsecond=0) - timedelta(seconds=1))
case("정상 같은 내용 허용", N, "5행", "새.csv", rows(5), old=rows(5), allow_same=True)
case("불가 폴더 없음", U, "폴더를 열 수 없습니다.", "새.csv", None, missing=True)
case("불가 깨진 엑셀", U, "엑셀 파일을 열 수 없습니다.", "새.xlsx", b"PK broken")
case("마감 전 통과 뒤 비워짐", P, "빈 파일입니다(0바이트). 마감 전 점검에서는 정상이었습니다.", "새.csv", rows(5), then=b"")
case("마감 전 통과 뒤 깨짐", P, "손상됐거나", "새.xlsx", excel(5), then=b"PK broken")
case("마감 전 통과 뒤 바뀜", N, "7행", "새.csv", rows(5), then=rows(7))
case("대기 잠긴 파일", None, "사용 중인 파일입니다.", "새.csv", rows(5), lock=True)

menu = work / "시작 메뉴"
menu.mkdir()
before = [state_of(f) for f in folders]
started = time.time()
process = subprocess.Popen([str(EXE), "--check", "--data-dir", str(work / "data"), "--shortcut-dir", str(menu)])
sockets = 0
while process.poll() is None and time.time() - started < 90:
    netstat = subprocess.run([system_program("netstat.exe"), "-ano"], capture_output=True, text=True, errors="replace").stdout
    sockets += sum(line.split()[-1:] == [str(process.pid)] for line in netstat.splitlines())
    time.sleep(1)
print("exit", process.returncode, f"{time.time() - started:.0f}s", "| sockets:", sockets)
same = [state_of(f) for f in folders] == before
for release in releases:
    release()

bad = 0
for rule in store.rules():
    state, reason = expected[rule.name]
    result = store.last_result(rule.id)
    got = (result["state"], result["reason"]) if result else (None, store.waiting(rule.id))
    ok = got[0] == state and reason in got[1]
    bad += not ok
    print("ok  " if ok else "FAIL", rule.name, "->", *got)
log = [tuple(r) for r in store.db.execute("SELECT what, detail FROM log WHERE what NOT LIKE '규칙%'")]
print("log:", log)
# One for every rule whose first verdict is a problem or "확인 불가", one for the second looks and the daily one.
# This desktop has no taskbar to show them, so Windows refuses.
notices = sum(state in (P, U) and "통과 뒤" not in name for name, (state, _) in expected.items()) + 2
tried = sum(what == "알림 실패" for what, _ in log)
print("notifications tried:", tried, "of", notices)
fell_back = sum(what == "이전 방식으로 알림" for what, _ in log)
link = toast.read(toast.Shortcut(str(menu)))
print("fell back to the old way:", fell_back, "| shortcut:", link)
bad += fell_back != notices or link != (str(EXE), "ResultChecker.Test", toast.ACTIVATOR)
print("alive notice sent:", store.get("alive_sent"), "| watched folders unchanged:", same, "| failures:", bad)
sys.exit(bool(tried != notices or bad or process.returncode or not same))
