@echo off
REM Double-click this. It sets itself up on first run and needs no admin rights.
REM Nothing is uploaded. Transcripts never leave this PC.
setlocal
cd /d "%~dp0"

REM Shared installs: several users run from one folder, so do not scatter
REM bytecode caches into it and do not race on them.
set "PYTHONDONTWRITEBYTECODE=1"

set "PYTAG=20260728"
set "PYVER=3.12.13"
set "RT=%CD%\.runtime"
set "PYEXE=%RT%\python\python.exe"
set "TRIPLE=x86_64-pc-windows-msvc"
set "ASSET=cpython-%PYVER%+%PYTAG%-%TRIPLE%-install_only.tar.gz"
set "URL=https://github.com/astral-sh/python-build-standalone/releases/download/%PYTAG%/cpython-%PYVER%%%2B%PYTAG%-%TRIPLE%-install_only.tar.gz"
set "PY="

REM 1. Private runtime from a previous run.
if not exist "%PYEXE%" goto trysystem
"%PYEXE%" -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set PY="%PYEXE%"
if defined PY goto run

:trysystem
REM 2. A system Python that already has what we need. Nothing to install.
py -3 -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto run
python -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto run

REM 3. Set up a private Python inside this folder. No admin, no PATH changes,
REM    no interference with any other Python on the PC. Delete .runtime to undo.
REM Read-only shared install: bootstrapping is an administrator's job, not the user's.
copy /y nul "%CD%\.writetest" >nul 2>&1
if errorlevel 1 goto readonly
del /q "%CD%\.writetest" >nul 2>&1

where curl >nul 2>&1
if errorlevel 1 goto notools
where tar >nul 2>&1
if errorlevel 1 goto notools

echo First run setup. This takes a minute or two and happens only once.
echo Installing a private copy of Python inside this folder. No admin rights needed.
echo.
if not exist "%RT%" mkdir "%RT%"

REM IT can pre-stage the archive so no PC needs GitHub access: put it in
REM runtime-cache\ or set TRANSCRIPT_PY_ARCHIVE to its full path.
set "SRC="
if defined TRANSCRIPT_PY_ARCHIVE if exist "%TRANSCRIPT_PY_ARCHIVE%" set "SRC=%TRANSCRIPT_PY_ARCHIVE%"
if not defined SRC if exist "runtime-cache\%ASSET%" set "SRC=runtime-cache\%ASSET%"

if defined SRC goto staged
echo Downloading Python %PYVER% (about 46 MB)...
curl -fL --retry 3 -o "%RT%\py.tar.gz" "%URL%"
if errorlevel 1 goto dlfail
goto extract

:staged
echo Using staged runtime: %SRC%
copy /y "%SRC%" "%RT%\py.tar.gz" >nul
if errorlevel 1 goto dlfail

:extract
tar -xzf "%RT%\py.tar.gz" -C "%RT%"
if errorlevel 1 goto extractfail
del /q "%RT%\py.tar.gz"

echo Installing the three packages this tool needs...
"%PYEXE%" -m pip install --quiet --disable-pip-version-check pdfplumber==0.11.10 openpyxl==3.1.5 pyyaml==6.0.3 > "%RT%\setup.log" 2>&1
if errorlevel 1 type "%RT%\setup.log"
if errorlevel 1 goto pipfail

"%PYEXE%" -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if errorlevel 1 goto pipfail
set PY="%PYEXE%"
echo Setup complete. Future runs start immediately.
echo.

:run
REM Double-click launches only. Command-line users get no desktop surprises.
if "%~1"=="" call :ensure_shortcut
REM One line on purpose: an update can replace this file while this window is open.
%PY% scripts\run_transcript.py %* & echo. & pause & exit /b 0

:ensure_shortcut
REM Adds "IRS Transcript to Excel" to the desktop with the app icon, once.
REM Never blocks the run: any failure prints a note and carries on.
REM   - skipped on a read-only shared install, where shortcuts are the admin's job
REM   - skipped if a file named no-desktop-shortcut sits in this folder
REM   - recreated automatically if this folder is moved
REM   - not recreated if the user deletes it; delete .shortcut-path to get it back
if exist "%CD%\no-desktop-shortcut" exit /b 0
copy /y nul "%CD%\.writetest" >nul 2>&1
if errorlevel 1 exit /b 0
del /q "%CD%\.writetest" >nul 2>&1
set "MARK=%CD%\.shortcut-path"
set "LAST="
if exist "%MARK%" set /p LAST=<"%MARK%"
if /i "%LAST%"=="%CD%" exit /b 0
set "CDQ=%CD:'=''%"
powershell -NoProfile -NonInteractive -Command "try { $d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'IRS Transcript to Excel.lnk')); $s.TargetPath='%CDQ%\run_windows.bat'; $s.WorkingDirectory='%CDQ%'; $s.IconLocation='%CDQ%\assets\app.ico,0'; $s.Description='Turn an IRS transcript into an Excel workpaper'; $s.Save() } catch { exit 1 }" >nul 2>&1
if errorlevel 1 goto shortcutfail
> "%MARK%" echo %CD%
echo Added "IRS Transcript to Excel" to your desktop. Use that from now on.
echo.
exit /b 0

:shortcutfail
echo Could not add a desktop shortcut on this PC. The tool still works from this folder.
echo.
exit /b 0

:readonly
echo This copy is installed read-only for shared use, and the Python it needs
echo is not available or is missing packages.
echo.
echo This is not something to fix yourself. Tell whoever maintains this tool that
echo the shared install can no longer find a working Python.
pause
exit /b 1

:notools
echo This PC is missing curl or tar, which means Windows 8 or an unpatched Windows 10.
echo Ask IT to update Windows, or to stage the Python runtime for you.
pause
exit /b 1

:dlfail
rmdir /s /q "%RT%" 2>nul
echo.
echo Download failed. Either this PC has no internet, or a network firewall blocks
echo github.com. Ask IT to stage this file on a share:
echo    %ASSET%
echo then put it in a folder named runtime-cache next to this file.
pause
exit /b 1

:extractfail
rmdir /s /q "%RT%" 2>nul
echo Extract failed.
pause
exit /b 1

:pipfail
rmdir /s /q "%RT%" 2>nul
echo Package install failed. If a network firewall blocks pypi.org, ask IT for a
echo pip index URL or a local wheel folder.
pause
exit /b 1
