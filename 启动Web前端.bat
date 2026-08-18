@echo off
chcp 65001 >nul
title Down-Bill Export Tool - Web
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

REM Down-Bill Export Tool Web Launcher

set PYTHON_EXE=C:/Users/Administrator/.workbuddy/binaries/python/versions/3.13.12/python.exe
if exist "%PYTHON_EXE%" goto :python_ok

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found.
    pause
    exit /b 1
)
set PYTHON_EXE=python

:python_ok
"%PYTHON_EXE%" -c "import flask" 2>nul
if errorlevel 1 (
    echo [INFO] Installing flask...
    "%PYTHON_EXE%" -m pip install flask
)

echo [START] Web server starting at http://127.0.0.1:8005
"%PYTHON_EXE%" server_app.py
pause >nul
