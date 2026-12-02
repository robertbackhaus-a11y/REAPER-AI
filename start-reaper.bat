@echo off
rem Doppelklick-Start fuer REAPER-AI. Parameter werden an start-reaper.ps1 weitergereicht,
rem z. B.: start-reaper.bat -Port 8080 -NoBrowser
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-reaper.ps1" %*
if errorlevel 1 pause
