"""
Unified Path Resolver for Claudia (works identically from Python source and PyInstaller frozen .exe).
- RESOURCE_DIR: read-only bundled assets (ui/, icons/, uia-worker.ps1)
- USER_DATA_DIR: writable runtime directory next to the executable / project root (config.json)
"""

import os
import sys


def is_frozen():
    return bool(getattr(sys, "frozen", False))


if is_frozen():
    # PyInstaller --onedir / --onefile
    RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    USER_DATA_DIR = os.path.dirname(sys.executable)
    APP_BUNDLE_DIR = os.path.join(RESOURCE_DIR, "app") if os.path.isdir(os.path.join(RESOURCE_DIR, "app")) else RESOURCE_DIR
    ICONS_DIR = os.path.join(RESOURCE_DIR, "icons")
    UI_DIR = os.path.join(APP_BUNDLE_DIR, "ui")
    UIA_WORKER_PATH = os.path.join(APP_BUNDLE_DIR, "uia-worker.ps1")
else:
    APP_BUNDLE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = os.path.dirname(APP_BUNDLE_DIR)
    USER_DATA_DIR = RESOURCE_DIR
    ICONS_DIR = os.path.join(RESOURCE_DIR, "icons")
    UI_DIR = os.path.join(APP_BUNDLE_DIR, "ui")
    UIA_WORKER_PATH = os.path.join(APP_BUNDLE_DIR, "uia-worker.ps1")
