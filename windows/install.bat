@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Metropolin - install
rem ---------------------------------------------------------------------------
rem  Installs Metropolin on this computer (no Docker, no admin rights needed):
rem    %LOCALAPPDATA%\Metropolin\app    the program (replaced by every update)
rem    %LOCALAPPDATA%\Metropolin\venv   its own Python packages
rem    %LOCALAPPDATA%\Metropolin\data   your database, backups and logs (never touched by updates)
rem    %LOCALAPPDATA%\Metropolin\.env   your keys (never touched by updates)
rem  and puts a "Metropolin" shortcut on the desktop and in the Start menu.
rem  Run it again at any time: it repairs the install and keeps your data and keys.
rem ---------------------------------------------------------------------------
set "ROOT=%LOCALAPPDATA%\Metropolin"
set "APP=%ROOT%\app"
set "VENV=%ROOT%\venv"
for %%I in ("%~dp0..") do set "SRC=%%~fI"
set "MODE=%~1"

echo.
echo  Metropolin - installing into %ROOT%
echo.

rem --- 1. Python 3.11 or newer --------------------------------------------------
set "PY="
call :trypy py -3.13
if not defined PY call :trypy py -3.12
if not defined PY call :trypy py -3.11
if not defined PY call :trypy py -3
if not defined PY call :trypy python
if not defined PY call :trypy "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PY call :trypy "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  echo  Python 3.11+ was not found. Installing Python 3.12 for this user with winget...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  call :trypy "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  if not defined PY call :trypy py -3.12
)
if not defined PY (
  echo.
  echo  Could not find or install Python.
  echo  Install Python 3.12 from https://www.python.org/downloads/  ^(tick "Add python.exe to PATH"^)
  echo  and run this file again.
  pause
  exit /b 1
)
echo  [1/5] Python: %PY%

rem --- 2. stop a running copy, then copy the program ------------------------------
if exist "%APP%\windows\stop.bat" call "%APP%\windows\stop.bat" quiet
if /i "%SRC%"=="%APP%" (
  echo  [2/5] Program files already in place
) else (
  robocopy "%SRC%" "%APP%" /MIR /XD .git .venv venv __pycache__ .pytest_cache node_modules backups docs cache transcripts logs dist /XF *.db *.db-* *.pid .env /NFL /NDL /NJH /NJS /NP >nul
  if errorlevel 8 (
    echo  Copying the program failed.
    pause
    exit /b 1
  )
  echo  [2/5] Program copied to %APP%
)

rem --- 3. packages ------------------------------------------------------------
rem an environment left from a Python that was removed since does not start: build it again
if exist "%VENV%" "%VENV%\Scripts\python.exe" -c "import sys" >nul 2>&1 || rmdir /s /q "%VENV%"
if not exist "%VENV%\Scripts\python.exe" %PY% -m venv "%VENV%"
"%VENV%\Scripts\python.exe" -c "import sys" >nul 2>&1 || goto venvfail
echo  [3/5] Installing packages (the first time takes a few minutes)...
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
"%VENV%\Scripts\python.exe" -m pip install -e "%APP%" --quiet --disable-pip-version-check || goto pipfail
findstr /b /i "IBKR_LIVE=true" "%ROOT%\.env" >nul 2>&1 && "%VENV%\Scripts\python.exe" -m pip install -e "%APP%[ibkr]" --quiet --disable-pip-version-check

rem --- 4. data folder and keys ------------------------------------------------
if not exist "%ROOT%\data" mkdir "%ROOT%\data"
set "NEWENV="
if not exist "%ROOT%\.env" (
  copy /y "%APP%\.env.example" "%ROOT%\.env" >nul
  set "NEWENV=1"
)
echo  [4/5] Data: %ROOT%\data    Keys: %ROOT%\.env

rem --- 5. shortcuts ------------------------------------------------------------
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w=New-Object -ComObject WScript.Shell;" ^
  "foreach($d in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){" ^
  " $s=$w.CreateShortcut((Join-Path $d 'Metropolin.lnk')); $s.TargetPath='%APP%\windows\Metropolin.bat';" ^
  " $s.WorkingDirectory='%ROOT%'; $s.WindowStyle=7; $s.IconLocation='%APP%\windows\metropolin.ico,0';" ^
  " $s.Description='Metropolin - S&P 500 city'; $s.Save() }"
echo  [5/5] Shortcut "Metropolin" on the desktop and in the Start menu

if defined NEWENV (
  echo.
  echo  Notepad opens your keys file. Paste the same values you had on Railway, save, and close it.
  echo  ^(The keys stay on this computer only.^)
  start /wait notepad "%ROOT%\.env"
)

if /i "%MODE%"=="/update" goto done

echo.
choice /c YN /n /t 20 /d N /m " Start Metropolin automatically when Windows starts (without opening the browser)? [Y/N] "
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Metropolin.lnk"
if errorlevel 2 (
  if exist "%STARTUP%" del "%STARTUP%"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%STARTUP%'); $s.TargetPath='%APP%\windows\Metropolin.bat';" ^
    "$s.Arguments='--no-browser'; $s.WorkingDirectory='%ROOT%'; $s.WindowStyle=7; $s.IconLocation='%APP%\windows\metropolin.ico,0'; $s.Save()"
)

:done
echo.
echo  Done. Double-click "Metropolin" on the desktop to open it.
echo.
if /i not "%MODE%"=="/update" pause
exit /b 0

:venvfail
echo.
echo  Creating the Python environment failed with %PY%.
echo  Install Python 3.12 from https://www.python.org/downloads/  (tick "Add python.exe to PATH")
echo  and run this file again.
pause
exit /b 1

:pipfail
echo.
echo  Installing packages failed. Check the internet connection and run this file again.
pause
exit /b 1

:trypy
rem a Python counts only if it really starts and is 3.11+. A removed Python can still be listed by the py launcher,
rem which then fails with a negative code, so the exit code must be exactly 0 (not "below 1").
%* -c "import sys, venv; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%errorlevel%"=="0" set "PY=%*"
exit /b 0
