@echo off
rem AED Central: start the server automatically when this PC starts, even before anyone logs in.
rem Run ONCE: right-click this file -> "Run as administrator".
rem   install-autostart.cmd           add (or replace) the task and start it now
rem   install-autostart.cmd remove    stop and remove the task
rem The task runs run-central.cmd (which restarts the server if it stops) as the SYSTEM account.
setlocal
net session >nul 2>nul || (echo Please right-click this file and choose "Run as administrator". & pause & exit /b 1)
set TASK=AED Central
if /i "%~1"=="remove" (
  schtasks /End /TN "%TASK%" >nul 2>nul
  schtasks /Delete /TN "%TASK%" /F
  echo Removed. Stop a server that is still running with Task Manager ^(python^).
  pause & exit /b 0
)
rem The SYSTEM account cannot see a Python installed only for your user, so remember the full path now.
set PYEXE=
for /f "delims=" %%p in ('python -c "import sys; print(sys.executable)" 2^>nul') do set PYEXE=%%p
if not defined PYEXE for /f "delims=" %%p in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set PYEXE=%%p
if not defined PYEXE (echo Python was not found. Install Python 3 first. & pause & exit /b 1)
> "%~dp0python-path.txt" echo "%PYEXE%"
echo Python: %PYEXE%
schtasks /Create /TN "%TASK%" /TR "\"%~dp0run-central.cmd\"" /SC ONSTART /RU SYSTEM /RL HIGHEST /F || (pause & exit /b 1)
schtasks /Run /TN "%TASK%"
echo.
echo Done. AED Central now starts by itself whenever this PC starts.
echo   Log:      %~dp0..\..\central_data\server.log
echo   Stop it:  schtasks /End /TN "AED Central"   then end python.exe in Task Manager
echo   Remove:   install-autostart.cmd remove   (as administrator)
echo Close any server you started by hand first, or the new one cannot use the port.
pause
