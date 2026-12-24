@echo off
REM Double-click to report a problem. It opens a form in your browser and sends nothing itself.
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"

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

echo Please run run_windows.bat once first. It finishes setting up the tool.
pause
exit /b 1

:run
REM One line on purpose: an update can replace this file while it is running.
%PY% support\report_problem.py & echo. & pause & exit /b
