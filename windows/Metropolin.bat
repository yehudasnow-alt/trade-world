@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin
rem Opens Metropolin: prepares, starts the local server on this computer only (127.0.0.1) and opens the browser.
rem Closing this window turns it off. Next time it fills in whatever it missed meanwhile.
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
if exist "%DATA_DIR%\stopped.flag" del "%DATA_DIR%\stopped.flag" >nul 2>&1
"%ROOT%\venv\Scripts\python.exe" -m metro.cli app %*
if not "%errorlevel%"=="0" if not exist "%DATA_DIR%\stopped.flag" (
  echo.
  echo Metropolin stopped with an error. The log is in %DATA_DIR%\logs\metropolin.log
  pause
)
