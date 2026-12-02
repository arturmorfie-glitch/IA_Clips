import sys, json, shutil, time, re, math, uuid
from pathlib import Path
from config import *
from hardware import OLLAMA_GPU_ENABLED, ollama_gpu_is_safe, release_ollama_models
from transcribe import transcribe
from analyze import select
from subs import make_ass
from edit import cut, render_vertical
from publish import metadata, thumbnail

def process(video, progress=None, max_clips=TOP_N, quality="ultra", performance_prior=None):
    def update(message):
        if progress:
            progress(message)
    t0 = time.perf_counter()
    video = Path(video); name = re.sub(r"[^\w\-]+", "_", video.stem)
    source_filename = video.name
    work = DIRS["Processing"] / name; work.mkdir(parents=True, exist_ok=True)
    src = work / video.name
    if video.parent != work: shutil.move(str(video), src)
    update("Liberando VRAM de modelos IA")
    release_ollama_models((LLM_MODEL, META_MODEL), OLLAMA_URL)
    update("Extrayendo audio y transcribiendo")
    stage_start = time.perf_counter()
    data = transcribe(src, name)
    stage_seconds = {"transcription": round(time.perf_counter() - stage_start, 1)}
    update(f"Transcripción lista · {stage_seconds['transcription']:.0f} s")
    if not data.get("segments"):
        raise RuntimeError("No se encontro voz transcribible. El video podria estar sin audio, en otro idioma no detectado o contener solo musica/ruido.")
    words = [w for s in data["segments"] for w in s["words"]]
    use_ollama_gpu = ollama_gpu_is_safe()
    if OLLAMA_GPU_ENABLED and use_ollama_gpu:
        update("Analizando fragmentos virales con Ollama en GPU")
    elif OLLAMA_GPU_ENABLED:
        update("VRAM fuera del margen seguro; análisis en CPU")
    else:
        update("Analizando fragmentos virales")
    stage_start = time.perf_counter()
    try:
        clips = select(
            data,
            top_n=max_clips,
            use_gpu=use_ollama_gpu,
            performance_prior=performance_prior,
        )
    finally:
        release_ollama_models((LLM_MODEL,), OLLAMA_URL)
    stage_seconds["analysis"] = round(time.perf_counter() - stage_start, 1)
    selection_note = None
    if len(clips) < max_clips:
        selection_note = (
            f"Se encontraron {len(clips)} de {max_clips} clips solicitados. "
            "La transcripción no ofreció más fragmentos distintos con voz y contexto suficientes."
        )
    out_dir = DIRS["Exports"] / name; out_dir.mkdir(parents=True, exist_ok=True)
    rendered = []
    stage_start = time.perf_counter()
    for i, c in enumerate(clips, 1):
        update(f"Recortando y renderizando clip {i}/{len(clips)}")
        clip_dir = out_dir / f"Clip_{i:02d}"
        clip_dir.mkdir(parents=True, exist_ok=True)
        raw = work / f"c{i}.mp4"; ass = work / f"c{i}.ass"
        final = clip_dir / f"{name}_clip{i:02d}.mp4"
        cut(src, c["start"], c["end"], raw)
        make_ass(words, c["start"], c["end"], ass)
        render_vertical(raw, ass.name, final, cwd=str(work))
        txt = " ".join(w["w"] for w in words if c["start"] <= w["s"] <= c["end"])
        rendered.append((c, final, txt))
    stage_seconds["rendering"] = round(time.perf_counter() - stage_start, 1)

    report = []
    stage_start = time.perf_counter()
    try:
        for i, (c, final, txt) in enumerate(rendered, 1):
            update(f"Generando metadatos del clip {i}/{len(rendered)}")
            relative_file = final.relative_to(out_dir).as_posix()
            signals = {
                key: min(10.0, max(0.0, float(c[key]))) for key in W
                if type(c.get(key)) in (int, float)
                and math.isfinite(c[key])
            }
            meta = metadata(txt, {"file": relative_file, "start": c["start"], "end": c["end"],
                                  "score": c["score"], "context": c.get("context_line", ""),
                                  "clip_id": uuid.uuid4().hex, "signals": signals},
                            c.get("title", ""))
            thumbnail(final, 1.0, final.with_suffix(".jpg"))
            final.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            report.append(meta)
    finally:
        stage_seconds["metadata"] = round(time.perf_counter() - stage_start, 1)
        release_ollama_models((META_MODEL,), OLLAMA_URL)
    shutil.move(str(src), DIRS["Archive"] / video.name)
    stage_seconds["total"] = round(time.perf_counter() - t0, 1)
    summary = {"video": name, "source_filename": source_filename, "clips": len(report),
               "requested_clips": max_clips, "selection_note": selection_note,
               "seconds": round(stage_seconds["total"]), "stage_seconds": stage_seconds, "items": report}
    print("TIEMPOS:", json.dumps(stage_seconds, ensure_ascii=False))
    (out_dir / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary

if __name__ == "__main__":
    print(json.dumps(process(sys.argv[1]), ensure_ascii=False, indent=2)[:2000])