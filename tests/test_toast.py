"""The shortcut and the notifications of toast.py. Nothing is shown and the real Start menu is not touched."""

import ctypes
import os
import time
import xml.etree.ElementTree as ET

import pytest

import engine
import toast
from conftest import at
from test_engine import rows

EXE, OTHER = r"C:\Windows\System32\winver.exe", r"C:\Windows\System32\cmd.exe"


@pytest.fixture
def shortcut(tmp_path):
    folder = tmp_path / "시작 메뉴"
    folder.mkdir()
    return toast.Shortcut(str(folder), "ResultChecker.Test")


def test_shortcut_names_the_program_and_the_sender(shortcut):
    assert toast.read(shortcut) is None
    assert toast.ensure(shortcut, EXE, False)
    assert os.listdir(shortcut.folder) == ["결과 확인 도구.lnk"]
    program, app_id, activator = toast.read(shortcut)
    assert (program.lower(), app_id, activator) == (EXE.lower(), "ResultChecker.Test", toast.ACTIVATOR)
    assert not toast.ensure(shortcut, EXE, True), "nothing to do"
    toast.remove(shortcut)
    toast.remove(shortcut)
    assert os.listdir(shortcut.folder) == []


def test_shortcut_follows_a_program_that_moved(shortcut, tmp_path):
    gone = tmp_path / "옛 폴더" / "결과확인도구.exe"
    gone.parent.mkdir()
    gone.write_bytes(b"x")
    toast.ensure(shortcut, str(gone), False)
    assert not toast.ensure(shortcut, EXE, False), "another copy that still exists keeps it"
    assert toast.ensure(shortcut, EXE, True) and toast.read(shortcut)[0].lower() == EXE.lower(), "unless that one checks"
    toast.ensure(shortcut, str(gone), True)
    gone.unlink()
    assert toast.ensure(shortcut, EXE, False) and toast.read(shortcut)[0].lower() == EXE.lower()


def test_a_shortcut_of_someone_else_is_left_alone(shortcut):
    toast.write(toast.Shortcut(shortcut.folder, "Another.Program"), OTHER)
    before = open(shortcut.path, "rb").read()
    with pytest.raises(OSError, match="같은 이름의 다른 바로 가기"):
        toast.ensure(shortcut, EXE, True)
    toast.remove(shortcut)
    assert open(shortcut.path, "rb").read() == before


def test_only_the_real_program_gets_the_real_start_menu(monkeypatch):
    assert toast.shortcut_for(None, True) is None, "not when run from source"
    monkeypatch.setattr("sys.frozen", True, raising=False)
    assert toast.shortcut_for(None, False) is None, "not with test data or a test task"
    real = toast.shortcut_for(None, True)
    assert real.app_id == "ResultChecker" and real.path.endswith(r"Start Menu\Programs\결과 확인 도구.lnk")
    assert toast.shortcut_for("D:\\x", True) == toast.Shortcut("D:\\x", "ResultChecker.Test")


NASTY = ["A&B <\"보고서\"> '1팀'", "]]></text></toast><toast launch=\"x\">", "$(calc) `whoami` %PATH% & del *", "&amp; &#x41;",
         "😀 결과\n둘째 줄\t끝", "a\x00\x07\x1b\ud800b", "가" * 5000, "\"" * 5000]


def as_windows_reads(xml):
    with toast._Apartment(), toast._notification(xml) as notification, notification.get(6) as document, document.ask(
            "5cc5b382-e6dd-4991-abef-06d8d2e7bd0c") as serializer:
        buffer = ctypes.WinDLL("combase").WindowsGetStringRawBuffer
        buffer.restype, buffer.argtypes = ctypes.c_wchar_p, [ctypes.c_void_p, ctypes.c_void_p]
        return buffer(serializer.get(6).pointer, None)


@pytest.mark.parametrize("text", NASTY)
def test_any_name_is_only_text(text):
    xml = toast.content(text, text, r"C:\새 폴더 & <1>'\결과 확인.exe")
    assert len(xml.encode()) < 5000, "Windows refuses more"
    for source in (xml, as_windows_reads(xml)):
        root = ET.fromstring(source)
        assert [e.tag for e in root.iter()] == ["toast", "visual", "binding", "text", "text"]
        assert root.attrib == {"activationType": "protocol", "launch":
                               "file:///C:/%EC%83%88%20%ED%8F%B4%EB%8D%94%20%26%20%3C1%3E%27/%EA%B2%B0%EA%B3%BC%20%ED%99%95%EC%9D%B8.exe"}
        title, body = [e.text for e in root.iter("text")]
        assert title == toast._plain(text, 120) and body == toast._plain(text, 400)
    if len(text) < 100 and "\x00" not in text:
        assert title == body == text


def test_a_sender_that_windows_does_not_list_is_refused_at_once():
    started = time.monotonic()
    assert not toast.is_listed("ResultChecker.Test.Unknown")
    with pytest.raises(OSError, match="앱 목록에 없습니다"):
        toast.send("ResultChecker.Test.Unknown", "a", "b")
    assert time.monotonic() - started < 1, "a check does not wait for a new shortcut"


class Notifier:
    """Windows' side of a notification, without showing it. answers: what the setting says each time it is read."""

    def __init__(self, *answers):
        self.answers, self.shown = list(answers), 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def get(self, *_):
        return self  # the manager gives the notifier

    def call(self, slot, *arguments):
        if slot == 6:
            self.shown += 1
            return
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, OSError):
            raise answer
        ctypes.c_int.from_address(arguments[0][1]).value = answer


NEVER = OSError(22, "요소가 없습니다", None, -2147023728)  # as Windows answers before the first notification


