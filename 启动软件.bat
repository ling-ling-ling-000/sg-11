@echo off
chcp 65001 >nul
title Down-Bill Export Tool
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

REM ============================================================
REM  Down-Bill Export Tool - Launcher (ASCII only for safety)
REM  Uses WorkBuddy managed Python to avoid WindowsApps stub
REM ============================================================

set PYTHON_EXE=C:/Users/Administrator/.workbuddy/binaries/python/versions/3.13.12/python.exe
if exist "%PYTHON_EXE%" goto :python_ok

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found. Please install Python 3.9+.
    pause
    exit /b 1
)
set PYTHON_EXE=python

:python_ok
echo Using Python: %PYTHON_EXE%
echo.

"%PYTHON_EXE%" -c "import playwright, openpyxl, PIL" 2>nul
if errorlevel 1 (
    echo [INFO] Dependencies missing, installing...
    "%PYTHON_EXE%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Dependency install failed. Run manually:
        echo   %PYTHON_EXE% -m pip install -r requirements.txt
        pause
        exit /b 1
    )
    echo [OK] Dependencies installed.
)

echo [START] Launching...
"%PYTHON_EXE%" main.py
echo.
echo [DONE] Program exited. Press any key to close...
pause >nul
