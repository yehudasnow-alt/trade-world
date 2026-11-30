@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin - update
rem Downloads the latest version from GitHub and installs it. Your data and keys are kept.
rem This file is replaced during the update, so it first runs from a temporary copy.
if /i not "%~1"=="/fromtemp" (
  copy /y "%~f0" "%TEMP%\metropolin-update.bat" >nul
  "%TEMP%\metropolin-update.bat" /fromtemp
  exit /b
)
set "ZIP=%TEMP%\metropolin-main.zip"
set "OUT=%TEMP%\metropolin-src"
echo Downloading the latest version...
if exist "%OUT%" rmdir /s /q "%OUT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12';" ^
  "Invoke-WebRequest 'https://github.com/yehudasnow-alt/trade-world/archive/refs/heads/main.zip' -OutFile '%ZIP%';" ^
  "Expand-Archive -Force '%ZIP%' '%OUT%'"
if not exist "%OUT%\trade-world-main\windows\install.bat" (
  echo The download failed. Check the internet connection and try again.
  pause
  exit /b 1
)
call "%OUT%\trade-world-main\windows\install.bat" /update
del "%ZIP%" >nul 2>&1
rmdir /s /q "%OUT%" >nul 2>&1
echo Updated. Opening Metropolin...
start "" /min "%LOCALAPPDATA%\Metropolin\app\windows\Metropolin.bat"
ping -n 3 127.0.0.1 >nul
exit /b 0
