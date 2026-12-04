@echo off
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%app"
"%ROOT%venv\Scripts\python.exe" -m uvicorn api:app --host 127.0.0.1 --port 8000
