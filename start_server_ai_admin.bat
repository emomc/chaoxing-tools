@echo off
setlocal
cd /d "%~dp0"
where ssh.exe >nul 2>nul
if errorlevel 1 (
    echo Windows OpenSSH Client is not installed.
    pause
    exit /b 1
)
echo Server AI administration: http://127.0.0.1:13000/
echo AI access key file: .remote-deploy\server-ai-token
echo Enter the SSH password when prompted. Keep this window open while logging in.
echo This connection is for administration only. No local service will be stopped.
echo Press Ctrl+C to close this administration connection.
ssh.exe -N -T -p 10042 -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o PreferredAuthentications=password -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -L 127.0.0.1:13000:127.0.0.1:3000 root@150.138.79.9
if errorlevel 1 (
    echo Administration connection ended or the local port was already occupied.
    echo No existing service or connection was stopped.
    pause
    exit /b 1
)
