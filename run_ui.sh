#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$ROOT/venv/Scripts/python.exe"

if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--cpu-only" && "$1" != "--whisper-gpu" && "$1" != "--split-gpu" && "$1" != "--auto-gpu" ) ]]; then
  printf 'Uso: %s [--cpu-only|--whisper-gpu|--split-gpu|--auto-gpu]\n' "$0" >&2
  exit 2
fi

if [[ ! -x "$PYTHON" ]]; then
  printf 'No encuentro el Python del entorno virtual: %s\n' "$PYTHON" >&2
  printf 'Comprueba que exista venv/Scripts/python.exe en la carpeta del proyecto.\n' >&2
  exit 1
fi

export VF_CPU_ONLY=1
export VF_WHISPER_GPU=0
export VF_OLLAMA_GPU=0
export VF_NVENC_GPU=0
if [[ $# -eq 1 && "$1" == "--auto-gpu" ]]; then
  export VF_CPU_ONLY=0
  export VF_WHISPER_GPU=1
  export VF_OLLAMA_GPU=1
  export VF_NVENC_GPU=1
elif [[ $# -eq 1 && "$1" == "--split-gpu" ]]; then
  export VF_WHISPER_GPU=1
  export VF_OLLAMA_GPU=1
  export VF_NVENC_GPU=1
elif [[ $# -eq 1 && "$1" == "--whisper-gpu" ]]; then
  export VF_WHISPER_GPU=1
fi

if "$PYTHON" -c 'import socket, sys; sock = socket.socket(); result = sock.connect_ex(("127.0.0.1", 8000)); sock.close(); sys.exit(0 if result == 0 else 1)'; then
  printf 'Ya hay un servicio escuchando en 127.0.0.1:8000.\n' >&2
  printf 'Abre http://127.0.0.1:8000 o detén ese proceso antes de iniciar otro.\n' >&2
  exit 1
fi

cd "$ROOT/app"
if [[ "$VF_CPU_ONLY" == "0" ]]; then
  printf 'Iniciando modo GPU automático. Si vuelve a fallar el controlador, detén el proceso.\n'
elif [[ "$VF_OLLAMA_GPU" == "1" ]]; then
  printf 'Iniciando Whisper, Ollama y NVENC en etapas GPU protegidas; YOLO seguirá en CPU.\n'
elif [[ "$VF_WHISPER_GPU" == "1" ]]; then
  printf 'Iniciando Whisper en GPU con protección; Ollama y render seguirán en CPU.\n'
else
  printf 'Iniciando ViralClip en modo CPU-only seguro...\n'
fi
printf 'Cuando Uvicorn indique que está listo, abre http://127.0.0.1:8000\n'
exec "$PYTHON" -m uvicorn api:app --host 127.0.0.1 --port 8000
