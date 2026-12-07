@echo off
setlocal
cd /d "%~dp0WebAI2API"
node local-control.mjs check %*
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
