"""Notifications that stay in the notification center, and the Start menu shortcut Windows wants for them.

Windows takes the sender's name and icon from a shortcut that carries an application ID. It keeps a notification
that nobody clicked only if the shortcut also names an activator, which need not exist. Everything goes through COM
by hand: no package, no other program.
"""

import ctypes
import os
import re
import sys
import time
import uuid
from ctypes import POINTER, byref, wintypes
from dataclasses import dataclass
from html import escape
from pathlib import Path

NAME = "결과 확인 도구"
APP_ID = "ResultChecker"
ACTIVATOR = "722fb16f-46b7-4d93-9db2-78de7835574d"  # made for this program; nothing is registered under it
TITLE_MAX, TEXT_MAX = 120, 400  # Windows shows less and refuses more than 5 KB
ACCEPT_SECONDS = 4
_NOT_FOUND = -2147023728  # 0x80070490


@dataclass(frozen=True)
class Shortcut:
    """Where the shortcut belongs and what it stands for."""
    folder: str
    app_id: str = APP_ID
    name: str = NAME

    @property
    def path(self):
        return os.path.join(self.folder, self.name + ".lnk")


def shortcut_for(folder, usual):
    """The shortcut of this run, or None. Only the built program with its usual data and task has one in the real
    Start menu; folder is for tests, under an application ID that Windows does not know."""
    if folder:
        return Shortcut(folder, APP_ID + ".Test")
    return Shortcut(_start_menu()) if usual and getattr(sys, "frozen", False) else None


# --- COM by hand ---------------------------------------------------------------

class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text=""):
        super().__init__()
        if text:
            self.data[:] = uuid.UUID(text).bytes_le


class _Key(ctypes.Structure):
    _fields_ = [("format", _Guid), ("id", wintypes.DWORD)]


class _Variant(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3), ("pointer", ctypes.c_void_p),
                ("more", ctypes.c_void_p)]


_ID_KEY = _Key(_Guid("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"), 5)
_ACTIVATOR_KEY = _Key(_ID_KEY.format, 26)
_VT_TEXT, _VT_GUID = 31, 72
_SHELL_LINK, _LINK = "00021401-0000-0000-c000-000000000046", "000214f9-0000-0000-c000-000000000046"
_FILE, _STORE = "0000010b-0000-0000-c000-000000000046", "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"
_ole = ctypes.OleDLL("ole32")


