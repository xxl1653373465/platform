@echo off
set ROOT=E:\气动\智能平台
cd /d "%ROOT%\platform\backend"
echo CFD Platform - http://127.0.0.1:8010/#/index
"%ROOT%\环境\03-Python运行时\runtime\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8010
