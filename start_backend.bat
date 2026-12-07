@echo off
setlocal EnableExtensions
set "APP_DIR=%~dp0chaoxing-3.1.4"
set "PYTHON=%APP_DIR%\.venv313\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [ERROR] The Python virtual environment was not found.
    pause
    exit /b 1
)
"%PYTHON%" -c "import waitress, cryptography" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Run install_backend_requirements.bat first.
    pause
    exit /b 1
)
pushd "%APP_DIR%"
echo Checking or starting the headless backend...
echo Default API: http://127.0.0.1:3100
echo A healthy existing instance will be reused. This launcher does not create course tasks.
node "%~dp0WebAI2API\local-control.mjs" backend %*
set "EXIT_CODE=%ERRORLEVEL%"
popd
pause
exit /b %EXIT_CODE%
