@echo off
rem Double-click me, or run: start.bat C:\path\to\project
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% "%~dp0coder.py" %*
if errorlevel 1 pause
