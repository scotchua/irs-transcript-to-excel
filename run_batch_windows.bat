@echo off
REM Batch run: processes every client folder in the transcript inbox and writes
REM one workbook per client and tax year, plus Roll-up.xlsx, to the outbox.
REM Folders come from reference\batch.yaml (copy batch.yaml.example to start).
REM
REM   run_batch_windows.bat            run now; the window stays open at the end
REM   run_batch_windows.bat --force    reprocess every client, even unchanged ones
REM   run_batch_windows.bat --quiet    for the scheduled task: short output, no pause
REM
REM Nothing is uploaded. Transcripts never leave this machine.
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"

set "QUIET="
for %%A in (%*) do if /i "%%~A"=="--quiet" set "QUIET=1"

set "PYEXE=%CD%\.runtime\python\python.exe"
set "PY="
if not exist "%PYEXE%" goto trysystem
"%PYEXE%" -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set PY="%PYEXE%"
if defined PY goto run

:trysystem
py -3 -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto run
python -c "import pdfplumber, openpyxl, yaml" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto run

echo No working Python found. Run run_windows.bat once first so it can set one up,
echo or install Python with the pdfplumber, openpyxl and pyyaml packages.
if not defined QUIET pause
exit /b 1

:run
%PY% scripts\batch_run.py %*
set "RC=%ERRORLEVEL%"
echo.
if not defined QUIET pause
exit /b %RC%
