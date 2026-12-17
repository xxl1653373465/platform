@echo off
setlocal EnableExtensions
title CFD Platform Launcher
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
set "PY="
for /d %%D in ("%ROOT%\*") do (
  for /d %%E in ("%%D\03-*") do (
    if exist "%%E\runtime\python.exe" set "PY=%%E\runtime\python.exe"
  )
)
set "BACKEND=%ROOT%\platform\backend"
set "LOG=%ROOT%\data\logs\platform.out.log"
set "URL=http://127.0.0.1:8010/#/index"
if not exist "%BACKEND%\app\main.py" goto bad
if not defined PY goto nopy
if not exist "%ROOT%\data\logs" mkdir "%ROOT%\data\logs" >nul 2>&1
set "MILVUS="
for /d %%D in ("%ROOT%\*") do (
  for /d %%E in ("%%D\02-*") do (
    if exist "%%E\milvus_lite.db" set "MILVUS=%%E"
  )
)
if defined MILVUS if not exist "C:\CfdMilvusEnv" mklink /J "C:\CfdMilvusEnv" "%MILVUS%" >nul 2>&1
"%PY%" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8010/api/v1/health',timeout=2)" >nul 2>&1
if not errorlevel 1 goto running
set "PORT_PID="
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8010" ^| findstr "LISTENING"') do set "PORT_PID=%%P"
if defined PORT_PID goto busy
echo [INFO] Starting CFD Platform... (cold start may take up to ~90s, each dot = 1s)
start "CFD Platform API" /min "%ROOT%\platform\scripts\run_backend.bat"
for /L %%i in (1,1,90) do (
  "%PY%" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8010/api/v1/health',timeout=2)" >nul 2>&1
  if not errorlevel 1 goto ok
  <nul set /p "=."
  ping -n 2 127.0.0.1 >nul
)
echo.
goto fail
:ok
echo [OK] CFD Platform is running: %URL%
start "" "%URL%"
ping -n 4 127.0.0.1 >nul
exit /b 0
:running
echo [OK] CFD Platform is already running: %URL%
start "" "%URL%"
ping -n 3 127.0.0.1 >nul
exit /b 0
:busy
echo [ERROR] Port 8010 is in use by PID %PORT_PID%, but health check failed.
echo [ERROR] Stop that process, then run this file again.
pause
exit /b 1
:fail
echo [ERROR] Backend failed to start in ~90s. Log: %LOG%
powershell -NoProfile -Command "if (Test-Path -LiteralPath '%LOG%') { Get-Content -LiteralPath '%LOG%' -Tail 20 }"
pause
exit /b 1
:nopy
echo [ERROR] Python runtime not found under: %ROOT%
echo [ERROR] Expected a folder like 03-...\runtime\python.exe.
pause
exit /b 1
:bad
echo [ERROR] Backend not found: %BACKEND%\app\main.py
pause
exit /b 1
