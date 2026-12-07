@echo off
rem AED Central: keep the server running on Windows.
rem Starts aedcentral.py and starts it again 10 seconds after it stops for any reason
rem (a crash, or the built-in watchdog ending a server that hangs). Output goes to central_data\server.log.
rem Started by the "AED Central" task (install-autostart.cmd); you can also double-click it.
setlocal
cd /d "%~dp0..\.."
if not exist central_data mkdir central_data
set PY=python
where py >nul 2>nul && set PY=py -3
if exist "%~dp0python-path.txt" set /p PY=<"%~dp0python-path.txt"
:loop
for %%A in (central_data\server.log) do if %%~zA GTR 10000000 move /y central_data\server.log central_data\server.old.log >nul
echo %date% %time% starting AED Central >> central_data\server.log
%PY% aedcentral.py >> central_data\server.log 2>&1
echo %date% %time% AED Central stopped (exit code %errorlevel%), starting again in 10 s >> central_data\server.log
timeout /t 10 /nobreak >nul
goto loop
