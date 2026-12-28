"""Data made by an earlier version, read by this version, and then opened by that one again. Needs the git history."""

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

import engine
import flow
from conftest import at
from store import Store
from test_engine import HEAD, rows

ROOT = Path(__file__).parent.parent
SHOW = """
import json, sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
import engine, flow
from store import Store
store, now = Store(sys.argv[2]), datetime.fromisoformat(sys.argv[3])
print(json.dumps([[str(rule), str(flow.rule_status(store, rule, now, True)), str(store.known(rule.id))] for rule in store.rules()]
                 + [[str(store.get("alive_time")), str(store.get("theme"))]]))
"""
CHECK = """
import json, sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
import engine
from store import Store
class Clock:
    now = staticmethod(lambda: datetime.fromisoformat(sys.argv[3]))
    monotonic = staticmethod(lambda: 0)
    sleep = staticmethod(lambda seconds: None)
print(json.dumps([[rule.name, state, reason] for rule, state, reason in engine.run_check(Store(sys.argv[2]), Clock)]))
"""
MAKE = """
import sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
import engine
from store import Rule, Store
store, folder = Store(sys.argv[2]), sys.argv[3]
created = datetime(2026, 1, 13, 12, 0)
store.set("alive_time", "07:30"), store.set("theme", "dark")
for name, more in (
        ("일찍", {"push": True, "banned": ["실패"]}), ("그대로", {}), ("걸림", {}), ("없음", {"days": [0, 1, 2, 3, 4]}),
        ("엑셀", {"kind": "excel", "sheet": "실적", "min_rows": 3, "columns": ["거래처"]}), ("쉼", {"check_new": False})):
    ending = "xlsx" if more.get("kind") else "csv"
    engine.save_rule(store, Rule(name, folder, f"{name}_*.{ending}", **{"kind": "csv", **more}), created)
"""


@pytest.fixture(scope="module", params=["0.1.0", "0.1.1"])
def old(request, tmp_path_factory):
    """The source of that version."""
    got = subprocess.run(["git", "archive", "v" + request.param, "src"], cwd=ROOT, capture_output=True)
    if got.returncode:
        pytest.skip(f"no tag v{request.param} here")
    place = tmp_path_factory.mktemp(request.param)
    tarfile.open(fileobj=io.BytesIO(got.stdout)).extractall(place, filter="data")
    return str(place / "src")


def python(code, *args):
    done = subprocess.run([sys.executable, "-B", "-c", code, *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout) if done.stdout.strip() else None


NEW = str(ROOT / "src")


def is_first(old):
    return Path(old).parent.name.startswith("0.1.0")


def as_shown_now(old, shown, reason):
    """What that version shows, with the one advice of 0.1.0 that is worded in another way since. Advice is not saved."""
    if not is_first(old):
        return shown
    then, now = "봇이 결과 대신 오류 문구를 저장했습니다. 봇의 실행 기록을 확인하고 다시 실행하세요.", flow._to_do(reason)
    assert str(shown).count(then) == 1
    return [[part.replace(then, now) for part in line] for line in shown]


@pytest.fixture
def data(old, world):
    """Rules, results, a mark and settings, all written by that version."""
    place = world.folder.parent / "from before"
    python(MAKE, old, place, world.folder)
    world.write("일찍_1.csv", rows(5, "early"), at("08:40"))
    world.write("그대로_1.csv", rows(5, "same"), at("08:40"))
    world.write("걸림_1.csv", HEAD + "1,PENDING_DELIVERY_NOTICE,2\n", at("08:40"))
    made = python(CHECK, old, place, at("08:45"))
    assert [name for name, *_ in made] == ["일찍", "그대로"]
    return place


def test_everything_is_read_as_it_was(old, data):
    python(CHECK, old, data, at("09:01"))
    store = Store(str(data))
    marked = next(r for r in store.rules() if r.name == "없음")
    store.toggle_false_alarm(store.last_result(marked.id)["id"], at("09:02"))
    results = [tuple(r) for r in store.db.execute("SELECT * FROM results")]
    store.close()
    shown = [python(SHOW, code, data, at("12:30")) for code in (old, NEW)]
    assert as_shown_now(old, shown[0], "AI 봇 오류 문구가 있습니다.") == shown[1]
    text = "\n".join(part for line in shown[1] for part in line)
    assert f"08:40 {'생성' if is_first(old) else '수정'}, 5행: 일찍_1.csv" in text and ("AI 봇 오류 문구 없음" in text) == is_first(old), "texts of then stay"
    assert "false_alarm=True" in text and "sheet='실적'" in text and shown[1][-1] == ["07:30", "dark"]
    store = Store(str(data))
    assert [tuple(r) for r in store.db.execute("SELECT * FROM results")] == results
    store.close()


def test_old_results_are_not_judged_again(old, data, world):
    world.write("일찍_1.csv", b"", at("08:55"))
    store = Store(str(data))
    before = [tuple(r) for r in store.db.execute("SELECT * FROM results")]
    world.time, notices = at("14:00"), []
    engine.run_check(store, world, lambda *a: notices.append(a))
    after = [tuple(r) for r in store.db.execute("SELECT * FROM results")]
    assert after[:len(before)] == before and all("일찍" not in text for notice in notices for text in notice)
    store.close()


def test_the_old_version_opens_what_this_one_wrote(old, data, world):
    world.write("일찍_1.csv", b"", at("08:55"))
    assert ["일찍", "문제 있음"] in [line[:2] for line in python(CHECK, NEW, data, at("09:01"))]
    store = Store(str(data))
    assert store.get("second_look_1") == store.get("second_look_2") == at("09:00").isoformat()
    columns = [[tuple(c)[1:3] for c in store.db.execute(f"PRAGMA table_info({table})")]
               for table in ("rules", "known", "results", "log", "settings")]
    store.close()
    shown = [python(SHOW, code, data, at("12:30")) for code in (old, NEW)]
    assert as_shown_now(old, shown[0], "AI 봇 오류 문구가 있습니다. 찾은 글자: x.") == shown[1] and "마감 전 점검에서는 정상이었습니다." in shown[0][0][1]
    world.write("일찍_2.csv", rows(6, "next"), at("08:40", 15))
    world.write("그대로_1.csv", rows(5, "same"), at("08:40", 15))
    got = {name: (state, reason) for name, state, reason in python(CHECK, old, data, at("09:01", 15))}
    assert got["일찍"] == ("정상", f"08:40 {'생성' if is_first(old) else '수정'}, 6행: 일찍_2.csv") and "이전과 같습니다" in got["그대로"][1]
    fresh = Store(str(data.with_name("fresh")))
    assert columns == [[tuple(c)[1:3] for c in fresh.db.execute(f"PRAGMA table_info({table})")]
                       for table in ("rules", "known", "results", "log", "settings")]
    fresh.close()
