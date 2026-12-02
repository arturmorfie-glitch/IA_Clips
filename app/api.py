import csv
import hashlib
import io
import json
import math
import re
import shutil
import sqlite3
import threading
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import quote

import requests
import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ValidationError

from config import DIRS, TOP_N
from performance import (
    MAX_CSV_BYTES,
    MAX_CSV_ROWS,
    PerformanceCsvError,
    SIGNAL_LABELS,
    parse_performance_csv,
    performance_learning_prior,
    performance_summary,
)
from hardware import (
    GPU_CPU_ONLY,
    NVENC_GPU_ENABLED,
    OLLAMA_GPU_ENABLED,
    WHISPER_GPU_ENABLED,
    gpu_status,
    gpu_status_is_safe,
    nvenc_gpu_status_is_safe,
    ollama_gpu_status_is_safe,
    whisper_gpu_status_is_safe,
)
from pipeline import process

ROOT = DIRS["Exports"].parent
DB = ROOT / "Logs" / "viralclip.db"
DB.parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="ViralClip Studio", version="2.0")
queue: list[tuple[str, str]] = []
queue_lock = threading.Lock()
worker_running = False


def now():
    return datetime.now().isoformat(timespec="seconds")


def db():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, filename TEXT, status TEXT, progress TEXT,
            result TEXT, error TEXT, source_path TEXT, clip_count INTEGER,
            quality TEXT, created_at TEXT, updated_at TEXT
        )""")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "source_path" not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN source_path TEXT")
        if "clip_count" not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN clip_count INTEGER")
        if "quality" not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN quality TEXT")
        conn.execute("""CREATE TABLE IF NOT EXISTS clip_performance (
            project TEXT NOT NULL,
            clip_file TEXT NOT NULL,
            clip_id TEXT NOT NULL,
            platform TEXT NOT NULL CHECK(platform IN
                ('tiktok', 'instagram_reels', 'youtube_shorts', 'other')),
            measured_on TEXT NOT NULL,
            views INTEGER NOT NULL CHECK(views >= 0),
            likes INTEGER NOT NULL CHECK(likes >= 0),
            comments INTEGER NOT NULL CHECK(comments >= 0),
            shares INTEGER NOT NULL CHECK(shares >= 0),
            saves INTEGER NOT NULL CHECK(saves >= 0),
            average_watch_seconds REAL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (project, clip_file, clip_id, platform)
        )""")
        conn.execute("""UPDATE jobs
                        SET status='error',
                            progress='Proceso interrumpido por reinicio del servidor',
                            error='El servidor se reinicio antes de terminar este trabajo.',
                            updated_at=?
                        WHERE status IN ('running','queued')""", (now(),))


init_db()


def save_job(jid, **changes):
    changes["updated_at"] = now()
    columns = ", ".join(f"{key} = ?" for key in changes)
    values = [json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value for value in changes.values()]
    with db() as conn:
        conn.execute(f"UPDATE jobs SET {columns} WHERE id = ?", [*values, jid])


def job_dict(row):
    if row is None:
        return None
    item = dict(row)
    def clean_text(value):
        if not isinstance(value, str):
            return value
        if "\ufffd" in value:
            value = value.replace("\ufffd", "")
        if "Ã" in value or "Â" in value:
            try:
                value = value.encode("latin1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        return value

    def clean_nested(value):
        if isinstance(value, dict):
            return {clean_text(key): clean_nested(child) for key, child in value.items()}
        if isinstance(value, list):
            return [clean_nested(child) for child in value]
        return clean_text(value)

    for key in ("progress", "result", "error"):
        if item[key]:
            try:
                item[key] = clean_nested(json.loads(item[key]))
            except json.JSONDecodeError:
                item[key] = clean_text(item[key])
    result = item.get("result")
    requested = item.get("clip_count")
    if item.get("status") == "done" and isinstance(result, dict) and requested:
        actual = result.get("clips")
        if isinstance(actual, int):
            result.setdefault("requested_clips", requested)
            if actual < requested:
                result.setdefault(
                    "selection_note",
                    f"Se generaron {actual} de {requested} clips. Los demás candidatos no superaron los filtros de duración, contexto o calidad.",
                )
    return item


def worker():
    global worker_running
    while True:
        with queue_lock:
            if not queue:
                worker_running = False
                return
            jid, path = queue.pop(0)
            worker_running = True
        save_job(jid, status="running", progress="Preparando transcripción")
        try:
            with db() as conn:
                row = conn.execute("SELECT clip_count, quality FROM jobs WHERE id=?", (jid,)).fetchone()
            clip_count = (row["clip_count"] or TOP_N) if row else TOP_N
            quality = (row["quality"] or "ultra") if row else "ultra"
            project = re.sub(r"[^\w\-]+", "_", Path(path).stem)
            try:
                learning_prior = performance_learning_prior(
                    current_performance_records(exclude_project=project)
                )
            except (OSError, sqlite3.Error, json.JSONDecodeError) as exc:
                print(f"No se pudo cargar ViralLoop; se usará la selección base: {exc}")
                learning_prior = {}
            result = process(path, progress=lambda message: save_job(jid, progress=message),
                             max_clips=int(clip_count), quality=quality,
                             performance_prior=learning_prior)
            with db() as conn:
                conn.execute("DELETE FROM clip_performance WHERE project = ?", (result["video"],))
            save_job(jid, status="done", progress="Completado", result=result)
        except Exception as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            save_job(jid, status="error", progress=detail,
                     error=traceback.format_exc()[-4000:])


def enqueue(jid, path, clip_count=TOP_N, quality="ultra"):
    global worker_running
    with db() as conn:
        conn.execute("""INSERT INTO jobs
        (id, filename, status, progress, result, error, source_path, clip_count, quality, created_at, updated_at)
        VALUES (?, ?, 'queued', 'En cola', NULL, NULL, ?, ?, ?, ?, ?)""",
        (jid, Path(path).name, str(path), clip_count, quality, now(), now()))
    with queue_lock:
        queue.append((jid, str(path)))
        start_worker = not worker_running
        if start_worker:
            worker_running = True
    if start_worker:
        threading.Thread(target=worker, daemon=True).start()


class ProcessRequest(BaseModel):
    path: str = Field(min_length=1)
    clip_count: int = Field(default=TOP_N, ge=1, le=8)
    quality: str = Field(default="ultra")


class PerformanceRequest(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    clip_file: str = Field(min_length=1, max_length=512)
    clip_id: str = Field(min_length=1, max_length=128)
    platform: Literal["tiktok", "instagram_reels", "youtube_shorts", "other"]
    measured_on: date
    views: int = Field(ge=0, le=1_000_000_000_000)
    likes: int = Field(default=0, ge=0, le=1_000_000_000_000)
    comments: int = Field(default=0, ge=0, le=1_000_000_000_000)
    shares: int = Field(default=0, ge=0, le=1_000_000_000_000)
    saves: int = Field(default=0, ge=0, le=1_000_000_000_000)
    average_watch_seconds: float | None = Field(default=None, ge=0, le=86_400)


@app.get("/api/status")
def status():
    ollama = False
    models = []
    try:
        response = requests.get("http://127.0.0.1:11434/api/tags", timeout=2)
        ollama = response.ok
        if response.ok:
            models = [item["name"] for item in response.json().get("models", [])]
    except requests.RequestException:
        pass
    gpu = gpu_status()
    gpu_stages = [
        name for enabled, name in (
            (WHISPER_GPU_ENABLED, "Whisper"),
            (OLLAMA_GPU_ENABLED, "Ollama"),
            (NVENC_GPU_ENABLED, "NVENC"),
        ) if enabled
    ]
    if not GPU_CPU_ONLY:
        gpu_mode = "automatico"
    elif gpu_stages:
        gpu_mode = "GPU por etapas: " + "/".join(gpu_stages)
    else:
        gpu_mode = "CPU-only"
    return {
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "cuda": torch.cuda.is_available(),
        "gpu_temperature": gpu["temperature"] if gpu else None,
        "gpu_memory_free": gpu["free_memory"] if gpu else None,
        "gpu_safe": gpu_status_is_safe(gpu),
        "whisper_gpu_enabled": WHISPER_GPU_ENABLED,
        "whisper_gpu_safe": whisper_gpu_status_is_safe(gpu, min_free_memory_mb=4500),
        "ollama_gpu_enabled": OLLAMA_GPU_ENABLED,
        "ollama_gpu_safe": ollama_gpu_status_is_safe(gpu),
        "nvenc_gpu_enabled": NVENC_GPU_ENABLED,
        "nvenc_gpu_safe": nvenc_gpu_status_is_safe(gpu),
        "gpu_mode": gpu_mode,
        "ollama": ollama,
        "models": models,
        "queue": len(queue),
        "workspace": str(ROOT),
    }


@app.post("/api/process")
def submit(body: ProcessRequest):
    source = Path(body.path)
    if not source.is_file():
        raise HTTPException(404, "El archivo indicado no existe")
    jid = uuid.uuid4().hex[:12]
    enqueue(jid, str(source), body.clip_count, body.quality)
    return {"job": jid}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), clip_count: int = Form(5), quality: str = Form("ultra")):
    if not file.filename:
        raise HTTPException(400, "Archivo sin nombre")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}:
        raise HTTPException(400, "Formato de vídeo no admitido")
    name = f"{uuid.uuid4().hex[:8]}_{Path(file.filename).name}"
    destination = DIRS["Incoming"] / name
    with destination.open("wb") as target:
        shutil.copyfileobj(file.file, target)
    if clip_count not in range(1, 9):
        raise HTTPException(400, "La cantidad de clips debe estar entre 1 y 8")
    jid = uuid.uuid4().hex[:12]
    enqueue(jid, str(destination), clip_count, quality)
    return {"job": jid, "filename": file.filename}


@app.get("/api/jobs")
def jobs():
    with db() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100").fetchall()
    return [job_dict(row) for row in rows]


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    item = job_dict(row)
    if not item:
        raise HTTPException(404, "Trabajo no encontrado")
    return item


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if row is None:
        raise HTTPException(404, "Trabajo no encontrado")
    source = Path(row["source_path"]) if row["source_path"] else None
    if source is None or not source.is_file():
        source = DIRS["Incoming"] / row["filename"]
    if not source.is_file():
        matches = list(DIRS["Processing"].glob(f"**/{row['filename']}"))
        if matches:
            source = matches[0]
    if not source.is_file():
        archived = DIRS["Archive"] / row["filename"]
        if archived.is_file():
            source = archived
    if not source.is_file():
        raise HTTPException(404, "No se encontro el archivo original para reintentar")
    new_jid = uuid.uuid4().hex[:12]
    enqueue(new_jid, str(source), row["clip_count"] or TOP_N, row["quality"] or "ultra")
    return {"job": new_jid}


@app.get("/api/library")
def library():
    items = []
    for report in sorted(DIRS["Exports"].glob("*/report.json"), reverse=True):
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        project = report.parent
        clips = []
        for clip in data.get("items", []):
            filename = clip.get("file")
            if not isinstance(filename, str) or not filename:
                continue
            clip_id = clip.get("clip_id")
            if not isinstance(clip_id, str) or not clip_id:
                legacy_key = json.dumps(
                    [project.name, filename, clip.get("start"), clip.get("end"), clip.get("title", "")],
                    ensure_ascii=False, separators=(",", ":"),
                )
                clip_id = "legacy-" + hashlib.sha256(legacy_key.encode("utf-8")).hexdigest()[:20]
            thumbnail = filename.rsplit(".", 1)[0] + ".jpg" if filename and "." in filename else None
            clips.append({
                **clip,
                "clip_id": clip_id,
                "video_url": f"/api/media/{quote(project.name, safe='')}/{quote(filename, safe='/')}" if filename else None,
                "thumbnail_url": f"/api/media/{quote(project.name, safe='')}/{quote(thumbnail, safe='/')}" if thumbnail else None,
            })
        items.append({"project": project.name,
                      "source_filename": data.get("source_filename", project.name),
                      "clips": clips, "seconds": data.get("seconds", 0),
                      "requested_clips": data.get("requested_clips"),
                      "selection_note": data.get("selection_note"),
                      "stage_seconds": data.get("stage_seconds", {})})
    return items


def performance_clip_path(project, clip_file):
    if (not project or project in {".", ".."} or Path(project).name != project
            or "/" in project or "\\" in project or "\\" in clip_file):
        raise HTTPException(400, "Nombre de proyecto o clip inválido")
    relative_path = PurePosixPath(clip_file)
    if (relative_path.is_absolute() or ".." in relative_path.parts
            or relative_path.suffix.lower() != ".mp4"):
        raise HTTPException(400, "Ruta de clip inválida")

    exports_root = DIRS["Exports"].resolve()
    project_dir = (exports_root / project).resolve()
    if project_dir.parent != exports_root:
        raise HTTPException(400, "Nombre de proyecto inválido")
    clip_path = project_dir.joinpath(*relative_path.parts).resolve()
    if project_dir not in clip_path.parents:
        raise HTTPException(400, "Ruta de clip inválida")
    return project_dir, relative_path, clip_path


def current_performance_clip(project, clip_file, clip_id):
    project_dir, relative_path, clip_path = performance_clip_path(project, clip_file)
    report_path = project_dir / "report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HTTPException(404, "Proyecto no encontrado") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(500, "No se pudo leer el informe del proyecto") from exc

    items = report.get("items") if isinstance(report, dict) else None
    if not isinstance(items, list):
        raise HTTPException(500, "El informe no contiene una lista de clips válida")
    clip = next(
        (item for item in items if isinstance(item, dict)
         and item.get("file") == relative_path.as_posix()),
        None,
    )
    if clip is None:
        raise HTTPException(404, "El clip no pertenece al proyecto")

    current_id = clip.get("clip_id")
    if not isinstance(current_id, str) or not current_id:
        legacy_key = json.dumps(
            [project, relative_path.as_posix(), clip.get("start"), clip.get("end"), clip.get("title", "")],
            ensure_ascii=False, separators=(",", ":"),
        )
        current_id = "legacy-" + hashlib.sha256(legacy_key.encode("utf-8")).hexdigest()[:20]
    if clip_id != current_id:
        raise HTTPException(409, "El clip cambió desde que se cargó. Actualiza la página e inténtalo de nuevo.")
    if not clip_path.is_file():
        raise HTTPException(404, "El archivo del clip no existe")
    return {**clip, "clip_id": current_id, "file": relative_path.as_posix()}


def available_performance_clips():
    clips = []
    for project_data in library():
        for clip in project_data["clips"]:
            try:
                _, _, clip_path = performance_clip_path(project_data["project"], clip["file"])
            except HTTPException:
                continue
            if not clip_path.is_file():
                continue
            start, end = clip.get("start"), clip.get("end")
            duration = end - start if (
                type(start) in (int, float) and type(end) in (int, float)
                and math.isfinite(start) and math.isfinite(end)
            ) else None
            if duration is None or duration <= 0:
                duration = None
            raw_signals = clip.get("signals")
            signals = {
                key: value for key, value in raw_signals.items()
                if key in SIGNAL_LABELS
                and type(value) in (int, float) and math.isfinite(value)
            } if isinstance(raw_signals, dict) else {}
            score = clip.get("score")
            if type(score) not in (int, float) or not math.isfinite(score):
                score = None
            clips.append({
                "project": project_data["project"],
                "clip_file": clip["file"],
                "clip_id": clip["clip_id"],
                "title": clip.get("title") or clip["file"],
                "source_filename": project_data["source_filename"],
                "duration_seconds": round(duration, 1) if duration else None,
                "score": score,
                "signals": signals,
            })
    return clips


def current_performance_records(clips=None, exclude_project=None):
    clips = available_performance_clips() if clips is None else clips
    clip_index = {
        (clip["project"], clip["clip_file"], clip["clip_id"]): clip
        for clip in clips
        if clip["project"] != exclude_project
    }
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM clip_performance ORDER BY measured_on DESC, updated_at DESC"
        ).fetchall()

    records = []
    for row in rows:
        record = dict(row)
        clip = clip_index.get((record["project"], record["clip_file"], record["clip_id"]))
        if clip is None:
            continue
        duration = clip["duration_seconds"]
        record.update({
            "title": clip["title"],
            "source_filename": clip["source_filename"],
            "duration_seconds": duration,
            "score": clip["score"],
            "signals": clip["signals"],
            "platform_label": PERFORMANCE_PLATFORMS[record["platform"]],
            "retention_pct": (
                round(record["average_watch_seconds"] / duration * 100, 1)
                if record["average_watch_seconds"] is not None and duration else None
            ),
        })
        interactions = record["likes"] + record["comments"] + record["shares"] + record["saves"]
        record["engagement_pct"] = (
            round(interactions / record["views"] * 100, 1) if record["views"] else None
        )
        records.append(record)
    return records


def save_performance_entry(conn, entry):
    key = (entry["project"], entry["clip_file"], entry["clip_id"], entry["platform"])
    exists = conn.execute(
        """SELECT 1 FROM clip_performance
           WHERE project=? AND clip_file=? AND clip_id=? AND platform=?""",
        key,
    ).fetchone() is not None
    conn.execute(
        """INSERT INTO clip_performance
           (project, clip_file, clip_id, platform, measured_on, views, likes,
            comments, shares, saves, average_watch_seconds, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(project, clip_file, clip_id, platform) DO UPDATE SET
             measured_on=excluded.measured_on,
             views=excluded.views,
             likes=excluded.likes,
             comments=excluded.comments,
             shares=excluded.shares,
             saves=excluded.saves,
             average_watch_seconds=excluded.average_watch_seconds,
             updated_at=excluded.updated_at""",
        (*key, entry["measured_on"].isoformat(), entry["views"], entry["likes"],
         entry["comments"], entry["shares"], entry["saves"],
         entry["average_watch_seconds"], now()),
    )
    return exists


PERFORMANCE_PLATFORMS = {
    "tiktok": "TikTok",
    "instagram_reels": "Instagram Reels",
    "youtube_shorts": "YouTube Shorts",
    "other": "Otra plataforma",
}
PERFORMANCE_CSV_COLUMNS = [
    "project", "clip_file", "clip_id", "platform", "measured_on", "views",
    "likes", "comments", "shares", "saves", "average_watch_seconds",
]


@app.get("/api/performance")
def get_performance():
    clips = available_performance_clips()
    records = current_performance_records(clips)
    return {
        "summary": performance_summary(records),
        "clips": clips,
        "records": records[:100],
        "platforms": PERFORMANCE_PLATFORMS,
    }


@app.get("/api/performance/template")
def performance_template():
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(PERFORMANCE_CSV_COLUMNS)
    for clip in available_performance_clips():
        writer.writerow([
            clip["project"], clip["clip_file"], clip["clip_id"],
            "", "", "", "", "", "", "", "",
        ])
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="viralclip-metricas.csv"'},
    )


@app.post("/api/performance")
def record_performance(body: PerformanceRequest):
    if body.measured_on > date.today():
        raise HTTPException(400, "La fecha de medición no puede estar en el futuro")
    current_performance_clip(body.project, body.clip_file, body.clip_id)
    entry = body.model_dump()
    entry["clip_file"] = PurePosixPath(entry["clip_file"]).as_posix()
    with db() as conn:
        updated = save_performance_entry(conn, entry)
    return {"saved": True, "updated": updated}


@app.post("/api/performance/import")
async def import_performance(file: UploadFile = File(...)):
    if not file.filename or Path(file.filename).suffix.lower() != ".csv":
        raise HTTPException(400, "Selecciona un archivo CSV")
    content = await file.read(MAX_CSV_BYTES + 1)
    try:
        entries = parse_performance_csv(content)
    except PerformanceCsvError as exc:
        raise HTTPException(400, str(exc)) from exc
    if len(entries) > MAX_CSV_ROWS:
        raise HTTPException(400, f"El CSV supera el límite de {MAX_CSV_ROWS} filas.")

    validated = []
    for raw in entries:
        line_number = raw["_line_number"]
        try:
            body = PerformanceRequest(**raw)
        except ValidationError as exc:
            error = exc.errors()[0] if exc.errors() else {}
            field = ".".join(str(part) for part in error.get("loc", ())) or "datos"
            message = error.get("msg", "valor inválido")
            raise HTTPException(400, f"Fila {line_number}: «{field}» {message}.") from exc
        if body.measured_on > date.today():
            raise HTTPException(400, f"Fila {line_number}: la fecha no puede estar en el futuro.")
        try:
            current_performance_clip(body.project, body.clip_file, body.clip_id)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, f"Fila {line_number}: {exc.detail}") from exc
        validated.append(body.model_dump())

    imported = 0
    updated = 0
    with db() as conn:
        for entry in validated:
            entry["clip_file"] = PurePosixPath(entry["clip_file"]).as_posix()
            if save_performance_entry(conn, entry):
                updated += 1
            else:
                imported += 1
    return {"imported": imported, "updated": updated}


@app.delete("/api/library/{project}/{filename:path}")
def delete_library_clip(project: str, filename: str):
    if (not project or project in {".", ".."} or Path(project).name != project
            or "/" in project or "\\" in project or "\\" in filename):
        raise HTTPException(400, "Nombre inválido")

    exports_root = DIRS["Exports"].resolve()
    project_dir = (exports_root / project).resolve()
    if project_dir.parent != exports_root:
        raise HTTPException(400, "Nombre inválido")

    relative_path = Path(filename)
    if relative_path.is_absolute() or ".." in relative_path.parts or relative_path.suffix.lower() != ".mp4":
        raise HTTPException(400, "Ruta de clip inválida")
    clip_path = (project_dir / relative_path).resolve()
    if project_dir not in clip_path.parents:
        raise HTTPException(400, "Ruta de clip inválida")

    report_path = project_dir / "report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HTTPException(404, "Proyecto no encontrado") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(500, "No se pudo leer el informe del proyecto") from exc

    items = report.get("items") if isinstance(report, dict) else None
    if not isinstance(items, list):
        raise HTTPException(500, "El informe del proyecto no contiene una lista de clips válida")
    source_filename = report.get("source_filename")
    if isinstance(source_filename, str):
        with db() as conn:
            active_job = conn.execute(
                "SELECT 1 FROM jobs WHERE filename=? AND status IN ('queued', 'running') LIMIT 1",
                (source_filename,),
            ).fetchone()
        if active_job:
            raise HTTPException(409, "Espera a que termine el reprocesamiento antes de eliminar clips")

    matching = [item for item in items if isinstance(item, dict) and item.get("file") == relative_path.as_posix()]
    if not matching:
        raise HTTPException(404, "El clip no pertenece a este proyecto")
    if not clip_path.is_file():
        raise HTTPException(404, "El archivo del clip no existe")

    updated_items = [item for item in items if item not in matching]
    updated_report = {**report, "items": updated_items, "clips": len(updated_items)}
    temporary_report = report_path.with_name(f".report-{uuid.uuid4().hex}.tmp")
    try:
        temporary_report.write_text(json.dumps(updated_report, ensure_ascii=False, indent=2), encoding="utf-8")
        for asset in (clip_path, clip_path.with_suffix(".jpg"), clip_path.with_suffix(".json")):
            asset.unlink(missing_ok=True)
        temporary_report.replace(report_path)
        with db() as conn:
            conn.execute(
                "DELETE FROM clip_performance WHERE project=? AND clip_file=?",
                (project, relative_path.as_posix()),
            )
    except OSError as exc:
        temporary_report.unlink(missing_ok=True)
        raise HTTPException(500, f"No se pudo completar la eliminación del clip: {exc}") from exc
    except sqlite3.Error as exc:
        raise HTTPException(500, "Clip eliminado, pero no se pudieron limpiar sus métricas guardadas") from exc

    return {"deleted": relative_path.as_posix(), "remaining_clips": len(updated_items)}


@app.get("/api/media/{project}/{filename:path}")
def media(project: str, filename: str):
    if (not project or project in {".", ".."} or Path(project).name != project
            or "/" in project or "\\" in project or "\\" in filename):
        raise HTTPException(400, "Nombre inválido")
    exports_root = DIRS["Exports"].resolve()
    project_dir = (exports_root / project).resolve()
    if project_dir.parent != exports_root:
        raise HTTPException(400, "Nombre inválido")
    relative_path = Path(filename)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise HTTPException(400, "Nombre inválido")
    path = (project_dir / relative_path).resolve()
    if project_dir not in path.parents:
        raise HTTPException(400, "Nombre inválido")
    if not path.is_file():
        raise HTTPException(404, "Archivo no encontrado")
    return FileResponse(path)


static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
def index():
    return FileResponse(static_dir / "index.html")