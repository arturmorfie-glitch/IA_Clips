
import json, gc, os, site, time, torch
for p in site.getsitepackages():              # DLLs CUDA 12 para ctranslate2
    for sub in ("nvidia/cublas/bin","nvidia/cudnn/bin"):
        d = os.path.join(p, *sub.split("/"))
        if os.path.isdir(d): os.add_dll_directory(d); os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
from faster_whisper import WhisperModel
from config import *
from hardware import WHISPER_GPU_ENABLED, whisper_gpu_is_safe

import subprocess, numpy as np

WHISPER_CPU_THREADS = min(12, os.cpu_count() or 12)

def load_audio(path):
    out = subprocess.run(["ffmpeg","-nostdin","-i",str(path),"-vn","-ac","1","-ar","16000","-f","f32le","-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(out, dtype=np.float32)
    if not audio.size:
        raise RuntimeError("El video no contiene una pista de audio usable.")
    peak = float(np.max(np.abs(audio)))
    rms = float(np.sqrt(np.mean(np.square(audio))))
    if peak < 0.0001 or rms < 0.00005:
        raise RuntimeError("No se detectó voz o audio audible en el vídeo.")
    return audio

def serialize_segments(segments, monitor_gpu=False):
    output = []
    last_check = time.monotonic()
    for segment in segments:
        if monitor_gpu and time.monotonic() - last_check >= 3:
            if not whisper_gpu_is_safe():
                raise RuntimeError("Whisper detuvo CUDA por el limite de seguridad de la GPU.")
            last_check = time.monotonic()
        output.append({
            "start": segment.start, "end": segment.end, "text": segment.text.strip(),
            "words": [{"w": word.word.strip(), "s": word.start, "e": word.end}
                      for word in (segment.words or [])],
        })
    return output

def transcribe(video, name):
    out = DIRS["Transcripts"] / f"{name}.json"
    if out.exists(): return json.loads(out.read_text(encoding="utf-8"))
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
            m = WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16")
        else:
            m = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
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
        m = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
                         cpu_threads=WHISPER_CPU_THREADS)
        segs, info = m.transcribe(audio, vad_filter=True, word_timestamps=True,
                                  beam_size=5, condition_on_previous_text=False)
        serialized = serialize_segments(segs)
    data = {"language": info.language, "segments": serialized}
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    del m; gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return data