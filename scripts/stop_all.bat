@echo off
setlocal EnableExtensions
title CFD Platform Stopper
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if exist "%ROOT%\runtime\python\python.exe" (
  "%ROOT%\runtime\python\python.exe" "%ROOT%\scripts\launcher.py" stop %*
  exit /b %ERRORLEVEL%
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$conns = Get-NetTCPConnection -LocalPort 8010,5656 -State Listen -ErrorAction SilentlyContinue; foreach ($c in $conns) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"
exit /b 0
