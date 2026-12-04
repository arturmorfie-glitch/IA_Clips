import hashlib, json, logging, math, os, re, requests, tempfile
from bisect import bisect_right
from pathlib import Path

from editorial import GOALS
from config import *
from performance import MAX_LEARNING_ADJUSTMENT
from hardware import (
    gpu_status,
    ollama_gpu_options,
    ollama_gpu_resources_are_safe,
    release_ollama_models,
)

ANALYSIS_CACHE_VERSION = 2
logger = logging.getLogger(__name__)

SCHEMA = {"type":"object","properties":{"clips":{"type":"array","items":{"type":"object",
  "properties":{"start":{"type":"number"},"end":{"type":"number"},"title":{"type":"string"},
   "context_line":{"type":"string"},"self_contained":{"type":"number"},
   **{k:{"type":"number"} for k in W}},
  "required":["start","end","title","context_line","self_contained",*W]}}},"required":["clips"]}

MAX_SINGLE_SUMMARY_CHARS = 24000

PROMPT = """Eres editor de Shorts/Reels/TikTok. CONTEXTO GENERAL (si está disponible):
{summary}

De esta ventana de la transcripción intenta elegir hasta {count} clips distintos de {mn} a {mx} segundos que funcionen SOLOS para alguien que no vio el video:
- Incluyen el planteamiento (quién, qué pasó, por qué importa) Y el desenlace o la idea completa.
- Empiezan en una frase completa con un gancho en los primeros 3 s y terminan en una conclusión cerrada.
- Descarta fragmentos que dependan de algo dicho antes, charla suelta, risas o ruido.
- Busca cubrir distintos momentos de esta ventana y devuelve tantos como realmente cumplan los criterios, sin inventar contenido ni repetir momentos. Si no hay más clips autónomos, devuelve menos.
- context_line: frase de máx 80 caracteres que sitúa al espectador, basada solo en el texto.
Puntúa de 0 a 10: hook, curiosity, emotional, retention, story, conflict, pattern, action, authority, educational.
self_contained: 0 a 1 (¿se entiende sin ver el resto del video?). El tiempo end debe ser al menos start + {mn} s.
Usa SOLO tiempos que aparezcan en la transcripción. Responde solo JSON.

TRANSCRIPCIÓN:
{text}
"""

def chat(prompt, fmt=None, temp=0.2, gpu_state=None):
    gpu_options = ollama_gpu_options(bool(gpu_state and gpu_state["enabled"]))
    use_gpu = gpu_options["num_gpu"] > 0
    body = {"model": LLM_MODEL, "stream": False, "think": False, "keep_alive": "10m",
            "options": {"num_ctx": 16384, "temperature": temp, **gpu_options},
            "messages": [{"role": "user", "content": prompt}]}
    if fmt: body["format"] = fmt
    try:
        response = requests.post(OLLAMA_URL, json=body, timeout=900)
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise requests.HTTPError(str(payload["error"]), response=response)
    except requests.HTTPError as exc:
        if not use_gpu:
            raise
        print(f"Ollama GPU fallo; se libera VRAM y se reintenta en CPU: {exc}")
        gpu_state["enabled"] = False
        gpu_state["failed"] = True
        release_ollama_models((LLM_MODEL,), OLLAMA_URL)
        cpu_body = {**body, "options": {**body["options"], "num_gpu": 0}}
        response = requests.post(OLLAMA_URL, json=cpu_body, timeout=900)
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise RuntimeError(f"Ollama fallo en CPU: {payload['error']}")
        return logged_content(payload, "cpu-fallback")

    content = logged_content(payload, "gpu" if use_gpu else "cpu")
    if use_gpu and not ollama_gpu_resources_are_safe(gpu_status()):
        print("Ollama completo la peticion, pero el margen de GPU bajo; el resto del analisis seguira en CPU.")
        gpu_state["enabled"] = False
        gpu_state["failed"] = True
        release_ollama_models((LLM_MODEL,), OLLAMA_URL)
    return content

def logged_content(payload, device):
    logger.info(
        "Ollama %s: prompt_tokens=%s generated_tokens=%s load_ns=%s eval_ns=%s",
        device, payload.get("prompt_eval_count"), payload.get("eval_count"),
        payload.get("load_duration"), payload.get("eval_duration"),
    )
    return payload["message"]["content"]


def windows(segs, size=480, overlap=90):
    starts = [segment["start"] for segment in segs]
    left = right = 0
    for t in range(0, math.ceil(segs[-1]["end"]), size - overlap):
        while left < len(starts) and starts[left] < t:
            left += 1
        right = max(left, right)
        while right < len(starts) and starts[right] < t + size:
            right += 1
        yield segs[left:right]


def fmt_segs(segs):
    return "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segs)

def summarize(segs, gpu_state=None):
    parts = []
    for win in windows(segs, size=600, overlap=0):
        if win:
            r = chat("Resume en 3 o 4 frases lo que ocurre en este fragmento (quién habla, de qué, qué pasa). Solo hechos del texto.\n\n" + fmt_segs(win),
                     gpu_state=gpu_state)
            parts.append(f"[{win[0]['start']:.0f}s-{win[-1]['end']:.0f}s] {r}")
    return chat("Con estos resúmenes por fragmentos escribe un resumen global de 5 o 6 frases: tema, personas y hilo de la historia. Solo hechos.\n\n" + "\n".join(parts),
                gpu_state=gpu_state)

