"""Windows notification and Task Scheduler registration."""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from datetime import datetime
from html import escape  # xml.sax.saxutils would pull in urllib.request

APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ICON = os.path.join(APP_DIR, "icon.ico")
TASK_NAME = "결과 확인 도구 자동 점검"
NOTICE_SECONDS = 8


# --- notification (Shell_NotifyIcon, shown by Windows as a toast) ------------

class _NotifyIconData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON),
    ]


def _fit(text, size):
    return text if len(text) < size else text[: size - 2] + "…"


def notify(title, text):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.LoadImageW.restype = wintypes.HICON
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIconData)]

    hwnd = user32.CreateWindowExW(0, "STATIC", "결과 확인 도구", 0, 0, 0, 0, 0, None, None, None, None)
    data = _NotifyIconData(cbSize=ctypes.sizeof(_NotifyIconData), hWnd=hwnd, uID=1)
    data.uFlags = 0x2 | 0x4 | 0x10  # icon, tip, info
    data.hIcon = user32.LoadImageW(None, ICON, 1, 0, 0, 0x10 | 0x40)  # icon file, default size
    data.szTip = "결과 확인 도구"
    data.szInfoTitle = _fit(title, 64)
    data.szInfo = _fit(text, 256)
    data.dwInfoFlags = 0x4 | 0x20  # use hBalloonIcon, large
    data.hBalloonIcon = data.hIcon
    try:
        if not shell32.Shell_NotifyIconW(0, ctypes.byref(data)):  # NIM_ADD
            raise OSError("Windows 알림을 표시하지 못했습니다.")
        message = wintypes.MSG()
        until = time.monotonic() + NOTICE_SECONDS
        while time.monotonic() < until:
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
            time.sleep(0.05)
    finally:
        shell32.Shell_NotifyIconW(2, ctypes.byref(data))  # NIM_DELETE
        user32.DestroyWindow(hwnd)


# --- graphics ----------------------------------------------------------------

def wake_graphics():
    """Load the graphics driver, as the first window will. Without it that window only comes a little later."""
    factory_id = (ctypes.c_ubyte * 16).from_buffer_copy(bytes.fromhex("78ae0a776ff2ba4da829253c83d1b387"))
    ctypes.WinDLL(system_program("dxgi.dll")).CreateDXGIFactory1(factory_id, ctypes.byref(ctypes.c_void_p()))


# --- Task Scheduler ----------------------------------------------------------

_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>봇 결과 파일을 5분마다 점검합니다. 파일은 읽기만 합니다.</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger><StartBoundary>{start}</StartBoundary><Repetition><Interval>PT5M</Interval></Repetition></TimeTrigger>
    <LogonTrigger><UserId>{user}</UserId></LogonTrigger>
  </Triggers>
  <Principals><Principal id="Author">
    <UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT15M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>{command}</Command><Arguments>{arguments}</Arguments></Exec></Actions>
</Task>"""


def system_program(name):
    """The full path of a program or library that is part of Windows."""
    folder = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    if not 0 < ctypes.WinDLL("kernel32").GetSystemDirectoryW(folder, wintypes.MAX_PATH) < wintypes.MAX_PATH:
        raise OSError("Windows의 시스템 폴더를 찾지 못했습니다.")
    return os.path.join(folder.value, name)


def _schtasks(*args):
    return subprocess.run(
        [system_program("schtasks.exe"), *args], capture_output=True, text=True, encoding="oem", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW)


def checker_command(extra_args):
    if getattr(sys, "frozen", False):
        return sys.executable, ["--check", *extra_args]
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return pythonw, [os.path.join(APP_DIR, "main.py"), "--check", *extra_args]


def enable_task(task_name, extra_args=()):
    command, arguments = checker_command(extra_args)
    xml = _TASK_XML.format(
        start=datetime.now().replace(microsecond=0).isoformat(),
        user=escape(f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"),
        command=escape(command), arguments=escape(subprocess.list2cmdline(arguments)))
    handle, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(handle, "w", encoding="utf-16") as f:
            f.write(xml)
        done = _schtasks("/create", "/tn", task_name, "/xml", path, "/f")
    finally:
        os.remove(path)
    if done.returncode:
        raise OSError((done.stderr or done.stdout).strip())
    _schtasks("/run", "/tn", task_name)  # first check now instead of in 5 minutes


def disable_task(task_name):
    done = _schtasks("/delete", "/tn", task_name, "/f")
    if done.returncode and _schtasks("/query", "/tn", task_name).returncode == 0:
        raise OSError((done.stderr or done.stdout).strip())


def task_enabled(task_name):
    """True if the task exists and nobody switched it off in Windows."""
    try:
        done = _schtasks("/query", "/tn", task_name, "/xml")
    except OSError:  # it cannot be asked
        return False
    return done.returncode == 0 and "<Enabled>false</Enabled>" not in done.stdout
