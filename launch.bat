@echo off
setlocal
cd /d "%~dp0"
title Pelish Remote Viewer

if exist "dist\Pelish Remote Viewer.exe" (
    start "" "%~dp0dist\Pelish Remote Viewer.exe"
    exit /b 0
)

where python >nul 2>&1
if errorlevel 1 (
    echo Python 3 was not found, and the built app exe is missing.
    echo Install Python from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH", then run this file again.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating a local Python environment. This only happens once...
    python -m venv .venv
    if errorlevel 1 goto :venv_fail
    ".venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 goto :pip_fail
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py"
) else (
    ".venv\Scripts\python.exe" "%~dp0app.py"
)
exit /b 0

:venv_fail
echo.
echo Could not create the local Python environment.
pause
exit /b 1

:pip_fail
echo.
echo Could not install the required libraries. Check your internet connection and run this file again.
pause
exit /b 1
