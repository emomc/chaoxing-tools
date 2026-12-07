@echo off
setlocal
cd /d "%~dp0WebAI2API"
where node >nul 2>nul
if errorlevel 1 (
    echo Node.js was not found.
    pause
    exit /b 1
)
node local-control.mjs start
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
