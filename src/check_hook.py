"""Runs before PyInstaller's own start-up code, which would load Qt for the silent check too."""

import sys

if "--check" in sys.argv:
    sys.modules["PySide6.QtCore"] = None  # an import of it fails, and PyInstaller's code then skips Qt
