@echo off
setlocal EnableExtensions
title Stop CFD Intelligent Platform
if exist "%~dp0runtime\python\python.exe" (
  "%~dp0runtime\python\python.exe" "%~dp0scripts\launcher.py" stop %*
  ping -n 2 127.0.0.1 >nul
  exit /b %ERRORLEVEL%
)
call "%~dp0scripts\stop_all.bat" %*
exit /b %ERRORLEVEL%
