@echo off
rem Runs wp2gmail.py inside .venv (Windows).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo No .venv environment - run setup.bat first
    exit /b 1
)
.venv\Scripts\python.exe wp2gmail.py %*
