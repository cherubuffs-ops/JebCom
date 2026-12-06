@echo off
setlocal
cd /d "%~dp0"

echo === JebCom setup ===

rem uv installs to %USERPROFILE%\.local\bin; make sure this window can see it.
set "PATH=%USERPROFILE%\.local\bin;%PATH%"

where uv >nul 2>&1
if errorlevel 1 (
    echo uv not found. Installing uv with the official installer...
    powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    where uv >nul 2>&1
    if errorlevel 1 (
        echo.
        echo Could not install uv. Check your internet connection, then run setup.bat again.
        echo Manual install help: https://docs.astral.sh/uv/getting-started/installation/
        pause
        exit /b 1
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment with a managed Python 3.12 - your system Python is not touched...
    uv venv --python 3.12 .venv
    if errorlevel 1 (
        echo.
        echo Could not create the Python 3.12 environment. Check your internet connection and run setup.bat again.
        pause
        exit /b 1
    )
)

echo Installing packages (this can take a few minutes)...
uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
if errorlevel 1 (
    echo.
    echo Package install failed. Check your internet connection and read the messages above.
    pause
    exit /b 1
)

if not exist "voices" mkdir voices
if not exist "data\missions" mkdir data\missions

if not exist "voices\kokoro-v1.0.onnx" (
    echo Downloading Kokoro voice model...
    powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx' -OutFile 'voices\kokoro-v1.0.onnx'"
)
if not exist "voices\voices-v1.0.bin" (
    echo Downloading Kokoro voices file...
    powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin' -OutFile 'voices\voices-v1.0.bin'"
)
rem Backup voice (Piper, CPU). Optional: if these downloads fail, JebCom falls back to the Windows voice.
if not exist "voices\en_US-lessac-medium.onnx.json" (
    echo Downloading backup Piper voice settings...
    powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json' -OutFile 'voices\en_US-lessac-medium.onnx.json' } catch { }"
)
if not exist "voices\en_US-lessac-medium.onnx" (
    echo Downloading backup Piper voice...
    powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx' -OutFile 'voices\en_US-lessac-medium.onnx' } catch { }"
)
if not exist "voices\en_US-lessac-medium.onnx" echo Note: the backup Piper voice was not downloaded. That is fine, Kokoro is the main voice.
if not exist "voices\kokoro-v1.0.onnx" echo WARNING: Kokoro model download failed. Run setup.bat again later. JebCom will fall back to Windows voice.
if not exist "voices\voices-v1.0.bin" echo WARNING: Kokoro voices download failed. Run setup.bat again later.

if not exist "config.yaml" copy config.example.yaml config.yaml >nul

echo.
echo Setup finished. Double-click run.bat. For AI radio lines, paste a cheap-cloud API key under Voice and AI (or start a small local model). Spoken callouts work without a key. Start KSP with kRPC when you want a live flight.
pause
