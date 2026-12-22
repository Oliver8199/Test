@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto check
py -3 -m venv .venv 2>nul || python -m venv .venv
if not exist .venv\Scripts\python.exe goto nopython
:check
.venv\Scripts\python.exe -c "import flask, openpyxl" 2>nul || .venv\Scripts\python.exe -m pip install -q -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe run.py
pause
exit /b
:nopython
echo Python was not found. Please install Python 3.10 or later from https://www.python.org/downloads/
echo Check "Add python.exe to PATH" in the installer, then run this file again.
pause
exit /b 1
:failed
echo Could not install the required packages. Please check your internet connection and try again.
pause
exit /b 1
