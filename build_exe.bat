@echo off
setlocal
cd /d "%~dp0"

echo ==================================================
echo   Email Intelligence - Build Single Windows EXE
echo ==================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found on this build PC.
    echo Note: Python is ONLY needed once to BUILD the EXE.
    echo After building, EmailIntelligence.exe runs on ANY Windows PC with NO installs.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo Creating build environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
echo Installing build dependencies...
python -m pip install --upgrade pip
pip install -r requirements.txt

echo Running PyInstaller...
pyinstaller --clean --noconfirm EmailIntelligence.spec
if errorlevel 1 (
    echo [ERROR] Build failed. Check the messages above.
    pause
    exit /b 1
)

echo Running EXE smoke test...
dist\EmailIntelligence.exe --smoke-test
if errorlevel 1 (
    echo [ERROR] Smoke test failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built: %CD%\dist\EmailIntelligence.exe
echo Copy EmailIntelligence.exe into its own folder and double-click to run!
pause
