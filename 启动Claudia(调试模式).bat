@echo off
cd /d "%~dp0"
python "%~dp0app\main.py"
if errorlevel 1 (
  echo.
  pause
)
