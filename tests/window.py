"""Finds and presses what is in another program's window: names come from Windows' accessibility interface (what a
screen reader hears), presses are mouse messages to that window. The user's pointer is left alone."""

import ctypes
import json
import subprocess
import time
from ctypes import wintypes

from windows import system_program

u = ctypes.WinDLL("user32")
ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
u.GetDlgItem.restype = wintypes.HWND
PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_READER = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type 'using System.Runtime.InteropServices; public class D { [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(System.IntPtr c); }'
[void][D]::SetProcessDpiAwarenessContext([IntPtr](-4))
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [Windows.Automation.AutomationElement]
$cache = New-Object Windows.Automation.CacheRequest
foreach ($p in $A::NameProperty, $A::ControlTypeProperty, $A::BoundingRectangleProperty, $A::IsOffscreenProperty, $A::IsEnabledProperty) { $cache.Add($p) }
while ($line = [Console]::In.ReadLine()) {
  $out = @()
  try {
    $root = $A::FromHandle([IntPtr][long]$line)
    $use = $cache.Activate()
    $all = $root.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
    $use.Dispose()
    foreach ($e in $all) { $c = $e.Cached; $r = $c.BoundingRectangle
      if (-not $r.IsEmpty) { $out += ,@($c.Name, $c.ControlType.ProgrammaticName.Substring(12), $r.X, $r.Y, $r.Width, $r.Height, $c.IsOffscreen, $c.IsEnabled) } }
  } catch { }
  [Console]::WriteLine((ConvertTo-Json -Compress -InputObject $out))
}
"""


class Program:
    letters = 1  # how much larger or smaller than on this display: the bars above and below what scrolls are, too

    def __init__(self, command, **options):
        self.reader = subprocess.Popen([system_program(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-Command", _READER],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.process = subprocess.Popen(command, **options)

    def close(self):
        self.process.kill()
        self.process.wait()
        self.reader.kill()

    def windows(self):
        """[(handle, class name, title)] of the visible windows of the program, front to back."""
        found = []

        def each(hwnd, _):
            pid, name, title = wintypes.DWORD(), ctypes.create_unicode_buffer(99), ctypes.create_unicode_buffer(200)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == self.process.pid and u.IsWindowVisible(hwnd):
                u.GetClassNameW(hwnd, name, 99)
                u.GetWindowTextW(hwnd, title, 200)
                if name.value.startswith("UAC"):  # Windows adds these on a desktop of its own
                    return True
                found.append((hwnd, name.value, title.value))
            return True
        u.EnumWindows(PROC(each), 0)
        return found

    def parts(self, hwnd):
        """[(name, kind, (x, y, width, height), is_offscreen, is_enabled)]"""
        self.reader.stdin.write(f"{hwnd}\n")
        self.reader.stdin.flush()
        return [(p[0], p[1], tuple(p[2:6]), p[6], p[7]) for p in json.loads(self.reader.stdout.readline() or "[]")]

    def text(self, hwnd):
        return "\n".join(p[0] for p in self.parts(hwnd))

    def find(self, hwnd, name, seconds=15):
        """The control with this name; "..." at the end finds one that starts so."""
        end = time.monotonic() + seconds
        while True:
            parts = [p for p in self.parts(hwnd) if p[1] != "Text" and p[4]]
            for part in parts:
                if part[0] == name or name.endswith("...") and part[0].startswith(name[:-3]):
                    return part
            if time.monotonic() > end:
                raise SystemExit(f"FAIL: no control {name!r} in {[p[0] for p in parts]}")
            time.sleep(0.1)

    def press_at(self, hwnd, x, y):
        point = wintypes.POINT(int(x), int(y))
        u.ScreenToClient(hwnd, ctypes.byref(point))
        where = (point.y & 0xFFFF) << 16 | point.x & 0xFFFF
        for message, keys in ((0x200, 0), (0x201, 1), (0x202, 0)):  # move, button down, button up
            u.PostMessageW(hwnd, message, keys, where)
            time.sleep(0.05)
        time.sleep(0.3)

    def scroll(self, hwnd, notches):
        rect = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        u.PostMessageW(hwnd, 0x20A, (-120 * notches & 0xFFFF) << 16, (y & 0xFFFF) << 16 | x & 0xFFFF)
        time.sleep(0.4)

    def press(self, hwnd, name):
        """Scroll to the control if needed and click its middle."""
        rect = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        scale = u.GetDpiForWindow(hwnd) / 96 * self.letters
        was = None
        for _ in range(12):
            _, _, (x, y, w, h), _, _ = self.find(hwnd, name)
            middle, low, high = y + h / 2, rect.top + 100 * scale, rect.bottom - 76 * scale
            if low < middle < high or y == was:  # in a bar, or at the end: it does not scroll
                break
            was = y
            self.scroll(hwnd, 2 if middle > high else -2)
        self.press_at(hwnd, x + w / 2, y + h / 2)
