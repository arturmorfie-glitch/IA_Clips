import base64
import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import quote, urlsplit

import requests
import torch
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse, Response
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
from publishing import (
    GRAPH_API_VERSION,
    META_WEBHOOK_TOKEN_ENV,
    PROVIDERS,
    PublishingError,
    PUBLIC_BASE_URL_ENV,
    TUNNEL_PASSWORD_ENV,
    authorization_url,
    callback_url,
    exchange_code,
    make_oauth_state,
    protect_json,
    unprotect_json,
    upload_video,
)


def valid_meta_webhook_signature(signature, body, app_secret):
    expected_signature = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return secrets.compare_digest(signature, expected_signature)

ROOT = DIRS["Exports"].parent
DB = ROOT / "Logs" / "viralclip.db"
DB.parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="ViralClip Studio", version="2.0")
queue: list[tuple[str, str]] = []
queue_lock = threading.Lock()
worker_running = False
publishing_queue: list[str] = []
publishing_queue_lock = threading.Lock()
publishing_worker_running = False


def valid_tunnel_auth(header, password):
    if not isinstance(header, str) or not header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:], validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    username, separator, supplied_password = decoded.partition(":")
    return (
        bool(separator)
        and username == "viralclip"
        and secrets.compare_digest(supplied_password, password)
    )


@app.middleware("http")
async def protect_public_tunnel(request: Request, call_next):
    host = urlsplit("//" + request.headers.get("host", "")).hostname
    local_host = host in {"127.0.0.1", "localhost", "::1"}
    tunnel_configured = bool(os.environ.get(PUBLIC_BASE_URL_ENV, "").strip())
    if local_host and not tunnel_configured:
        return await call_next(request)
    if request.url.path in {
        "/api/publishing/oauth/instagram/callback",
        "/api/publishing/instagram/webhook",
    }:
        return await call_next(request)
    password = os.environ.get(TUNNEL_PASSWORD_ENV, "").strip()
    if not password:
        return Response(
            "ViralClip rechazó el acceso público: configura la protección del túnel.",
            status_code=503,
        )
    if not valid_tunnel_auth(request.headers.get("authorization"), password):
        return Response(
            "Autenticación requerida.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="ViralClip local tunnel"'},
        )
    return await call_next(request)


