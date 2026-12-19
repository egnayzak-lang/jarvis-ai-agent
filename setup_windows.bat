@echo off
cd /d "%~dp0"
if not exist .venv py -m venv .venv
if errorlevel 1 (echo Python is required. Install it from python.org with "Add Python to PATH". & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (echo Dependency install failed. & pause & exit /b 1)
if not exist .env copy .env.example .env >nul
echo.
echo Setup finished.
echo   1. Put your Gemini API key in .env, or paste it in the app's Settings page.
echo   2. Run run_web.bat for the browser version, or run_windows.bat for the desktop shell.
echo   The desktop shell needs the optional extras: .venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
pause
