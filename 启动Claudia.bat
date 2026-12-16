@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo [ERROR] Python 3 not found in PATH.
    pause
    exit /b 1
  )
  start "" python "%~dp0app\main.py"
  exit /b 0
)
start "" pythonw "%~dp0app\main.py"
exit /b 0
