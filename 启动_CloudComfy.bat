@echo off
title CloudComfy Scheduler - 127.0.0.1:8899
cd /d "C:\code\cloud"

if not defined XGY_TOKEN (
  echo ============================================================
  echo   XGY_TOKEN is not set.
  echo   Run the setup script once:
  echo     powershell -ExecutionPolicy Bypass -File "C:\code\cloud\setup_xgy.ps1"
  echo   It asks for the token and the private image ID.
  echo ============================================================
  pause
  exit /b 1
)

echo ============================================================
echo   Starting CloudComfy scheduler    panel http://127.0.0.1:8899/
echo ============================================================
start "CloudComfy Scheduler" /min "C:\code\cloud\.venv\Scripts\python.exe" -m cloudcomfy serve
ping -n 6 127.0.0.1 >nul
echo Current status:
chcp 65001 >nul
curl -s http://127.0.0.1:8899/api/status
echo.
echo Closing this window does NOT stop the scheduler.
echo To destroy cloud instances manually:
echo   .venv\Scripts\python.exe -m cloudcomfy destroy --prefixed
pause
