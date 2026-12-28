import ctypes
import hashlib
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import engine  # noqa: E402
import files  # noqa: E402
from store import Rule, Store  # noqa: E402

_guard = {"on": False}


def _no_network(event, args):
    if _guard["on"] and event.startswith("socket."):
        raise RuntimeError(f"network use: {event}")


sys.addaudithook(_no_network)

CREATED = datetime(2026, 1, 13, 12, 0)  # Tuesday noon; the first deadline is Wednesday 09:00
DEADLINE = datetime(2026, 1, 14, 9, 0)


def at(hhmm, day=14):
    h, m = map(int, hhmm.split(":")[:2])
    return datetime(2026, 1, day, h, m)


def state_of(folder):
    out = {}
    for p in sorted(Path(folder).iterdir()):
        try:
            out[p.name] = (os.stat(p).st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        except PermissionError:  # locked by the test itself
            out[p.name] = (os.stat(p).st_mtime_ns, "locked")
    return out


def exclusive_handle(path):
    handle = files._CreateFile(str(path), 0xC0000000, 0, None, 3, 0, None)
    assert handle != files._INVALID_HANDLE
    return lambda: ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))


class World:
    """A virtual folder, a virtual clock, and the engine."""

    def __init__(self, tmp):
        self.folder = tmp / "봇 결과"
        self.folder.mkdir()
        self.other = tmp / "원본"
        self.other.mkdir()
        self.store = Store(str(tmp / "data"))
        self.time = CREATED
        self.during_wait = None  # what a bot does in the 10 seconds between two looks
        self.notices = []
        self.slept = 0

    # engine clock
    def now(self):
        return self.time

    def monotonic(self):
        return (self.time - CREATED).total_seconds()

    def sleep(self, seconds):
        self.slept += seconds
        self.time += timedelta(seconds=seconds)
        if self.during_wait:
            self.during_wait()

    # virtual bot
    def write(self, name, content, when, folder=None):
        path = (folder or self.folder) / name
        if isinstance(content, list):
            book = openpyxl.Workbook()
            book.active.title = "요약"
            for row in content:
                book.active.append(row)
            book.save(path)
        else:
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        os.utime(path, (when.timestamp(), when.timestamp()))
        return path

    def rule(self, pattern="*.csv", at=CREATED, skip=None, **kw):
        kind = {".csv": "csv", "xlsx": "excel"}.get(pattern[-4:], "file")
        rule = Rule(**{"name": "시험", "folder": str(self.folder), "pattern": pattern, "kind": kind, **kw})
        self.time = at
        return self.store.rule(engine.save_rule(self.store, rule, self.time, skip))

    def check(self, when, scheduled=False):
        self.time = when
        before = None if self.during_wait or not self.folder.exists() else state_of(self.folder)
        recorded = engine.run_check(self.store, self, lambda *a: self.notices.append(a), scheduled)
        if before is not None:
            assert state_of(self.folder) == before, "the check changed a watched file"
        return [(state, reason) for _, state, reason in recorded]

    def last(self, rule=None):
        return self.store.last_result(rule.id if rule else self.store.rules()[-1].id)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    w = World(tmp_path)
    _guard["on"] = True
    yield w
    _guard["on"] = False
    w.store.close()
