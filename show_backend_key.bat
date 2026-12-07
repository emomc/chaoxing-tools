@echo off
setlocal
set "KEY_FILE=%~dp0chaoxing-3.1.4\.backend-state\api-token"
if not exist "%KEY_FILE%" (
    echo Start start_backend.bat first.
    pause
    exit /b 1
)
echo This token grants operator access. Keep it private.
type "%KEY_FILE%"
echo.
pause
