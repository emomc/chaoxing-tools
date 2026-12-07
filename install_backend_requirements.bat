@echo off
setlocal EnableExtensions
set "APP_DIR=%~dp0chaoxing-3.1.4"
pushd "%APP_DIR%"
".venv313\Scripts\python.exe" -m pip install -r requirements-service.txt
set "EXIT_CODE=%ERRORLEVEL%"
popd
pause
exit /b %EXIT_CODE%
