@echo off
rem AED Central: package this PC's data (database, pictures, clips, site photos) for a move to a new server.
rem First open the site, Administration, Platform, and click "Back up now" (the newest backup is used, so the
rem server can keep running). Then double-click this file. It makes aed-data.tgz in the aed-monitor folder.
setlocal
cd /d "%~dp0..\.."
set DATA=central_data
set NEWEST=
for /f "delims=" %%f in ('dir /b /o-n "%DATA%\backups\central-*.db" 2^>nul') do if not defined NEWEST set NEWEST=%%f
if not defined NEWEST (
  echo No database backup found. In the site open Administration, Platform, click "Back up now", then run this again.
  pause
  exit /b 1
)
set STAGE=%TEMP%\aed-export
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%"
copy /y "%DATA%\backups\%NEWEST%" "%STAGE%\central.db" >nul
for %%d in (snapshots clips site_images) do if exist "%DATA%\%%d" robocopy "%DATA%\%%d" "%STAGE%\%%d" /E /NFL /NDL /NJH /NJS /NP >nul
set OUT=%CD%\aed-data.tgz
if exist "%OUT%" del "%OUT%"
tar -czf "%OUT%" -C "%STAGE%" .
if not exist "%OUT%" (
  echo Packing failed.
  pause
  exit /b 1
)
rmdir /s /q "%STAGE%"
echo.
echo Done: %OUT%
echo Database from the backup %NEWEST%
echo.
echo Copy it to the new server, for example:
echo   own server:  scp "%OUT%" root@YOUR-SERVER-IP:/root/
echo   Render:      scp "%OUT%" SERVICE-ID@ssh.singapore.render.com:/var/data/restore.tgz  then restart the service
pause
