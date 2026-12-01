@echo off
cd /d C:\viralclip\app
call C:\viralclip\venv\Scripts\activate.bat
python -m uvicorn api:app --host 127.0.0.1 --port 8000