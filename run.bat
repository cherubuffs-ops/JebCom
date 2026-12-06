@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Setup has not been run yet. Double-click setup.bat first.
    pause
    exit /b 1
)

echo Starting JebCom at http://127.0.0.1:7865
echo Keep this window open while you use JebCom. Close it to stop.
start "" "http://127.0.0.1:7865"
".venv\Scripts\python.exe" -m uvicorn jebcom.app:app --host 127.0.0.1 --port 7865
echo.
echo JebCom stopped. If you saw an error above, read it or send it to me.
pause
