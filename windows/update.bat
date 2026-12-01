@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin - update
rem Downloads the latest version from GitHub and installs it, then opens Metropolin. Your data and keys are kept.
rem Metropolin.bat runs this by itself when there is a newer version (/auto); you can also run it by hand.
rem This file is replaced during the update, so it first runs from a temporary copy.
if /i not "%~1"=="/fromtemp" (
  copy /y "%~f0" "%TEMP%\metropolin-update.bat" >nul
  "%TEMP%\metropolin-update.bat" /fromtemp %*
  exit /b
)
shift
if /i "%~1"=="/auto" shift
set "ARGS="
:args
if "%~1"=="" goto argsdone
set "ARGS=%ARGS% %1"
shift
goto args
:argsdone

set "ROOT=%LOCALAPPDATA%\Metropolin"
set "ZIP=%TEMP%\metropolin-main.zip"
set "OUT=%TEMP%\metropolin-src"
set "SHA="
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "try{[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-RestMethod -UseBasicParsing -TimeoutSec 10 -Headers @{Accept='application/vnd.github.sha'} 'https://api.github.com/repos/yehudasnow-alt/trade-world/commits/main' | Where-Object { $_.ToString().Trim() -match '\A[0-9a-f]{40}\z' }}catch{}"`) do set "SHA=%%S"
echo Downloading the latest version...
if exist "%OUT%" rmdir /s /q "%OUT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12';" ^
  "Invoke-WebRequest -UseBasicParsing 'https://github.com/yehudasnow-alt/trade-world/archive/refs/heads/main.zip' -OutFile '%ZIP%';" ^
  "Expand-Archive -Force '%ZIP%' '%OUT%'"
if not exist "%OUT%\trade-world-main\windows\install.bat" goto failed
call "%OUT%\trade-world-main\windows\install.bat" /update
if not "%errorlevel%"=="0" goto failed
if defined SHA >"%ROOT%\installed.sha" echo %SHA%
del "%ZIP%" >nul 2>&1
rmdir /s /q "%OUT%" >nul 2>&1
echo Updated. Opening Metropolin...
set "METRO_NO_UPDATE=1"
start "Metropolin" /min "%ROOT%\app\windows\Metropolin.bat"%ARGS%
ping -n 3 127.0.0.1 >nul
exit /b 0

:failed
echo.
echo The update did not finish (no internet?). Opening the version you have.
set "METRO_NO_UPDATE=1"
if exist "%ROOT%\app\windows\Metropolin.bat" start "Metropolin" /min "%ROOT%\app\windows\Metropolin.bat"%ARGS%
ping -n 4 127.0.0.1 >nul
exit /b 1
