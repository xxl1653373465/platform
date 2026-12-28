@echo off
setlocal EnableExtensions
title CFD Intelligent Platform
if exist "%~dp0runtime\python\python.exe" (
  "%~dp0runtime\python\python.exe" "%~dp0scripts\launcher.py" start %*
  if errorlevel 1 pause
  exit /b %ERRORLEVEL%
)
call "%~dp0scripts\start_all.bat" %*
exit /b %ERRORLEVEL%
