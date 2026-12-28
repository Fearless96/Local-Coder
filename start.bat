@echo off
rem Double-click me, or run: start.bat C:\path\to\project
set PY=python
where py >nul 2>nul && set PY=py -3
if exist "%USERPROFILE%\.local-coder\runtime\python\python.exe" set PY="%USERPROFILE%\.local-coder\runtime\python\python.exe"
%PY% "%~dp0coder.py" %*
if errorlevel 1 pause