def now():
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def db():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_config (
            platform TEXT PRIMARY KEY,
            credentials BLOB NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_accounts (
            platform TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            username TEXT NOT NULL,
            privacy_options TEXT NOT NULL,
            credentials BLOB NOT NULL,
            connected_at TEXT NOT NULL,
            expires_at INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_oauth_states (
            state TEXT PRIMARY KEY,
            platform TEXT NOT NULL,
            verifier BLOB NOT NULL,
            created_at INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_jobs (
            id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            project TEXT NOT NULL,
            clip_file TEXT NOT NULL,
            clip_id TEXT NOT NULL,
            title TEXT NOT NULL,
            caption TEXT NOT NULL,
            privacy TEXT NOT NULL,
            status TEXT NOT NULL,
            remote_id TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            brand_content_toggle INTEGER NOT NULL DEFAULT 0,
            brand_organic_toggle INTEGER NOT NULL DEFAULT 0,
            UNIQUE(request_id, platform)
        )""")
        publishing_columns = {
            row["name"] for row in conn.execute(
                "PRAGMA table_info(publishing_jobs)"
            ).fetchall()
        }
        for column in ("brand_content_toggle", "brand_organic_toggle"):
            if column not in publishing_columns:
                conn.execute(
                    f"ALTER TABLE publishing_jobs ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0"
                )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_publishing_jobs_created "
            "ON publishing_jobs(created_at DESC)"
        )
        conn.execute("""UPDATE jobs
                        SET status='error',
                            progress='Proceso interrumpido por reinicio del servidor',
                            error='El servidor se reinicio antes de terminar este trabajo.',
                            updated_at=?
                        WHERE status IN ('running','queued')""", (now(),))
        conn.execute(
            """UPDATE publishing_jobs
               SET status='interrupted',
                   error='ViralClip se cerró durante la publicación. Verifica la plataforma antes de volver a publicar.',
                   updated_at=?
               WHERE status IN ('queued','uploading')""",
            (now(),),
        )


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


PUBLISHING_LABELS = {
    "youtube": "YouTube Shorts",
    "instagram": "Instagram Reels",
    "tiktok": "TikTok",
}


class PublishingConfigRequest(BaseModel):
    client_id: str | None = Field(default=None, max_length=512)
    client_key: str | None = Field(default=None, max_length=512)
    app_id: str | None = Field(default=None, max_length=512)
    client_secret: str | None = Field(default=None, max_length=2048)
    app_secret: str | None = Field(default=None, max_length=2048)
    login_config_id: str | None = Field(default=None, max_length=512)
    graph_api_version: str = Field(default=GRAPH_API_VERSION, pattern=r"^v\d+\.\d+$")


class PublishRequest(BaseModel):
    request_id: str = Field(min_length=36, max_length=36)
    project: str = Field(min_length=1, max_length=255)
    clip_file: str = Field(min_length=1, max_length=512)
    clip_id: str = Field(min_length=1, max_length=128)
    platforms: list[Literal["youtube", "instagram", "tiktok"]] = Field(min_length=1, max_length=3)
    title: str = Field(min_length=1, max_length=100)
    caption: str = Field(default="", max_length=2200)
    privacy: dict[str, str] = Field(default_factory=dict)
    brand_content_toggle: bool = False
    brand_organic_toggle: bool = False
    confirmed: Literal[True]


def publishing_credentials(platform):
    with db() as conn:
        row = conn.execute(
            "SELECT credentials FROM publishing_config WHERE platform=?",
            (platform,),
        ).fetchone()
    return unprotect_json(row["credentials"]) if row else None


def publishing_account(platform):
    with db() as conn:
        return conn.execute(
            "SELECT * FROM publishing_accounts WHERE platform=?",
            (platform,),
        ).fetchone()


def publishing_job_dict(row):
    item = dict(row)
    item["platform_label"] = PUBLISHING_LABELS[item["platform"]]
    return item


@app.get("/api/publishing")
def get_publishing():
    with db() as conn:
        accounts = {
            row["platform"]: {
                "platform": row["platform"],
                "username": row["username"],
                "account_id": row["account_id"],
                "privacy_options": json.loads(row["privacy_options"]),
                "connected_at": row["connected_at"],
            }
            for row in conn.execute(
                "SELECT platform, username, account_id, privacy_options, connected_at "
                "FROM publishing_accounts"
            ).fetchall()
        }
        configured = {
            row["platform"] for row in conn.execute(
                "SELECT platform FROM publishing_config"
            ).fetchall()
        }
        jobs = conn.execute(
            "SELECT * FROM publishing_jobs ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    providers = []
    for platform in PROVIDERS:
        account = accounts.get(platform)
        providers.append({
            "platform": platform,
            "label": PUBLISHING_LABELS[platform],
            "configured": platform in configured,
            "connected": account is not None,
            "account": account,
            "callback_url": callback_url(platform),
        })
    return {
        "providers": providers,
        "clips": available_performance_clips(),
        "jobs": [publishing_job_dict(row) for row in jobs],
    }


@app.get("/api/publishing/jobs")
def get_publishing_jobs():
    with db() as conn:
        jobs = conn.execute(
            "SELECT * FROM publishing_jobs ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return [publishing_job_dict(row) for row in jobs]


@app.delete("/api/publishing/accounts/{platform}")
def disconnect_publishing_account(platform: str):
    if platform not in PROVIDERS:
        raise HTTPException(404, "Plataforma no admitida")
    with db() as conn:
        conn.execute("DELETE FROM publishing_accounts WHERE platform=?", (platform,))
    return {"disconnected": True}


@app.put("/api/publishing/config/{platform}")
def save_publishing_config(platform: str, body: PublishingConfigRequest):
    if platform not in PROVIDERS:
        raise HTTPException(404, "Plataforma no admitida")
    values = body.model_dump()
    if platform == "youtube":
        credentials = {
            "client_id": values["client_id"],
            "client_secret": values["client_secret"],
        }
    elif platform == "tiktok":
        credentials = {
            "client_key": values["client_key"],
            "client_secret": values["client_secret"],
        }
    else:
        credentials = {
            "app_id": values["app_id"],
            "app_secret": values["app_secret"],
            "login_config_id": values["login_config_id"],
            "graph_api_version": values["graph_api_version"],
        }
    if any(not isinstance(value, str) or not value.strip() for value in credentials.values()):
        raise HTTPException(400, "Completa todas las credenciales de desarrollador requeridas.")
    if platform == "instagram" and not re.fullmatch(r"v\d+\.\d+", credentials["graph_api_version"]):
        raise HTTPException(400, "La versión Graph API debe tener el formato v27.0.")

    encrypted = protect_json({key: value.strip() for key, value in credentials.items()})
    with db() as conn:
        conn.execute(
            """INSERT INTO publishing_config(platform, credentials, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(platform) DO UPDATE SET
                 credentials=excluded.credentials, updated_at=excluded.updated_at""",
            (platform, encrypted, now()),
        )
    return {"saved": True, "platform": platform}


@app.delete("/api/publishing/config/{platform}")
def delete_publishing_config(platform: str):
    if platform not in PROVIDERS:
        raise HTTPException(404, "Plataforma no admitida")
    with db() as conn:
        conn.execute("DELETE FROM publishing_config WHERE platform=?", (platform,))
        conn.execute("DELETE FROM publishing_accounts WHERE platform=?", (platform,))
        conn.execute("DELETE FROM publishing_oauth_states WHERE platform=?", (platform,))
    return {"deleted": True}


@app.get("/api/publishing/oauth/{platform}/start")
def start_publishing_oauth(platform: str):
    if platform not in PROVIDERS:
        raise HTTPException(404, "Plataforma no admitida")
    try:
        credentials = publishing_credentials(platform)
    except PublishingError as exc:
        raise HTTPException(500, str(exc)) from exc
    if credentials is None:
        raise HTTPException(409, "Primero guarda las credenciales de desarrollador de esta plataforma.")
    state, verifier, challenge = make_oauth_state(platform)
    try:
        target = authorization_url(platform, credentials, state, challenge)
    except PublishingError as exc:
        raise HTTPException(400, str(exc)) from exc
    with db() as conn:
        conn.execute(
            "DELETE FROM publishing_oauth_states WHERE created_at < ?",
            (int(time.time()) - 600,),
        )
        conn.execute(
            "INSERT INTO publishing_oauth_states(state, platform, verifier, created_at) VALUES (?, ?, ?, ?)",
            (state, platform, protect_json({"verifier": verifier}), int(time.time())),
        )
    return RedirectResponse(target, status_code=302)


@app.get("/api/publishing/oauth/{platform}/callback")
def complete_publishing_oauth(
    platform: str,
    state: str,
    code: str | None = None,
    error: str | None = None,
):
    if platform not in PROVIDERS:
        raise HTTPException(404, "Plataforma no admitida")
    if error:
        return RedirectResponse(f"/?publishing_error={quote(platform)}", status_code=303)
    if not code:
        raise HTTPException(400, "La plataforma no devolvió un código de autorización.")
    with db() as conn:
        row = conn.execute(
            "SELECT verifier, created_at FROM publishing_oauth_states WHERE state=? AND platform=?",
            (state, platform),
        ).fetchone()
        if row is None or int(time.time()) - row["created_at"] > 600:
            conn.execute("DELETE FROM publishing_oauth_states WHERE state=?", (state,))
            raise HTTPException(400, "La autorización expiró o no coincide. Vuelve a conectar la cuenta.")
        conn.execute("DELETE FROM publishing_oauth_states WHERE state=?", (state,))
    try:
        verifier = unprotect_json(row["verifier"])["verifier"]
        credentials = publishing_credentials(platform)
        if credentials is None:
            raise PublishingError("Las credenciales de desarrollador ya no están configuradas.")
        account = exchange_code(platform, credentials, code, verifier)
        account_id = account.get("account_id")
        access_token = account.get("access_token")
        username = account.get("username")
        if not account_id or not access_token or not username:
            raise PublishingError("La plataforma no devolvió una cuenta conectable.")
        with db() as conn:
            conn.execute(
                """INSERT INTO publishing_accounts
                   (platform, account_id, username, privacy_options, credentials, connected_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(platform) DO UPDATE SET
                     account_id=excluded.account_id, username=excluded.username,
                     privacy_options=excluded.privacy_options, credentials=excluded.credentials,
                     connected_at=excluded.connected_at, expires_at=excluded.expires_at""",
                (
                    platform,
                    account_id,
                    username,
                    json.dumps(account.get("privacy_options", [])),
                    protect_json(account),
                    now(),
                    int(account.get("expires_at", 0)),
                ),
            )
    except requests.RequestException:
        print(f"Error de conexión durante la autorización de {platform}.")
        return RedirectResponse(
            f"/?publishing_error={quote(platform)}",
            status_code=303,
        )
    except (PublishingError, KeyError, ValueError) as exc:
        print(f"Error al conectar {platform}: {exc}")
        return RedirectResponse(
            f"/?publishing_error={quote(platform)}",
            status_code=303,
        )
    return RedirectResponse(
        f"/?publishing_connected={quote(platform)}",
        status_code=303,
    )


@app.get("/api/publishing/instagram/webhook")
def verify_instagram_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected_token = os.environ.get(META_WEBHOOK_TOKEN_ENV, "").strip()
    if not expected_token:
        raise HTTPException(503, "Configura el token de verificación del webhook de Meta.")
    if (
        mode != "subscribe"
        or not challenge
        or not isinstance(verify_token, str)
        or not secrets.compare_digest(verify_token, expected_token)
    ):
        raise HTTPException(403, "Verificación del webhook de Meta rechazada.")
    return Response(content=challenge, media_type="text/plain")


@app.post("/api/publishing/instagram/webhook")
async def receive_instagram_webhook(request: Request):
    credentials = publishing_credentials("instagram")
    if credentials is None or not credentials.get("app_secret"):
        raise HTTPException(503, "Configura primero la aplicación de Meta en ViralClip.")
    signature = request.headers.get("x-hub-signature-256", "")
    body = await request.body()
    if not valid_meta_webhook_signature(signature, body, credentials["app_secret"]):
        raise HTTPException(403, "Firma del webhook de Meta no válida.")
    return {"received": True}


def publishing_worker():
    global publishing_worker_running
    while True:
        with publishing_queue_lock:
            if not publishing_queue:
                publishing_worker_running = False
                return
            job_id = publishing_queue.pop(0)
            publishing_worker_running = True
        try:
            with db() as conn:
                row = conn.execute(
                    "SELECT * FROM publishing_jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
                account_row = conn.execute(
                    "SELECT credentials FROM publishing_accounts WHERE platform=?",
                    (row["platform"],),
                ).fetchone() if row else None
            if row is None or account_row is None:
                raise PublishingError("La cuenta ya no está conectada.")
            clip = current_performance_clip(row["project"], row["clip_file"], row["clip_id"])
            _, _, clip_path = performance_clip_path(row["project"], row["clip_file"])
            credentials = publishing_credentials(row["platform"])
            if credentials is None:
                raise PublishingError("Las credenciales de desarrollador ya no están configuradas.")
            token = unprotect_json(account_row["credentials"])
            start, end = clip.get("start"), clip.get("end")
            duration = (
                end - start
                if type(start) in (int, float) and type(end) in (int, float)
                and math.isfinite(start) and math.isfinite(end)
                else None
            )
            maximum_duration = token.get("max_video_post_duration_sec")
            if (
                row["platform"] == "tiktok"
                and type(maximum_duration) in (int, float)
                and type(duration) in (int, float)
                and duration > maximum_duration
            ):
                raise PublishingError(
                    f"El clip dura {duration:.1f} s y esta cuenta admite hasta {maximum_duration} s."
                )
            if row["platform"] == "instagram" and clip_path.stat().st_size > 300 * 1024 * 1024:
                raise PublishingError("Instagram Reels no acepta este archivo: supera el límite de 300 MB.")
            save_publishing_job(job_id, status="uploading", error=None)
            remote_id, refreshed_token = upload_video(
                row["platform"],
                credentials,
                token,
                clip_path,
                row["title"],
                row["caption"],
                row["privacy"],
                brand_content_toggle=bool(row["brand_content_toggle"]),
                brand_organic_toggle=bool(row["brand_organic_toggle"]),
            )
            with db() as conn:
                conn.execute(
                    """UPDATE publishing_accounts SET credentials=?, expires_at=?
                       WHERE platform=?""",
                    (
                        protect_json(refreshed_token),
                        int(refreshed_token.get("expires_at", 0)),
                        row["platform"],
                    ),
                )
            save_publishing_job(job_id, status="published", remote_id=remote_id, error=None)
        except Exception as exc:
            detail = (
                "Error de conexión con la plataforma. Verifica la cuenta antes de reintentar."
                if isinstance(exc, requests.RequestException)
                else str(exc).strip() or exc.__class__.__name__
            )
            print(f"Falló publicación {job_id}: {detail}")
            save_publishing_job(job_id, status="failed", error=detail[:1000])


def save_publishing_job(job_id, **changes):
    changes["updated_at"] = now()
    columns = ", ".join(f"{key}=?" for key in changes)
    with db() as conn:
        conn.execute(
            f"UPDATE publishing_jobs SET {columns} WHERE id=?",
            [*changes.values(), job_id],
        )


@app.post("/api/publishing/publish")
def publish_approved_clip(body: PublishRequest):
    global publishing_worker_running
    try:
        uuid.UUID(body.request_id)
    except ValueError as exc:
        raise HTTPException(400, "Identificador de publicación inválido.") from exc
    if len(set(body.platforms)) != len(body.platforms):
        raise HTTPException(400, "No repitas la misma plataforma en una publicación.")
    if len(body.caption) > 2200:
        raise HTTPException(400, "El texto supera el máximo permitido de 2200 caracteres.")
    if (
        (body.brand_content_toggle or body.brand_organic_toggle)
        and "tiktok" not in body.platforms
    ):
        raise HTTPException(400, "Las opciones de divulgación comercial solo aplican a TikTok.")
    try:
        current_performance_clip(body.project, body.clip_file, body.clip_id)
    except HTTPException:
        raise

    accounts = {}
    for platform in body.platforms:
        account = publishing_account(platform)
        if account is None:
            raise HTTPException(409, f"Conecta primero tu cuenta de {PUBLISHING_LABELS[platform]}.")
        options = json.loads(account["privacy_options"])
        privacy = body.privacy.get(platform)
        if privacy not in options:
            raise HTTPException(
                400,
                f"Elige una opción de privacidad disponible para {PUBLISHING_LABELS[platform]}.",
            )
        if platform == "tiktok" and body.brand_content_toggle and privacy == "SELF_ONLY":
            raise HTTPException(
                400,
                "TikTok no permite marcar contenido de marca como privado. Elige otra privacidad.",
            )
        accounts[platform] = privacy

    with db() as conn:
        existing = conn.execute(
            "SELECT * FROM publishing_jobs WHERE request_id=? ORDER BY platform",
            (body.request_id,),
        ).fetchall()
        if existing:
            expected = set(body.platforms)
            if (
                {row["platform"] for row in existing} != expected
                or any(
                    row["project"] != body.project
                    or row["clip_file"] != body.clip_file
                    or row["clip_id"] != body.clip_id
                    or row["title"] != body.title
                    or row["caption"] != body.caption
                    or row["privacy"] != accounts[row["platform"]]
                    or bool(row["brand_content_toggle"]) != (
                        body.brand_content_toggle if row["platform"] == "tiktok" else False
                    )
                    or bool(row["brand_organic_toggle"]) != (
                        body.brand_organic_toggle if row["platform"] == "tiktok" else False
                    )
                    for row in existing
                )
            ):
                raise HTTPException(409, "Este identificador ya se usó con otra publicación.")
            return {"jobs": [row["id"] for row in existing], "approved": True}

        for platform in body.platforms:
            active = conn.execute(
                """SELECT 1 FROM publishing_jobs
                   WHERE project=? AND clip_file=? AND clip_id=? AND platform=?
                     AND status IN ('queued','uploading')
                   LIMIT 1""",
                (body.project, body.clip_file, body.clip_id, platform),
            ).fetchone()
            if active:
                raise HTTPException(
                    409,
                    f"Ya hay una publicación de este clip en curso para {PUBLISHING_LABELS[platform]}.",
                )

        created = []
        for platform in body.platforms:
            job_id = uuid.uuid4().hex[:16]
            conn.execute(
                """INSERT INTO publishing_jobs
                   (id, request_id, platform, project, clip_file, clip_id, title, caption,
                    privacy, status, created_at, updated_at,
                    brand_content_toggle, brand_organic_toggle)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
                (
                    job_id,
                    body.request_id,
                    platform,
                    body.project,
                    PurePosixPath(body.clip_file).as_posix(),
                    body.clip_id,
                    body.title.strip(),
                    body.caption.strip(),
                    accounts[platform],
                    now(),
                    now(),
                    int(body.brand_content_toggle if platform == "tiktok" else False),
                    int(body.brand_organic_toggle if platform == "tiktok" else False),
                ),
            )
            created.append(job_id)
    with publishing_queue_lock:
        publishing_queue.extend(created)
        start_worker = not publishing_worker_running
        if start_worker:
            publishing_worker_running = True
    if start_worker:
        threading.Thread(target=publishing_worker, daemon=True).start()
    return {"jobs": created, "approved": True}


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