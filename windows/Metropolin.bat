@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin
rem Opens Metropolin: updates itself when GitHub has a newer version, starts the local server on this computer only
rem (127.0.0.1) and opens the browser. Closing this window turns it off. Next time it fills in whatever it missed meanwhile.
rem No automatic update: put AUTO_UPDATE=false in the keys file.
set "ROOT=%LOCALAPPDATA%\Metropolin"
set "METRO_ENV_FILE=%ROOT%\.env"
set "DATA_DIR=%ROOT%\data"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%ROOT%\venv\Scripts\python.exe" (
  echo Metropolin is not installed yet. Run windows\install.bat first.
  pause
  exit /b 1
)

rem --- automatic update: once per start, only when there is a newer version, never while it is already open ---
if defined METRO_NO_UPDATE goto run
findstr /b /i /c:"AUTO_UPDATE=false" "%ROOT%\.env" >nul 2>&1 && goto run
call :running && goto run
set "LATEST="
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "try{[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-RestMethod -UseBasicParsing -TimeoutSec 6 -Headers @{Accept='application/vnd.github.sha'} 'https://api.github.com/repos/yehudasnow-alt/trade-world/commits/main' | Where-Object { $_.ToString().Trim() -match '\A[0-9a-f]{40}\z' }}catch{}"`) do set "LATEST=%%S"
if not defined LATEST goto run
set "CUR="
if exist "%ROOT%\installed.sha" set /p CUR=<"%ROOT%\installed.sha"
if /i "%LATEST%"=="%CUR%" goto run
echo A newer version is available: updating (about a minute), then Metropolin opens.
rem no "call": update.bat takes over this window and starts the new version itself
"%~dp0update.bat" /auto %*

:run
if exist "%DATA_DIR%\stopped.flag" del "%DATA_DIR%\stopped.flag" >nul 2>&1
"%ROOT%\venv\Scripts\python.exe" -m metro.cli app %*
if not "%errorlevel%"=="0" if not exist "%DATA_DIR%\stopped.flag" (
  echo.
  echo Metropolin stopped with an error. The log is in %DATA_DIR%\logs\metropolin.log
  pause
)
exit /b

:running
if not exist "%DATA_DIR%\metropolin.pid" exit /b 1
set /p MPID=<"%DATA_DIR%\metropolin.pid"
tasklist /FI "PID eq %MPID%" /NH 2>nul | find /i "python" >nul
exit /b
