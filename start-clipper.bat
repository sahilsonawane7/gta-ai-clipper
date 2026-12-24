@echo off
title GTA 6 AI Clipper
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo Starting GTA 6 AI Clipper... (keep this window open; it can stay minimized)
echo Review page: http://127.0.0.1:8770
set FIRST=1
:loop
if "%FIRST%"=="1" (
  ".venv\Scripts\python.exe" -m clipper run
) else (
  ".venv\Scripts\python.exe" -m clipper run --no-browser
)
set FIRST=0
echo.
echo The clipper stopped. Restarting in 10 seconds... (close this window to stop it for real)
timeout /t 10 /nobreak >nul
goto loop
