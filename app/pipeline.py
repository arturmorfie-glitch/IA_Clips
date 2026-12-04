"""Analysis and rendering share durable, content-addressed inputs."""
import json
import logging
import math
import re
import sys
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

from analyze import select
from config import DIRS, LLM_MODEL, META_MODEL, OLLAMA_URL, TOP_N, W
from edit import render_vertical
from editorial import review_variants
from hardware import ollama_gpu_is_safe, release_ollama_models
from publish import metadata, thumbnail
from storage import file_digest, write_json
from subs import make_ass
from transcribe import read_transcript, transcribe, transcript_path

logger = logging.getLogger(__name__)


def analyze_source(video, max_clips=TOP_N, progress=print, performance_prior=None, goal="balanced"):
    started = time.perf_counter()
    source_id = file_digest(video)
    if callable(performance_prior):
        performance_prior = performance_prior(source_id)
    progress("Extrayendo audio y transcribiendo")
    stage_start = time.perf_counter()
    data = read_transcript(source_id)
    if data is None:
        release_ollama_models((LLM_MODEL, META_MODEL), OLLAMA_URL)
        data = transcribe(video, source_id)
    times = {"transcription": round(time.perf_counter() - stage_start, 1)}
    if not data.get("segments"):
        raise RuntimeError("No se encontró voz transcribible en el vídeo.")

    progress("Buscando candidatos · Ollama")
    stage_start = time.perf_counter()
    try:
        clips, skipped = select(data, top_n=max_clips, use_gpu=ollama_gpu_is_safe(),
                                performance_prior=performance_prior, diagnostics=True, goal=goal)
    finally:
        release_ollama_models((LLM_MODEL,), OLLAMA_URL)
    times["analysis"] = round(time.perf_counter() - stage_start, 1)
    times["total"] = round(time.perf_counter() - started, 1)
    notes = []
    if skipped:
        notes.append(f"Análisis parcial: fallaron {skipped} ventanas.")
    if len(clips) < max_clips:
        notes.append(f"Se encontraron {len(clips)} de {max_clips} candidatos solicitados.")
    words = [word for segment in data["segments"] for word in segment["words"]]
    for clip in clips:
        clip["candidate_id"] = uuid.uuid4().hex
        clip["variants"] = review_variants(clip, data["segments"], words)
    return {
        "source_id": source_id, "transcript_key": transcript_path(source_id).stem, "candidates": clips, "clips": 0, "requested_clips": max_clips,
        "selection_note": " ".join(notes) or None, "stage_seconds": times,
        "speech_end": data["segments"][-1]["end"], "goal": goal,
    }


