@echo off
setlocal EnableExtensions
rem Turns Metropolin off (the same as closing its window).
set "DATA_DIR=%LOCALAPPDATA%\Metropolin\data"
set "PIDF=%DATA_DIR%\metropolin.pid"
if not exist "%PIDF%" (
  if /i not "%~1"=="quiet" echo Metropolin is not running.
  exit /b 0
)
set /p MPID=<"%PIDF%"
rem only if that process is still Metropolin's Python (a left-over file must not stop anything else)
tasklist /FI "PID eq %MPID%" /NH 2>nul | find /i "python" >nul || (
  del "%PIDF%" >nul 2>&1
  if /i not "%~1"=="quiet" echo Metropolin is not running.
  exit /b 0
)
echo.>"%DATA_DIR%\stopped.flag"
taskkill /PID %MPID% /T /F >nul 2>&1
del "%PIDF%" >nul 2>&1
if /i not "%~1"=="quiet" echo Metropolin stopped.
rem give Windows a moment to release the database file
ping -n 2 127.0.0.1 >nul
exit /b 0