class _Com:
    """One interface of an object. call(slot, (type, value), ...) calls the function at that place of its table."""

    def __init__(self, pointer):
        self.pointer = pointer

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._table(2, ctypes.c_ulong)(self.pointer)  # Release

    def _table(self, slot, result, *types):
        table = ctypes.cast(self.pointer, POINTER(POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[slot])

    def call(self, slot, *arguments):
        self._table(slot, ctypes.HRESULT, *(t for t, _ in arguments))(self.pointer, *(v for _, v in arguments))

    def get(self, slot, *arguments):
        """Call a function whose last argument receives another object."""
        found = ctypes.c_void_p()
        self.call(slot, *arguments, (ctypes.c_void_p, ctypes.addressof(found)))
        return _Com(found)

    def ask(self, interface):
        wanted = _Guid(interface)
        return self.get(0, (ctypes.c_void_p, ctypes.addressof(wanted)))


class _Apartment:
    """COM for this thread. A thread that already has it keeps its own."""

    def __enter__(self):
        self.ours = ctypes.WinDLL("ole32").CoInitializeEx(None, 0) >= 0

    def __exit__(self, *_):
        if self.ours:
            _ole.CoUninitialize.restype = None
            _ole.CoUninitialize()


# --- the shortcut ------------------------------------------------------------------

def _start_menu():
    """The Start menu folder of this user; no administrator rights needed."""
    shell, found = ctypes.OleDLL("shell32"), ctypes.c_wchar_p()
    shell.SHGetKnownFolderPath(byref(_Guid("a77f5d77-2e2b-44c3-a6a2-aba601054a51")), 0, None, byref(found))
    folder = found.value
    _ole.CoTaskMemFree.restype, _ole.CoTaskMemFree.argtypes = None, [ctypes.c_void_p]
    _ole.CoTaskMemFree(ctypes.cast(found, ctypes.c_void_p))
    return folder


def _new_link():
    link = ctypes.c_void_p()
    _ole.CoCreateInstance(byref(_Guid(_SHELL_LINK)), None, 1, byref(_Guid(_LINK)), byref(link))
    return _Com(link)


def read(shortcut):
    """(program, application ID, activator) of the shortcut, or None if there is none."""
    if not os.path.exists(shortcut.path):
        return None
    with _Apartment(), _new_link() as link:
        with link.ask(_FILE) as file:
            file.call(5, (wintypes.LPCWSTR, shortcut.path), (wintypes.DWORD, 0))
        program = ctypes.create_unicode_buffer(1024)
        link.call(3, (wintypes.LPWSTR, program), (ctypes.c_int, 1024), (ctypes.c_void_p, None), (wintypes.DWORD, 4))
        with link.ask(_STORE) as store:
            return program.value, _value(store, _ID_KEY), _value(store, _ACTIVATOR_KEY)


def _value(store, key):
    variant = _Variant()
    store.call(5, (ctypes.c_void_p, ctypes.addressof(key)), (ctypes.c_void_p, ctypes.addressof(variant)))
    try:
        if variant.kind == _VT_TEXT:
            return ctypes.wstring_at(variant.pointer)
        if variant.kind == _VT_GUID:
            return str(uuid.UUID(bytes_le=ctypes.string_at(variant.pointer, 16)))
        return ""
    finally:
        _ole.PropVariantClear(byref(variant))


def write(shortcut, program):
    """Make or replace the shortcut. One with this name that is not ours is left alone."""
    old = read(shortcut)
    if old and old[1] != shortcut.app_id:
        raise OSError(f"같은 이름의 다른 바로 가기가 있습니다. {shortcut.path}")
    app_id, activator = ctypes.create_unicode_buffer(shortcut.app_id), _Guid(ACTIVATOR)
    with _Apartment(), _new_link() as link:
        link.call(20, (wintypes.LPCWSTR, program))
        link.call(9, (wintypes.LPCWSTR, os.path.dirname(program)))
        with link.ask(_STORE) as store:
            for key, kind, value in ((_ID_KEY, _VT_TEXT, app_id), (_ACTIVATOR_KEY, _VT_GUID, activator)):
                variant = _Variant(kind=kind, pointer=ctypes.addressof(value))
                store.call(6, (ctypes.c_void_p, ctypes.addressof(key)), (ctypes.c_void_p, ctypes.addressof(variant)))
            store.call(7)  # Commit
        with link.ask(_FILE) as file:
            file.call(6, (wintypes.LPCWSTR, shortcut.path), (wintypes.BOOL, True))


def ensure(shortcut, program, take_over):
    """Make the shortcut if it is missing or leads nowhere. take_over: also if it leads to another copy of the program.
    Returns True if it was made."""
    old = read(shortcut)
    if old and old[1:] == (shortcut.app_id, ACTIVATOR):
        if os.path.normcase(old[0]) == os.path.normcase(program) or not take_over and os.path.exists(old[0]):
            return False
    write(shortcut, program)
    return True


def remove(shortcut):
    """Delete the shortcut, if it is ours."""
    old = read(shortcut)
    if old and old[1] == shortcut.app_id:
        os.remove(shortcut.path)


# --- the notification ------------------------------------------------------------------

class SwitchedOff(OSError):
    """The user does not want notifications from this program."""


def _plain(text, size):
    """Text that XML can hold: no control characters, no halves of a character, and not too long."""
    text = re.sub("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "\ufffd", text)
    return text if len(text) <= size else text[:size - 1] + "…"


def content(title, text, opens=""):
    """The XML of a notification. opens is the program that a click starts."""
    click = f' activationType="protocol" launch="{escape(Path(opens).as_uri())}"' if opens else ""
    return (f'<toast{click}><visual><binding template="ToastGeneric"><text>{escape(_plain(title, TITLE_MAX))}</text>'
            f'<text>{escape(_plain(text, TEXT_MAX))}</text></binding></visual></toast>')


class _Text:
    """A string in the form Windows Runtime wants."""

    def __init__(self, text):
        self.handle = wintypes.HANDLE()
        size = len(text.encode("utf-16-le")) // 2
        _runtime().WindowsCreateString(wintypes.LPCWSTR(text), size, byref(self.handle))

    def __enter__(self):
        return wintypes.HANDLE, self.handle

    def __exit__(self, *_):
        _runtime().WindowsDeleteString(self.handle)


def _runtime():
    return ctypes.OleDLL("combase")


def _factory(name, interface):
    found = ctypes.c_void_p()
    with _Text(name) as (_, handle):
        _runtime().RoGetActivationFactory(handle, byref(_Guid(interface)), byref(found))
    return _Com(found)


_MANAGER = "Windows.UI.Notifications.ToastNotificationManager"


def _notification(xml):
    document = ctypes.c_void_p()
    with _Text("Windows.Data.Xml.Dom.XmlDocument") as (_, handle):
        _runtime().RoActivateInstance(handle, byref(document))
    with _Com(document) as plain, plain.ask("6cd0e74e-ee65-4489-9ebf-ca43e87ba637") as loader, _Text(xml) as text:
        loader.call(6, text)
        with plain.ask("f7f3a506-1e87-42d6-bcfb-b8c809fa5494") as parsed, _factory(
                "Windows.UI.Notifications.ToastNotification", "04124b20-82c6-4229-b109-fd9ed4662b53") as factory:
            return factory.get(6, (ctypes.c_void_p, parsed.pointer))


def is_listed(app_id):
    """True once Windows has put the shortcut on its list of programs, about three seconds after it was made."""
    found, wanted = ctypes.c_void_p(), _Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")  # IShellItem
    with _Apartment():
        try:
            ctypes.OleDLL("shell32").SHCreateItemFromParsingName(
                wintypes.LPCWSTR("shell:AppsFolder\\" + app_id), None, byref(wanted), byref(found))
        except OSError:
            return False
        with _Com(found):
            return True


def _may_notify(notifier):
    """Whether the user allows notifications from this sender. None before its very first one: Windows then has no
    setting yet and answers 0x80070490, however long the shortcut has been there."""
    setting = ctypes.c_int()
    try:
        notifier.call(8, (ctypes.c_void_p, ctypes.addressof(setting)))
    except OSError as e:
        if e.winerror == _NOT_FOUND:
            return None
        raise
    return setting.value not in (1, 2, 3, 4)  # off for this program, for the user, by policy, by the program itself


def switched_off(app_id):
    """True only if Windows says that it shows no notifications from this sender. Reads the setting, sends nothing."""
    try:
        if not is_listed(app_id):
            return False
        with _Apartment(), _factory(_MANAGER, "50ac103f-d235-4598-bbef-98fe4d1a3ad4") as manager, _Text(
                app_id) as sender, manager.get(7, sender) as notifier:
            return _may_notify(notifier) is False
    except OSError:
        return False


def send(app_id, title, text, opens=""):
    """Show a notification, or raise. Never waits for a new shortcut: the next check can use it."""
    if not is_listed(app_id):
        raise OSError("바로 가기가 아직 Windows 앱 목록에 없습니다.")
    with _Apartment(), _notification(content(title, text, opens)) as notification, _factory(
            _MANAGER, "50ac103f-d235-4598-bbef-98fe4d1a3ad4") as manager, _Text(app_id) as sender, manager.get(
            7, sender) as notifier:
        allowed = _may_notify(notifier)
        if allowed is False:
            raise SwitchedOff("Windows 설정에서 이 프로그램의 알림이 꺼져 있습니다.")
        notifier.call(6, (ctypes.c_void_p, notification.pointer))
        until = time.monotonic() + ACCEPT_SECONDS
        time.sleep(1)  # Windows takes it over from this process
        while allowed is None and _may_notify(notifier) is None:  # the first one must have made a setting
            if time.monotonic() > until:
                raise OSError("Windows가 첫 알림을 받지 않았습니다.")
            time.sleep(0.25)


def notifier_for(shortcut, program, old_way, log):
    """notify(title, text) for engine.run_check: the new way, and the old one if that fails."""
    failed = None
    if shortcut:
        try:
            ensure(shortcut, program, take_over=True)
        except Exception as e:
            failed = e

    def notify(title, text):
        nonlocal failed
        if shortcut:
            try:
                if failed:
                    raise failed
                return send(shortcut.app_id, title, text, program)
            except SwitchedOff:
                raise
            except Exception as e:
                failed = e  # the next one need not wait again
                log("이전 방식으로 알림", repr(e))
        old_way(title, text)
    return notify
