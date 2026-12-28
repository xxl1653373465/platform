@echo off
setlocal EnableExtensions
title CFD Platform Launcher
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "PY="
if exist "%ROOT%\runtime\python\python.exe" set "PY=%ROOT%\runtime\python\python.exe"
if not defined PY (
  for /d %%D in ("%ROOT%\..\*") do (
    for /d %%E in ("%%D\03-*") do (
      if exist "%%E\runtime\python.exe" set "PY=%%E\runtime\python.exe"
    )
  )
)
if not defined PY (
  echo [ERROR] Bundled Python runtime not found: %ROOT%\runtime\python\python.exe
  pause
  exit /b 1
)
"%PY%" "%ROOT%\scripts\launcher.py" start %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%
