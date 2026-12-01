import os
from pathlib import Path
ROOT = Path(os.environ.get("VF_ROOT", r"C:\viralclip"))
DIRS = {n: ROOT / n for n in ["Incoming","Processing","Transcripts","Clips","Subtitles","Exports","Published","Archive","Logs"]}
for directory in DIRS.values():
    directory.mkdir(parents=True, exist_ok=True)
WHISPER_MODEL = os.environ.get("VF_WHISPER_MODEL", "large-v3-turbo")
LLM_MODEL = "qwen3:8b"
META_MODEL = "qwen2.5:7b-instruct"
OLLAMA_URL = "http://localhost:11434/api/chat"
MIN_SEC, MAX_SEC = 30, 75
TOP_N = 5
MIN_SCORE = 60      # descarta clips mediocres: calidad antes que cantidad
MIN_FALLBACK_SCORE = 45
MIN_SELF = 0.7      # mínimo de "se entiende sin ver el resto" (0 a 1)
W = dict(hook=.18, curiosity=.14, emotional=.12, retention=.10, story=.10,
         conflict=.09, pattern=.08, action=.08, authority=.06, educational=.05)