@echo off
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%app"
"%ROOT%venv\Scripts\python.exe" pipeline.py %*
