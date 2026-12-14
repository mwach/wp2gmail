@echo off
rem Creates the virtual environment (.venv) and installs the libraries into it (Windows).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist .venv\Scripts\python.exe (
    echo Could not create .venv - install Python from python.org
    exit /b 1
)
.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
.venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
echo.
echo Done. Run the script with:  run.bat  (e.g. run.bat --dry-run)