def render_revision(video, run_id, analysis, clips, progress=print, quality="ultra"):
    started = time.perf_counter()
    video = Path(video)
    name = re.sub(r"[^\w-]+", "_", video.stem)[:100] or "video"
    revision = f"{name}-{run_id}"
    destination = DIRS["Exports"] / revision
    if (destination / "report.json").is_file():
        return json.loads((destination / "report.json").read_text(encoding="utf-8"))
    if file_digest(video) != analysis["source_id"]:
        raise RuntimeError("El vídeo original cambió desde el análisis. Vuelve a analizarlo.")
    stage = DIRS["Exports"] / ".staging" / revision
    stage.mkdir(parents=True, exist_ok=True)
    work = DIRS["Processing"] / run_id
    work.mkdir(parents=True, exist_ok=True)
    transcript_key = analysis.get("transcript_key")
    if transcript_key is None:  # In-flight jobs from early builds have no bound transcript.
        data = transcribe(video, analysis["source_id"])
    else:
        data = read_transcript(analysis["source_id"], transcript_key)
        if data is None:
            raise RuntimeError("La transcripción revisada no está disponible. No se han sustituido tus clips.")
    words = [word for segment in data["segments"] for word in segment["words"]]
    times = dict(analysis["stage_seconds"])
    times.update(rendering=0.0, metadata=0.0)
    report = []
    try:
        outputs = [(i, clip, orientation) for i, clip in enumerate(clips, 1)
                   for orientation in (("vertical", "horizontal") if clip.get("orientation") == "both"
                                       else (clip.get("orientation", "vertical"),))]
        shared_metadata = {}
        for i, clip, orientation in outputs:
            label = "vertical" if orientation == "vertical" else "horizontal"
            progress(f"Exportando clip {i}/{len(clips)} · {label}")
            clip_dir = stage / f"Clip_{i:02d}"
            clip_dir.mkdir(exist_ok=True)
            suffix = "_horizontal" if orientation == "horizontal" else ""
            final = clip_dir / f"{name}_clip{i:02d}{suffix}.mp4"
            checkpoint = final.with_suffix(".json")
            if final.is_file() and checkpoint.is_file():
                saved = json.loads(checkpoint.read_text(encoding="utf-8"))
                report.append(saved)
                shared_metadata[i] = {key: saved[key] for key in ("title", "description", "hashtags", "thumb_text") if key in saved}
                for key, elapsed in saved.get("stage_seconds", {}).items():
                    times[key] += elapsed
                continue

            begin = time.perf_counter()
            ass = work / "captions.ass"
            partial = final.with_suffix(".partial.mp4")
            start, end = clip["start"], clip["end"]
            make_ass(words, start, end, ass, replacement=clip.get("captions"), orientation=orientation)
            elapsed_render = 0.0
            if not final.is_file():
                render_vertical(video, start, end, ass.name, partial, cwd=work, quality=quality,
                                framing=clip.get("framing", "auto"), orientation=orientation)
                if not partial.stat().st_size:
                    raise RuntimeError("FFmpeg generó un archivo vacío.")
                partial.replace(final)
                elapsed_render = round(time.perf_counter() - begin, 2)
            ass.unlink(missing_ok=True)

            begin = time.perf_counter()
            title = clip.get("title") or f"Clip {i:02d}"
            info = {
                "file": final.relative_to(stage).as_posix(), "start": start, "end": end,
                "score": clip["score"], "context": clip.get("context_line", ""),
                "clip_id": uuid.uuid5(uuid.NAMESPACE_URL, f"viralclip:{run_id}:{i}{suffix}").hex,
                "title": title, "description": "", "hashtags": [], "quality": quality, "orientation": orientation,
                "signals": {key: clip[key] for key in W if type(clip.get(key)) in (int, float)
                            and math.isfinite(clip[key])},
            }
            txt = clip.get("captions") or " ".join(word["w"] for word in words if start <= word["s"] <= end)
            try:
                if i in shared_metadata:
                    info.update(shared_metadata[i])
                else:
                    info = metadata(txt, info, title)
            except (ValueError, TypeError, KeyError, OSError) as exc:
                logger.warning("Metadatos no disponibles para %s: %s", run_id, type(exc).__name__)
            if clip.get("title_edited"):
                info["title"] = title
            shared_metadata[i] = {key: info[key] for key in ("title", "description", "hashtags", "thumb_text") if key in info}
            partial_thumbnail = final.with_suffix(".partial.jpg")
            try:
                thumbnail(final, 1.0, partial_thumbnail)
                partial_thumbnail.replace(final.with_suffix(".jpg"))
            except Exception as exc:
                logger.warning("Miniatura no disponible para %s: %s", run_id, type(exc).__name__)
            finally:
                partial_thumbnail.unlink(missing_ok=True)
            elapsed_meta = round(time.perf_counter() - begin, 2)
            info["stage_seconds"] = {"rendering": elapsed_render, "metadata": elapsed_meta}
            times["rendering"] += elapsed_render
            times["metadata"] += elapsed_meta
            write_json(checkpoint, info)
            report.append(info)
    finally:
        release_ollama_models((META_MODEL,), OLLAMA_URL)

    times["total"] = round(times["total"] + time.perf_counter() - started, 1)
    summary = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "video": revision, "source_id": analysis["source_id"], "source_filename": video.name,
        "clips": len(clips), "exports": len(report), "requested_clips": analysis["requested_clips"],
        "selection_note": analysis["selection_note"], "quality": quality,
        "seconds": round(times["total"]), "stage_seconds": times, "items": report,
    }
    write_json(stage / "report.json", summary)
    stage.rename(destination)
    for artifact in ("captions.ass", "camera.txt", "ffmpeg_render.log"):
        try:
            (work / artifact).unlink(missing_ok=True)
        except OSError:
            logger.warning("No se pudo limpiar el temporal %s", artifact)
    try:
        work.rmdir()
    except OSError:
        pass
    return summary


def process(video, progress=None, max_clips=TOP_N, quality="ultra", performance_prior=None):
    update = progress or print
    analysis = analyze_source(video, max_clips, update, performance_prior)
    return render_revision(video, uuid.uuid4().hex[:12], analysis, analysis["candidates"], update, quality)


if __name__ == "__main__":
    print(json.dumps(process(sys.argv[1]), ensure_ascii=False, indent=2)[:2000])
