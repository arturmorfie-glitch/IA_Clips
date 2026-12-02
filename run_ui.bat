@echo off
setlocal
set "ROOT=%~dp0"
set "VF_CPU_ONLY=1"
set "VF_WHISPER_GPU=0"
set "VF_OLLAMA_GPU=0"
set "VF_NVENC_GPU=0"
if /I "%~1"=="--auto-gpu" (
  set "VF_CPU_ONLY=0"
  set "VF_WHISPER_GPU=1"
  set "VF_OLLAMA_GPU=1"
  set "VF_NVENC_GPU=1"
) else if /I "%~1"=="--split-gpu" (
  set "VF_WHISPER_GPU=1"
  set "VF_OLLAMA_GPU=1"
  set "VF_NVENC_GPU=1"
) else if /I "%~1"=="--whisper-gpu" (
  set "VF_WHISPER_GPU=1"
) else if "%~1"=="" (
  set "VF_CPU_ONLY=1"
) else if /I not "%~1"=="--cpu-only" (
  echo Uso: run_ui.bat [--cpu-only^|--whisper-gpu^|--split-gpu^|--auto-gpu]
  exit /b 2
)

"%ROOT%venv\Scripts\python.exe" -c "import socket,sys;s=socket.socket();r=s.connect_ex(('127.0.0.1',8000));s.close();sys.exit(0 if r==0 else 1)"
if not errorlevel 1 (
  echo Ya hay un servicio escuchando en 127.0.0.1:8000.
  echo Abre http://127.0.0.1:8000 o detén ese proceso antes de iniciar otro.
  exit /b 1
)

cd /d "%ROOT%app"
if "%VF_CPU_ONLY%"=="0" (
  echo Iniciando modo GPU automatico. Si vuelve a fallar el controlador, deten el proceso.
) else if "%VF_OLLAMA_GPU%"=="1" (
  echo Iniciando Whisper, Ollama y NVENC en etapas GPU protegidas; YOLO seguira en CPU.
) else if "%VF_WHISPER_GPU%"=="1" (
  echo Iniciando Whisper en GPU con proteccion; Ollama y render seguiran en CPU.
) else (
  echo Iniciando ViralClip en modo CPU-only seguro...
)
start "" http://127.0.0.1:8000
"%ROOT%venv\Scripts\python.exe" -m uvicorn api:app --host 127.0.0.1 --port 8000
endlocal
