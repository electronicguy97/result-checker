"""Measures the built exe: python tests/hidden.py tests/exe_time.py <new work folder> [exe]. Size, time to the first window, --check."""

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import hidden

hidden.require()
ROOT = Path(__file__).resolve().parent.parent
EXE = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else ROOT / "dist-next" / "결과확인도구" / "결과확인도구.exe"
work = Path(sys.argv[1]).resolve()
work.mkdir(parents=True)
sys.stdout.reconfigure(encoding="utf-8")
u, psapi, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
kernel.OpenProcess.restype = wintypes.HANDLE
psapi.EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
psapi.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
EXTRA = ["--data-dir", str(work / "data"), "--task-name", "결과확인도구-시험-시간"]


def modules(pid):
    process = kernel.OpenProcess(0x410, False, pid)
    handles, needed, name = (wintypes.HMODULE * 1024)(), wintypes.DWORD(), ctypes.create_unicode_buffer(260)
    psapi.EnumProcessModules(process, handles, ctypes.sizeof(handles), ctypes.byref(needed))
    found = set()
    for handle in handles[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
        psapi.GetModuleBaseNameW(process, handle, name, 260)
        found.add(name.value.lower())
    kernel.CloseHandle(wintypes.HANDLE(process))
    return found


def shown(pid):
    found = []

    def each(hwnd, _):
        owner = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and u.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    u.EnumWindows(PROC(each), 0)
    return bool(found)


files = [f for f in EXE.parent.rglob("*") if f.is_file()]
print(f"size {sum(f.stat().st_size for f in files) / 1e6:.1f} MB in {len(files)} files")
opened = []
for _ in range(6):
    start = time.perf_counter()
    app = subprocess.Popen([str(EXE), *EXTRA])
    while not shown(app.pid) and app.poll() is None:
        time.sleep(0.01)
    opened.append(time.perf_counter() - start)
    time.sleep(0.5)
    app.kill()
    app.wait()
print("window seconds:", " ".join(f"{t:.2f}" for t in opened))
checked, seen = [], set()
for _ in range(6):
    start = time.perf_counter()
    app = subprocess.Popen([str(EXE), "--check", *EXTRA[:2]])
    while app.poll() is None:
        seen |= modules(app.pid)
        time.sleep(0.005)
    checked.append(time.perf_counter() - start)
print("check seconds:", " ".join(f"{t:.2f}" for t in checked), "exit", app.returncode)
print("Qt files loaded by --check:", sorted(m for m in seen if "qt" in m or "pyside" in m or "shiboken" in m) or "none",
      "of", len(seen))
