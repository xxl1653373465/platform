@echo off
setlocal EnableExtensions
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
set "PY="
for /d %%D in ("%ROOT%\*") do (
  for /d %%E in ("%%D\03-*") do (
    if exist "%%E\runtime\python.exe" set "PY=%%E\runtime\python.exe"
  )
)
set "LOG=%ROOT%\data\logs\platform.out.log"
if not defined PY exit /b 1
if not exist "%ROOT%\data\logs" mkdir "%ROOT%\data\logs" >nul 2>&1
cd /d "%ROOT%\platform\backend"
if errorlevel 1 exit /b 1
echo [%DATE% %TIME%] starting backend >> "%LOG%"
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --log-level warning >> "%LOG%" 2>&1
echo [%DATE% %TIME%] backend exited with code %ERRORLEVEL% >> "%LOG%"