@pytest.mark.parametrize("answers,shown,error", [
    ([0], 1, None),
    ([NEVER, 0], 1, None),  # the first one ever
    ([NEVER, NEVER, NEVER, 0], 1, None),
    ([NEVER], 1, "첫 알림을 받지 않았습니다"),
    ([1], 0, "꺼져 있습니다"),
    ([99], 1, None),  # no meaning known: not a reason to stay silent
    ([OSError(22, "x", None, -2147024891)], 0, "x"),
])
def test_the_setting_decides(monkeypatch, answers, shown, error):
    windows = Notifier(*answers)
    monkeypatch.setattr(toast, "is_listed", lambda _: True)
    monkeypatch.setattr(toast, "_factory", lambda name, _: windows if name == toast._MANAGER else pytest.fail(name))
    monkeypatch.setattr(toast, "_notification", lambda _: toast_like)
    monkeypatch.setattr(toast, "ACCEPT_SECONDS", 1.5)
    toast_like = Notifier(0)
    toast_like.pointer = None
    if error:
        with pytest.raises(OSError, match=error) as caught:
            toast.send("x", "a", "b")
        assert isinstance(caught.value, toast.SwitchedOff) == ("꺼져" in error)
    else:
        toast.send("x", "a", "b")
    assert windows.shown == shown


@pytest.mark.parametrize("answer,off", [
    (0, False), (1, True), (2, True), (3, True), (4, True), (99, False), (-1, False), (NEVER, False), (OSError(22, "x", None, -2147024891), False)])
def test_switched_off_only_when_windows_says_so(monkeypatch, answer, off):
    windows = Notifier(answer)
    monkeypatch.setattr(toast, "is_listed", lambda _: True)
    monkeypatch.setattr(toast, "_factory", lambda name, _: windows if name == toast._MANAGER else pytest.fail(name))
    assert toast.switched_off("x") is off and windows.shown == 0
    monkeypatch.setattr(toast, "is_listed", lambda _: False)
    assert toast.switched_off("x") is False


def test_a_sender_that_windows_does_not_list_is_not_called_switched_off():
    assert toast.switched_off("ResultChecker.Test.Unknown") is False


def test_a_new_shortcut_is_used_from_the_next_check_on(world, shortcut, monkeypatch):
    sent, old, listed = [], [], [False]
    real = toast.send
    monkeypatch.setattr(toast, "is_listed", lambda _: listed[0])
    monkeypatch.setattr(toast, "send", lambda *a: real(*a) if not listed[0] else sent.append(a[1]))
    for title in ("처음", "다음"):
        toast.notifier_for(shortcut, EXE, lambda *a: old.append(a[0]), lambda *_: None)(title, "b")
        listed[0] = True
    assert (old, sent) == (["처음"], ["다음"])


def notified(world, shortcut, send, monkeypatch):
    """What each way was asked to show in one scheduled check with all three kinds of notification."""
    old, log = [], []
    monkeypatch.setattr(toast, "send", send)
    world.rule("없음_*.csv", name="문제 <봇> & \"1\"")
    world.rule("깨짐.xlsx", name="깨진 봇")
    world.write("깨짐.xlsx", b"broken", at("08:40"))
    world.time = at("09:01")
    world.store.set("alive_time", "09:00")
    notify = toast.notifier_for(shortcut, EXE, lambda *a: old.append(a), lambda *a: log.append(a))
    recorded = engine.run_check(world.store, world, notify, scheduled=True)
    assert [state for _, state, _ in recorded] == ["문제 있음", "확인 불가"]
    assert len(world.store.db.execute("SELECT * FROM results").fetchall()) == 2, "results do not depend on notifications"
    return old, log


KINDS = ["문제 있음: 문제 <봇> & \"1\"", "확인 불가: 깨진 봇", "결과 확인 도구"]


def test_all_three_kinds_go_the_new_way(world, shortcut, monkeypatch):
    new = []
    old, log = notified(world, shortcut, lambda *a: new.append(a), monkeypatch)
    assert [title for _, title, *_ in new] == KINDS and old == log == []
    assert {(app_id, opens) for app_id, _, _, opens in new} == {("ResultChecker.Test", EXE)}
    assert toast.read(shortcut), "the check makes a missing shortcut"


def test_the_old_way_takes_over(world, shortcut, monkeypatch):
    tried = []

    def fail(*a):
        tried.append(a)
        raise OSError("not registered")
    old, log = notified(world, shortcut, fail, monkeypatch)
    assert [title for title, _ in old] == KINDS and len(tried) == 1, "one wait is enough"
    assert [what for what, _ in log] == ["이전 방식으로 알림"] * 3 and "not registered" in log[0][1]


def test_the_old_way_without_a_shortcut(world, shortcut, monkeypatch):
    toast.write(toast.Shortcut(shortcut.folder, "Another.Program"), OTHER)
    old, log = notified(world, shortcut, lambda *a: pytest.fail("no sender"), monkeypatch)
    assert [title for title, _ in old] == KINDS and "같은 이름의 다른 바로 가기" in log[0][1]


def test_test_runs_use_the_old_way_only(world, monkeypatch):
    old, log = notified(world, None, lambda *a: pytest.fail("no sender"), monkeypatch)
    assert len(old) == 3 and log == []


def test_notifications_switched_off_by_the_user_stay_off(world, shortcut, monkeypatch):
    def off(*_):
        raise toast.SwitchedOff("off")
    old, log = notified(world, shortcut, off, monkeypatch)
    assert old == log == [], "not sent another way"
    assert [r[0] for r in world.store.db.execute("SELECT what FROM log WHERE what LIKE '알림%'")] == ["알림 실패"] * 3