def summarize_once(segs, gpu_state=None):
    prompt = ("Resume en 5 o 6 frases el tema, las personas y el hilo global del vídeo. "
              "Usa solo hechos de la transcripción.\n\n" + fmt_segs(segs))
    return chat(prompt, gpu_state=gpu_state)

END = re.compile(r"[.!?…»”\"')]\s*$")

def fit(s, e, segs):
    """Ajusta a frases completas, respetando MIN_SEC y MAX_SEC."""
    n = len(segs)
    i = min(range(n), key=lambda k: abs(segs[k]["start"] - s))
    j = max(i, min(range(n), key=lambda k: abs(segs[k]["end"] - e)))
    while i > 0 and not END.search(segs[i-1]["text"]) and segs[j]["end"] - segs[i-1]["start"] <= MAX_SEC: i -= 1
    while j + 1 < n and (segs[j]["end"] - segs[i]["start"] < MIN_SEC or not END.search(segs[j]["text"])) \
            and segs[j+1]["end"] - segs[i]["start"] <= MAX_SEC: j += 1
    while segs[j]["end"] - segs[i]["start"] > MAX_SEC and j > i: j -= 1
    return max(0, segs[i]["start"] - 0.15), segs[j]["end"] + 0.35

def viral_score(c):
    base = sum(W[k] * min(max(c.get(k, 0), 0), 10) for k in W) * 10
    return base * (0.3 + 0.7 * min(max(c.get("self_contained", 0), 0), 1))


def learning_adjustment(candidate, prior):
    adjustment = 0.0
    for signal, evidence in prior.items():
        value = candidate.get(signal)
        if (
            not isinstance(evidence, dict)
            or not finite_number(value)
            or not finite_number(evidence.get("median_score"))
            or evidence.get("direction") not in (-1, 1)
            or not finite_number(evidence.get("strength"))
        ):
            continue
        strength = min(max(evidence["strength"], 0.0), 1.0)
        adjustment += (
            (value - evidence["median_score"]) / 5
            * evidence["direction"]
            * strength
        )
    return round(
        min(max(adjustment, -MAX_LEARNING_ADJUSTMENT), MAX_LEARNING_ADJUSTMENT),
        1,
    )


def choose_candidates(candidates, top_n, performance_prior=None):
    prior = performance_prior if isinstance(performance_prior, dict) else {}
    ordered = sorted((clip for clip in candidates if clip["score"] >= MIN_FALLBACK_SCORE),
                     key=lambda clip: clip["end"])
    ends = [clip["end"] for clip in ordered]
    ranks = [clip["score"] + learning_adjustment(clip, prior) for clip in ordered]
    # Maximize the number of strong clips first; use reserves for remaining slots.
    empty = ((0, 0, 0.0), ())
    table = [[empty] * (top_n + 1)]
    for i, clip in enumerate(ordered):
        predecessor = bisect_right(ends, clip["start"], hi=i)
        row = [empty]
        for limit in range(1, top_n + 1):
            (strong, count, score), chosen = table[predecessor][limit - 1]
            take = ((strong + int(clip["score"] >= MIN_SCORE), count + 1, score + ranks[i]),
                    (*chosen, i))
            skip = table[i][limit]
            row.append(take if take[0] > skip[0] else skip)
        table.append(row)
    return [ordered[i] for i in sorted(table[-1][-1][1],
                                       key=lambda i: (ordered[i]["score"] >= MIN_SCORE, ranks[i]),
                                       reverse=True)]


