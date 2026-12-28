@echo off
rem Double-click me to install Local Coder on this PC.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 echo Something went wrong. The message above says what.
pause
