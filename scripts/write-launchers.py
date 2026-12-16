"""Generate pure ASCII + CRLF .bat launchers for Claudia (Apple HIG Edition)."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FILES = {
    "启动Claudia.bat": """@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo [ERROR] Python 3 not found in PATH.
    pause
    exit /b 1
  )
  start "" python "%~dp0app\\main.py"
  exit /b 0
)
start "" pythonw "%~dp0app\\main.py"
exit /b 0
""",
    "启动Claudia(调试模式).bat": """@echo off
cd /d "%~dp0"
python "%~dp0app\\main.py"
if errorlevel 1 (
  echo.
  pause
)
""",
}

for name, text in FILES.items():
    out = os.path.join(ROOT, name)
    raw = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")
    with open(out, "wb") as f:
        f.write(raw)
    print(f"[✓] Wrote pure ASCII+CRLF: {name}")
