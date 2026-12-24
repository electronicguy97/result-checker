"""Runs a test script on a Windows desktop of its own, so that nothing appears on the user's screen:
python tests/hidden.py <script> [arguments]

What the script starts opens there too. Two things do not follow: what Task Scheduler starts, and Windows'
notifications, which need the taskbar of the user's desktop.
"""

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
u.CreateDesktopW.restype = u.GetThreadDesktop.restype = wintypes.HANDLE
u.CreateDesktopW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
u.CloseDesktop.argtypes = [wintypes.HANDLE]
u.GetThreadDesktop.argtypes = [wintypes.DWORD]
u.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
PREFIX = "ResultCheckerTest"


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), *((name, wintypes.DWORD) for name in (
                    "dwX", "dwY", "dwXSize", "dwYSize", "dwXCountChars", "dwYCountChars", "dwFillAttribute", "dwFlags")),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD)]


def desktop_name():
    name = ctypes.create_unicode_buffer(256)
    u.GetUserObjectInformationW(u.GetThreadDesktop(k.GetCurrentThreadId()), 2, name, 512, None)
    return name.value


def require():
    """A test that opens windows calls this first."""
    if not desktop_name().startswith(PREFIX):
        sys.exit("This test opens windows. Run it as: python tests/hidden.py " + " ".join(sys.argv))


def main():
    name = f"{PREFIX}{os.getpid()}"
    desktop = u.CreateDesktopW(name, None, None, 0, 0x10000000, None)  # GENERIC_ALL
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    start, process = _StartupInfo(lpDesktop="winsta0\\" + name, dwFlags=0x100), _ProcessInfo()
    start.cb = ctypes.sizeof(start)
    k.GetStdHandle.restype = wintypes.HANDLE
    for field, number in (("hStdInput", -10), ("hStdOutput", -11), ("hStdError", -12)):
        handle = k.GetStdHandle(number)
        if handle:
            k.SetHandleInformation(wintypes.HANDLE(handle), 1, 1)  # the script writes where we write
        setattr(start, field, handle)
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, *sys.argv[1:]]))
    if not k.CreateProcessW(None, line, None, None, True, 0, None, None, ctypes.byref(start), ctypes.byref(process)):
        raise ctypes.WinError(ctypes.get_last_error())
    k.WaitForSingleObject(wintypes.HANDLE(process.hProcess), 0xFFFFFFFF)
    code = wintypes.DWORD()
    k.GetExitCodeProcess(wintypes.HANDLE(process.hProcess), ctypes.byref(code))
    u.CloseDesktop(desktop)
    sys.exit(code.value)


if __name__ == "__main__":
    main()
