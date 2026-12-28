@echo off
setlocal EnableExtensions
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%\backend"
echo CFD Platform - http://127.0.0.1:8010/#/index
"%ROOT%\runtime\python\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8010
