"""
Daily Owl Icon Rotation Manager for Claudia (Apple HIG Edition).
Rotates once per calendar day (date.today().toordinal() % 2):
  Even -> owl_book (看书猫头鹰)
  Odd  -> owl_laptop (敲电脑猫头鹰)
"""

import ctypes
import datetime
import os
import subprocess
import threading

from paths import ICONS_DIR

OWL_ICONS = [
    {
        "id": "owl_book",
        "label": "看书猫头鹰",
        "ico": os.path.join(ICONS_DIR, "owl_book.ico"),
        "png64": os.path.join(ICONS_DIR, "owl_book_64.png"),
        "png256": os.path.join(ICONS_DIR, "owl_book.png"),
    },
    {
        "id": "owl_laptop",
        "label": "敲电脑猫头鹰",
        "ico": os.path.join(ICONS_DIR, "owl_laptop.ico"),
        "png64": os.path.join(ICONS_DIR, "owl_laptop_64.png"),
        "png256": os.path.join(ICONS_DIR, "owl_laptop.png"),
    },
]


def set_windows_app_id(app_id="Claudia.AppleUI.Companion"):
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def get_daily_icon_index(target_date=None):
    d = target_date or datetime.date.today()
    return d.toordinal() % len(OWL_ICONS)


def get_icon_info(index=None):
    idx = get_daily_icon_index() if index is None else (int(index) % len(OWL_ICONS))
    return idx, OWL_ICONS[idx]


def sync_desktop_shortcut_icon(ico_path):
    if not ico_path or not os.path.exists(ico_path):
        return

    def _worker():
        try:
            ps = (
                "$desktop = [Environment]::GetFolderPath('Desktop'); "
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$want = '{ico_path.replace(chr(39), chr(39)*2)},0'; "
                "$changed = $false; "
                "foreach ($nm in @('Claudia (Apple版).lnk')) { "
                "  $lnk = Join-Path $desktop $nm; "
                "  if (Test-Path $lnk) { "
                "    $sc = $ws.CreateShortcut($lnk); "
                "    if ($sc.IconLocation -ne $want) { $sc.IconLocation = $want; $sc.Save(); $changed = $true; } "
                "  } "
                "} "
                "if ($changed) { "
                "  Add-Type -MemberDefinition '[DllImport(\"shell32.dll\")] public static extern void SHChangeNotify(int e, int f, IntPtr d1, IntPtr d2);' -Name ShNotify -Namespace Win32; "
                "  [Win32.ShNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero); "
                "}"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                timeout=8,
            )
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()
