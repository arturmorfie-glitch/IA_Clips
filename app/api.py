import json
import shutil
import sqlite3
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from config import DIRS, TOP_N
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
            result = process(path, progress=lambda message: save_job(jid, progress=message),
                             max_clips=int(clip_count), quality=quality)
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
            thumbnail = filename.rsplit(".", 1)[0] + ".jpg" if filename and "." in filename else None
            clips.append({
                **clip,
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
    except OSError as exc:
        temporary_report.unlink(missing_ok=True)
        raise HTTPException(500, f"No se pudo completar la eliminación del clip: {exc}") from exc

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