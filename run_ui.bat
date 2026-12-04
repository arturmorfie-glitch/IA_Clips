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

if not defined VF_PYTHON (
  set "VF_PYTHON=%ROOT%venv\Scripts\python.exe"
  if not exist "%ROOT%venv\Scripts\python.exe" (
    for /f "tokens=1,*" %%A in ('git -C "%ROOT%." worktree list --porcelain 2^>nul') do (
      if "%%A"=="worktree" if exist "%%B/venv/Scripts/python.exe" (
        set "VF_PYTHON=%%B/venv/Scripts/python.exe"
        if not defined VF_YOLO_MODELS if exist "%%B/app/yolo11n.pt" set "VF_YOLO_MODELS=%%B/app"
        if not defined HF_HOME if exist "%%B/Models/hf/hub" set "HF_HOME=%%B/Models/hf"
        goto python_ready
      )
    )
  )
)

:python_ready
if not exist "%VF_PYTHON%" (
  echo No se encontro el entorno virtual. Crea venv o define VF_PYTHON con la ruta a python.exe.
  exit /b 1
)

"%VF_PYTHON%" -B "%ROOT%launch_ui.py" --console
exit /b %errorlevel%
