@echo off
setlocal EnableExtensions
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "PY=%ROOT%\runtime\python\python.exe"
if not exist "%PY%" exit /b 1
set "LOG_DIR=%ROOT%\data\logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
cd /d "%ROOT%\backend"
if errorlevel 1 exit /b 1
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --log-level warning >> "%LOG_DIR%\platform.out.log" 2>&1