def analysis_cache_path(data, top_n, use_gpu=False, editorial=False, goal="balanced"):
    digest = hashlib.sha256()
    settings = {
        "version": ANALYSIS_CACHE_VERSION,
        "language": data.get("language"),
        "model": LLM_MODEL,
        "model_revision": os.environ.get("VF_OLLAMA_REVISION"),
        "ollama_gpu_options": ollama_gpu_options(use_gpu),
        "num_ctx": 16384,
        "summary_temperature": 0.2,
        "selection_temperature": 0.3,
        "top_n": top_n,
        "single_pass_short": editorial,
        "prompt": PROMPT,
        "schema": SCHEMA,
        "min_sec": MIN_SEC,
        "max_sec": MAX_SEC,
        "min_score": MIN_SCORE,
        "fallback_score": MIN_FALLBACK_SCORE,
        "min_self": MIN_SELF,
        "weights": W,
        "summary_limit": MAX_SINGLE_SUMMARY_CHARS,
        "window_size": 480,
        "window_overlap": 90,
    }
    if goal != "balanced":
        settings["creative_direction"] = GOALS[goal]
    digest.update(json.dumps(settings, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for segment in data["segments"]:
        content = json.dumps(
            [segment["start"], segment["end"], segment["text"]],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        digest.update(b"\n")
        digest.update(content.encode("utf-8"))
    return DIRS["Transcripts"] / "analysis_cache" / f"{digest.hexdigest()}.json"


def finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def valid_cached_clips(value):
    if not isinstance(value, list):
        return False
    for clip in value:
        if not isinstance(clip, dict):
            return False
        start, end, score = clip.get("start"), clip.get("end"), clip.get("score")
        if (not finite_number(start) or not finite_number(end)
                or end <= start or not finite_number(score)
                or not isinstance(clip.get("title"), str)):
            return False
    return True


def load_analysis_cache(path):
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        print(f"No se pudo leer la caché de análisis; se recalculará: {exc}")
        return None
    if not isinstance(cached, dict) or cached.get("version") != ANALYSIS_CACHE_VERSION:
        print(f"Caché de análisis inválida; se recalculará: {path.name}")
        return None
    candidates = cached.get("candidates")
    if valid_cached_clips(candidates):
        return candidates
    clips = cached.get("clips")
    if not valid_cached_clips(clips):
        print(f"Caché de análisis inválida; se recalculará: {path.name}")
        return None
    return clips


def save_analysis_cache(path, clips, candidates=None):
    temporary_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.stem}.",
                suffix=".tmp", delete=False) as temporary_file:
            temporary_path = Path(temporary_file.name)
            payload = {"version": ANALYSIS_CACHE_VERSION, "clips": clips}
            if candidates is not None:
                payload["candidates"] = candidates
            json.dump(payload, temporary_file, ensure_ascii=False, separators=(",", ":"))
        temporary_path.replace(path)
    except OSError as exc:
        print(f"No se pudo guardar la caché de análisis; el resultado sigue disponible: {exc}")
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                print(f"No se pudo limpiar el archivo temporal de caché: {cleanup_error}")


CANDIDATE_POOL_SIZE = 8


def select(data, top_n=TOP_N, use_gpu=False, performance_prior=None, diagnostics=False, goal="balanced"):
    segs = data["segments"]
    if not segs:
        raise RuntimeError("No se encontro voz transcribible. Comprueba que el video tenga una pista de audio con dialogo.")
    pool_size = CANDIDATE_POOL_SIZE if diagnostics else top_n
    cache_path = analysis_cache_path(data, pool_size, use_gpu, editorial=diagnostics, goal=goal)
    cached = load_analysis_cache(cache_path)
    if cached is not None:
        print(f"Análisis reutilizado desde caché: {cache_path.name}")
        chosen = choose_candidates(cached, top_n, performance_prior)
        return (chosen, 0) if diagnostics else chosen

    gpu_state = {"enabled": use_gpu, "failed": False}
    full_transcript = fmt_segs(segs)
    if diagnostics and segs[-1]["end"] <= 480 and len(full_transcript) <= MAX_SINGLE_SUMMARY_CHARS:
        summary = "La ventana contiene toda la transcripción."
        candidate_windows = [segs]
    else:
        candidate_windows = list(windows(segs))
        if len(full_transcript) <= MAX_SINGLE_SUMMARY_CHARS:
            summary = summarize_once(segs, gpu_state)
        else:
            summary = summarize(segs, gpu_state)
    found = []
    skipped = 0
    processed = 0
    for win in candidate_windows:
        if not win: continue
        direction = summary if goal == "balanced" else f"{summary}\nDirección editorial: {GOALS[goal]}"
        try: cands = json.loads(chat(PROMPT.format(summary=direction, count=pool_size,
                                                   mn=MIN_SEC, mx=MAX_SEC, text=fmt_segs(win)),
                                     fmt=SCHEMA, temp=0.3, gpu_state=gpu_state))["clips"]
        except Exception as ex:
            skipped += 1
            logger.warning("Ventana omitida: %s", type(ex).__name__)
            continue
        if not isinstance(cands, list):
            skipped += 1
            continue
        processed += 1
        for c in cands:
            if (not isinstance(c, dict) or not isinstance(c.get("title"), str)
                    or not all(finite_number(c.get(key)) for key in ("start", "end", "self_contained", *W))
                    or c["start"] >= c["end"]):
                continue
            c["start"], c["end"] = fit(c["start"], c["end"], segs)
            d = c["end"] - c["start"]; c["score"] = round(viral_score(c), 1)
            valid = MIN_SEC - 5 <= d <= MAX_SEC + 10 and c.get("self_contained", 0) >= MIN_SELF
            if valid and c["score"] >= MIN_FALLBACK_SCORE:
                found.append(c)
                label = "OK " if c["score"] >= MIN_SCORE else "reserva"
            else:
                label = "no "
            logger.info("Candidato %s: %.1f–%.1f s, score %.1f", label, c["start"], c["end"], c["score"])
    chosen = choose_candidates(found, top_n, performance_prior)
    if diagnostics and not processed:
        raise RuntimeError("No se pudo analizar ninguna ventana. Revisa Ollama y vuelve a intentar.")
    if not skipped and not gpu_state["failed"]:
        save_analysis_cache(cache_path, chosen, found)
    return (chosen, skipped) if diagnostics else chosen
