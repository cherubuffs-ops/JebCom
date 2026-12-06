@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Setup has not been run yet. Double-click setup.bat first.
    pause
    exit /b 1
)

if not exist "jebcom\app.py" (
    echo The dashboard is not built yet (it arrives in Phase 1).
    echo For now, test the kRPC connection with:
    echo   .\.venv\Scripts\python.exe tools\krpc_ping.py
    pause
    exit /b 0
)

start "" "http://127.0.0.1:7865"
".venv\Scripts\python.exe" -m uvicorn jebcom.app:app --host 127.0.0.1 --port 7865
pause
