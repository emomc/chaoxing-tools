@echo off
setlocal
cd /d "%~dp0WebAI2API"
echo Local management token. Do not share it or post a screenshot.
node local-control.mjs key
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
