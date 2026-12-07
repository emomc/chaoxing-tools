@echo off
setlocal
cd /d "%~dp0"
if not exist ".remote-deploy\.venv\Scripts\python.exe" (
    echo Remote connection tools are not installed.
    pause
    exit /b 1
)
".remote-deploy\.venv\Scripts\python.exe" "chaoxing-3.1.4\deploy\service\remote_connection.py" --host 150.138.79.9 --port 10042 --username root --background
if errorlevel 1 (
    echo Remote connection did not start. No local service was changed.
    pause
    exit /b 1
)
echo.
echo Remote control: http://127.0.0.1:3313
echo Remote API: http://127.0.0.1:13100
echo The local backend and AI service are unchanged.
pause
