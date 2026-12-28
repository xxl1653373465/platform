@echo off
setlocal EnableExtensions
title CFD Platform - Portable Packager
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
for %%I in ("%ROOT%\..") do set "PARENT=%%~fI"
set "OUT=%PARENT%\cfd-platform-release"
set "PY=%ROOT%\runtime\python\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled Python runtime not found: %PY%
  pause
  exit /b 1
)
echo [INFO] Source : %ROOT%
echo [INFO] Output : %OUT%
"%PY%" "%ROOT%\scripts\pack_for_intranet.py" --out "%OUT%" --mode full %*
if errorlevel 1 (
  echo [ERROR] Packaging failed.
  pause
  exit /b 1
)
echo [OK] Package ready: %OUT%
exit /b 0
