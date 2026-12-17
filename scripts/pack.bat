@echo off
setlocal EnableExtensions
title CFD Platform - Intranet Pack
rem ============================================================
rem  Double-click to build the intranet delivery package.
rem  Output: <project parent>\neiwang-jiaofu\zhinengpingtai-v3
rem  (ASCII folder name on purpose: avoid CJK encoding issues in
rem   batch files. Rename the folder freely after packing.)
rem
rem  Optional args are passed through to pack_for_intranet.py:
rem    pack.bat --dry-run          list sizes only, write nothing
rem    pack.bat --mode mini        smallest demo package
rem    pack.bat --gridstar         also copy GridStar engine (+3GB)
rem    pack.bat --target-root D:\znpt --gs-root D:\GS_Full
rem                                rewrite absolute paths in the
rem                                delivered DB for the target PC
rem    pack.bat --force            overwrite an existing package
rem ============================================================
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
for %%I in ("%ROOT%\..") do set "PARENT=%%~fI"
set "OUT=%PARENT%\neiwang-jiaofu\zhinengpingtai-v3"

set "PY="
for /d %%D in ("%ROOT%\*") do (
  for /d %%E in ("%%D\03-*") do (
    if exist "%%E\runtime\python.exe" set "PY=%%E\runtime\python.exe"
  )
)
if not defined PY goto nopy
if not exist "%ROOT%\platform\scripts\pack_for_intranet.py" goto noscript

echo [INFO] Source : %ROOT%  (read-only)
echo [INFO] Output : %OUT%
echo [INFO] Packing... first run copies about 2 GB, please wait.
echo.
"%PY%" "%ROOT%\platform\scripts\pack_for_intranet.py" --out "%OUT%" --mode full --no-screenshots %*
if errorlevel 1 goto fail

echo.
echo [OK] Package ready: %OUT%
echo [OK] Read "luodi-shuoming.md" inside the package for setup steps.
echo.
echo Next: run the verifier (optional but recommended)
echo   "%PY%" "%ROOT%\platform\tests\pack_verify.py" --pkg "%OUT%"
echo.
pause
exit /b 0

:nopy
echo [ERROR] Python runtime not found under: %ROOT%
echo [ERROR] Expected a folder like 03-...\runtime\python.exe.
pause
exit /b 1

:noscript
echo [ERROR] Missing pack_for_intranet.py in platform\scripts.
pause
exit /b 1

:fail
echo.
echo [ERROR] Packing failed. See messages above.
pause
exit /b 1