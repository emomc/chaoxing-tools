@echo off
setlocal EnableExtensions
set "APP_DIR=%~dp0chaoxing-3.1.4"
set "PYTHON=%APP_DIR%\.venv313\Scripts\python.exe"
set "CONFIG=%APP_DIR%\config.ini"

if not exist "%PYTHON%" goto missing_python
if not exist "%CONFIG%" goto missing_config

pushd "%APP_DIR%"
echo Rechecking incomplete video tasks, including completed chapters...
echo No quiz answers will be generated, saved, or submitted.
echo Stop any other course window before continuing. Press Ctrl+C to stop.
echo.
"%PYTHON%" main.py -c "%CONFIG%" --videos-only --recheck-completed %*
set "EXIT_CODE=%ERRORLEVEL%"
popd
echo.
echo Program exited with code %EXIT_CODE%.
echo Log file: %APP_DIR%\chaoxing.log
pause
exit /b %EXIT_CODE%

:missing_python
echo [ERROR] Python environment was not found:
echo %PYTHON%
pause
exit /b 1

:missing_config
echo [ERROR] Configuration file was not found:
echo %CONFIG%
pause
exit /b 1
