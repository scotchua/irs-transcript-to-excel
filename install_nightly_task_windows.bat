@echo off
REM Sets up the nightly batch run as a Windows scheduled task (2:00 AM daily).
REM Run this once, on the machine that should do the processing, signed in as the
REM account that should own the task. Run it again to change the time; it replaces
REM the old task. To remove it:  schtasks /Delete /TN "Transcript to Excel nightly batch" /F
REM
REM Before you run this:
REM   1. reference\batch.yaml exists, with full inbox and outbox paths.
REM      Use \\server\share paths, not mapped drive letters: a scheduled task
REM      cannot see mapped drives.
REM   2. run_batch_windows.bat works when you double-click it.
setlocal
cd /d "%~dp0"
set "TASK=Transcript to Excel nightly batch"
set "RUNAT=02:00"
if not "%~1"=="" set "RUNAT=%~1"

if not exist "reference\batch.yaml" (
  echo reference\batch.yaml is missing. Copy reference\batch.yaml.example to
  echo reference\batch.yaml, fill in the inbox and outbox folders, then run this again.
  pause
  exit /b 1
)

echo Creating the scheduled task "%TASK%" to run daily at %RUNAT%
echo as %USERDOMAIN%\%USERNAME%.
echo.
echo Windows will ask for this account's password so the task can run while
echo nobody is signed in. The password goes to Windows Task Scheduler only.
echo.
schtasks /Create /F /SC DAILY /ST %RUNAT% /TN "%TASK%" /RU "%USERDOMAIN%\%USERNAME%" /TR "\"%~dp0run_batch_windows.bat\" --quiet"
if errorlevel 1 (
  echo.
  echo The task was not created. If the message above says access is denied, run this
  echo again from a Command Prompt opened with "Run as administrator".
  pause
  exit /b 1
)
echo.
echo Done. To test it now:  schtasks /Run /TN "%TASK%"
echo Then open Roll-up.xlsx in the outbox. _batch-log.txt there records each run.
pause
exit /b 0
