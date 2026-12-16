# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone Windows Claudia.exe (Apple HIG Edition)."""

import os

ROOT = os.path.abspath(SPECPATH)

datas = [
    (os.path.join(ROOT, "app", "ui"), os.path.join("app", "ui")),
    (os.path.join(ROOT, "app", "uia-worker.ps1"), "app"),
    (os.path.join(ROOT, "icons"), "icons"),
]

a = Analysis(
    [os.path.join(ROOT, "app", "main.py")],
    pathex=[os.path.join(ROOT, "app")],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "PyQt5.QtWebEngineWidgets",
        "PyQt5.QtWebEngineCore",
        "PyQt5.QtWebChannel",
        "PyQt5.QtNetwork",
        "paths",
        "icon_rotator",
        "translator_service",
        "win_hooks",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Claudia",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "icons", "owl_book.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Claudia",
)
