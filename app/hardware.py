import os
import subprocess


GPU_MAX_TEMP_C = 80
GPU_MIN_FREE_MEMORY_MB = 1400
GPU_MAX_UTILIZATION = 92
GPU_CPU_ONLY = os.environ.get("VF_CPU_ONLY", "1").strip().lower() not in {"0", "false", "no", "off"}
WHISPER_GPU_ENABLED = os.environ.get("VF_WHISPER_GPU", "0").strip().lower() in {"1", "true", "yes", "on"}
OLLAMA_GPU_ENABLED = os.environ.get("VF_OLLAMA_GPU", "0").strip().lower() in {"1", "true", "yes", "on"}
NVENC_GPU_ENABLED = os.environ.get("VF_NVENC_GPU", "0").strip().lower() in {"1", "true", "yes", "on"}
OLLAMA_GPU_LAYERS = 22
OLLAMA_GPU_MIN_FREE_MEMORY_MB = 6500
NVENC_GPU_MIN_FREE_MEMORY_MB = 4500
GPU_RUNTIME_MIN_FREE_MEMORY_MB = 1500
NVENC_RUNTIME_MIN_FREE_MEMORY_MB = 256


def gpu_status():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True,
        )
        temp, used, total, utilization = map(float, result.stdout.strip().split(","))
        return {"temperature": temp, "free_memory": total - used, "utilization": utilization}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def telemetry_is_safe(status, min_free_memory_mb=GPU_MIN_FREE_MEMORY_MB, check_utilization=True):
    return bool(status and status["temperature"] < GPU_MAX_TEMP_C
                and status["free_memory"] >= min_free_memory_mb
                and (not check_utilization or status["utilization"] < GPU_MAX_UTILIZATION))


def gpu_status_is_safe(status, min_free_memory_mb=GPU_MIN_FREE_MEMORY_MB):
    return bool(not GPU_CPU_ONLY and telemetry_is_safe(status, min_free_memory_mb))


def whisper_gpu_status_is_safe(status, min_free_memory_mb=GPU_MIN_FREE_MEMORY_MB):
    return bool(WHISPER_GPU_ENABLED and telemetry_is_safe(status, min_free_memory_mb))


def ollama_gpu_status_is_safe(status, min_free_memory_mb=OLLAMA_GPU_MIN_FREE_MEMORY_MB):
    return bool(OLLAMA_GPU_ENABLED and telemetry_is_safe(status, min_free_memory_mb))


def nvenc_gpu_status_is_safe(status, min_free_memory_mb=NVENC_GPU_MIN_FREE_MEMORY_MB):
    return bool(NVENC_GPU_ENABLED and telemetry_is_safe(status, min_free_memory_mb))


def nvenc_gpu_is_safe(min_free_memory_mb=NVENC_GPU_MIN_FREE_MEMORY_MB):
    return nvenc_gpu_status_is_safe(gpu_status(), min_free_memory_mb)


def nvenc_gpu_resources_are_safe(status):
    return bool(NVENC_GPU_ENABLED and status
                and status["temperature"] < GPU_MAX_TEMP_C
                and status["free_memory"] >= NVENC_RUNTIME_MIN_FREE_MEMORY_MB)


def gpu_is_safe(min_free_memory_mb=GPU_MIN_FREE_MEMORY_MB):
    return gpu_status_is_safe(gpu_status(), min_free_memory_mb)


def whisper_gpu_is_safe(min_free_memory_mb=GPU_MIN_FREE_MEMORY_MB):
    return whisper_gpu_status_is_safe(gpu_status(), min_free_memory_mb)


def ollama_gpu_is_safe(min_free_memory_mb=OLLAMA_GPU_MIN_FREE_MEMORY_MB):
    return ollama_gpu_status_is_safe(gpu_status(), min_free_memory_mb)


def ollama_gpu_resources_are_safe(status):
    return bool(OLLAMA_GPU_ENABLED and status
                and status["temperature"] < GPU_MAX_TEMP_C
                and status["free_memory"] >= GPU_RUNTIME_MIN_FREE_MEMORY_MB)


def ollama_gpu_options(use_gpu=False):
    return {"num_gpu": OLLAMA_GPU_LAYERS} if use_gpu and OLLAMA_GPU_ENABLED else {"num_gpu": 0}


def release_ollama_models(models, url):
    import requests

    tags_url = url.rsplit("/", 1)[0] + "/tags"
    try:
        response = requests.get(tags_url, timeout=2)
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"Ollama no esta disponible para liberar VRAM: {exc}")
        return False

    released = True
    for model in set(models):
        try:
            response = requests.post(
                url,
                json={"model": model, "stream": False, "keep_alive": 0, "messages": []},
                timeout=5,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            released = False
            print(f"No se pudo liberar el modelo Ollama {model}: {exc}")
    return released
