@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin - uninstall
rem Removes the program and its shortcuts. Your database, backups and keys stay unless you choose to delete them.
set "ROOT=%LOCALAPPDATA%\Metropolin"
if /i not "%~1"=="/fromtemp" (
  copy /y "%~f0" "%TEMP%\metropolin-uninstall.bat" >nul
  "%TEMP%\metropolin-uninstall.bat" /fromtemp
  exit /b
)
if exist "%ROOT%\app\windows\stop.bat" call "%ROOT%\app\windows\stop.bat" quiet
for %%L in ("%USERPROFILE%\Desktop\Metropolin.lnk" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Metropolin.lnk" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Metropolin.lnk") do if exist %%L del %%L
powershell -NoProfile -Command "$p=Join-Path ([Environment]::GetFolderPath('Desktop')) 'Metropolin.lnk'; if(Test-Path $p){Remove-Item $p}"
if exist "%ROOT%\app" rmdir /s /q "%ROOT%\app"
if exist "%ROOT%\venv" rmdir /s /q "%ROOT%\venv"
echo The program was removed.
choice /c YN /n /m "Also delete your data (database, backups) and keys file? [Y/N] "
if errorlevel 2 (
  echo Kept: %ROOT%\data and %ROOT%\.env
) else (
  rmdir /s /q "%ROOT%"
  echo Everything was deleted.
)
pause
