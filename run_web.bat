@echo off
cd /d "%~dp0"
rem Give uvicorn a moment to bind before the browser asks for the page.
start "" cmd /c "timeout /t 2 >nul & start http://127.0.0.1:8000"
.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000
pause
