@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0chaoxing-3.1.4"
set "PYTHON=%APP_DIR%\.venv313\Scripts\python.exe"
set "CONFIG=%APP_DIR%\config.ini"
set "BRIDGE_CONTROL=%~dp0WebAI2API\local-control.mjs"

if not exist "%PYTHON%" goto missing_python
if not exist "%CONFIG%" goto missing_config
if not exist "%BRIDGE_CONTROL%" goto missing_bridge
where node >nul 2>nul
if errorlevel 1 goto missing_node

pushd "%APP_DIR%"
echo Starting Chaoxing helper with the local WebAI bridge...
echo Press Ctrl+C to stop.
echo.
node "%BRIDGE_CONTROL%" course %*
set "EXIT_CODE=%ERRORLEVEL%"
popd
echo.
echo Program exited with code %EXIT_CODE%.
echo Log file: %APP_DIR%\chaoxing.log
pause
exit /b %EXIT_CODE%

:missing_python
echo [ERROR] Python 3.13 virtual environment was not found:
echo %PYTHON%
pause
exit /b 1

:missing_config
echo [ERROR] Configuration file was not found:
echo %CONFIG%
pause
exit /b 1

:missing_bridge
echo [ERROR] Local WebAI launcher was not found:
echo %BRIDGE_CONTROL%
pause
exit /b 1

:missing_node
echo [ERROR] Node.js was not found.
pause
exit /b 1
