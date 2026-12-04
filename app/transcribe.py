
import hashlib, json, gc, os, re, site, time, torch
from importlib.metadata import version
_cuda_dll_handles = []
for p in site.getsitepackages():              # DLLs CUDA 12 para ctranslate2
    for sub in ("nvidia/cublas/bin","nvidia/cudnn/bin"):
        d = os.path.join(p, *sub.split("/"))
        if os.name == "nt" and os.path.isdir(d):
            _cuda_dll_handles.append(os.add_dll_directory(d))
            os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
from faster_whisper import WhisperModel
from config import DIRS, WHISPER_MODEL, WHISPER_REVISION
from storage import write_json
from hardware import WHISPER_GPU_ENABLED, gpu_status, telemetry_is_safe, whisper_gpu_is_safe

import subprocess, numpy as np

WHISPER_CPU_THREADS = min(12, os.cpu_count() or 12)

def load_audio(path):
    out = subprocess.run(["ffmpeg","-nostdin","-i",str(path),"-vn","-ac","1","-ar","16000","-f","f32le","-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(out, dtype=np.float32)
    if not audio.size:
        raise RuntimeError("El video no contiene una pista de audio usable.")
    peak = float(np.max(np.abs(audio)))
    rms = float(np.sqrt(np.dot(audio, audio) / audio.size))
    if peak < 0.0001 or rms < 0.00005:
        raise RuntimeError("No se detectó voz o audio audible en el vídeo.")
    return audio

def serialize_segments(segments, monitor_gpu=False):
    output = []
    last_check = time.monotonic()
    for segment in segments:
        if monitor_gpu and time.monotonic() - last_check >= 3:
            if not telemetry_is_safe(gpu_status(), check_utilization=False):
                raise RuntimeError("Whisper detuvo CUDA por el limite de seguridad de la GPU.")
            last_check = time.monotonic()
        output.append({
            "start": segment.start, "end": segment.end, "text": segment.text.strip(),
            "words": [{"w": word.word.strip(), "s": word.start, "e": word.end}
                      for word in (segment.words or [])],
        })
    return output

def transcript_path(source_id):
    settings = (1, source_id, WHISPER_MODEL, WHISPER_REVISION, version("faster-whisper"),
                "mono-16k", "vad", "word-timestamps", "beam5", "no-context")
    key = hashlib.sha256(json.dumps(settings).encode()).hexdigest()
    return DIRS["Transcripts"] / f"{key}.json"


def read_transcript(source_id, key=None):
    if key is not None and not re.fullmatch(r"[a-f0-9]{64}", key):
        return None
    path = transcript_path(source_id) if key is None else DIRS["Transcripts"] / f"{key}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(cached, dict) and isinstance(cached.get("segments"), list):
            return cached
    except (OSError, ValueError):
        pass
    return None


def transcribe(video, source_id):
    cached = read_transcript(source_id)
    if cached is not None:
        return cached
    out = transcript_path(source_id)
    audio = load_audio(video)
    use_cuda = whisper_gpu_is_safe(min_free_memory_mb=4500)
    if not use_cuda:
        if WHISPER_GPU_ENABLED:
            print(f"GPU fuera del limite de seguridad; Whisper se ejecutara en CPU ({WHISPER_CPU_THREADS} hilos).")
        else:
            print(f"GPU de Whisper desactivada; se ejecutara en CPU ({WHISPER_CPU_THREADS} hilos).")
    try:
        if use_cuda:
            print("Whisper se ejecutara en CUDA (float16).")
            m = WhisperModel(WHISPER_MODEL, revision=WHISPER_REVISION, device="cuda", compute_type="float16")
        else:
            m = WhisperModel(WHISPER_MODEL, revision=WHISPER_REVISION, device="cpu", compute_type="int8",
                             cpu_threads=WHISPER_CPU_THREADS)
        segs, info = m.transcribe(audio, vad_filter=True, word_timestamps=True,
                                  beam_size=5, condition_on_previous_text=False)
        serialized = serialize_segments(segs, monitor_gpu=use_cuda)
    except Exception as exc:
        if not use_cuda:
            raise RuntimeError(f"Whisper fallo en CPU: {exc}") from exc
        print(f"Whisper detuvo CUDA por error o limite de seguridad; reintentando en CPU: {exc}")
        if "m" in locals():
            del m
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        m = WhisperModel(WHISPER_MODEL, revision=WHISPER_REVISION, device="cpu", compute_type="int8",
                         cpu_threads=WHISPER_CPU_THREADS)
        segs, info = m.transcribe(audio, vad_filter=True, word_timestamps=True,
                                  beam_size=5, condition_on_previous_text=False)
        serialized = serialize_segments(segs)
    data = {"language": info.language, "segments": serialized}
    write_json(out, data)
    del m; gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return data