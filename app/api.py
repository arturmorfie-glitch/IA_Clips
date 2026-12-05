import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import subprocess
import logging
import time
import traceback
import uuid
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from statistics import median
from typing import Literal
from urllib.parse import quote, urlsplit

import requests
import torch
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError

from config import DIRS, OLLAMA_URL, QUALITY_PROFILES, TOP_N
from performance import (
    MAX_CSV_BYTES,
    MAX_CSV_ROWS,
    PerformanceCsvError,
    SIGNAL_LABELS,
    parse_performance_csv,
    editorial_learning_prior,
    performance_learning_prior,
    performance_summary,
)
from edit import render_vertical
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
from pipeline import analyze_source, render_revision
from storage import exclusive_lock, file_digest
from editorial import inspect_center_crop, observed_preferences, review_quality_summary, review_variants
from subs import caption_words, make_ass
from transcribe import read_transcript
from publishing import (
    CALLBACK_BASE_URL, GRAPH_API_VERSION,
    META_WEBHOOK_TOKEN_ENV,
    PROVIDERS,
    PublishingError,
    authorization_url,
    callback_url,
    exchange_accounts,
    make_oauth_state,
    protect_json,
    unprotect_json,
    upload_video,
    refresh_tokens, tiktok_status, instagram_status, youtube_session_status, youtube_video_id,
)
from rights.migration import migrate as migrate_rights
from rights.policy import RightsPolicyService
from rights.routes import configure_rights_db, make_router as make_rights_router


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

logger = logging.getLogger(__name__)
MAX_VIDEO_BYTES = int(os.environ.get("VF_MAX_UPLOAD_BYTES", 10 * 1024**3))

@asynccontextmanager
async def lifespan(app):
    with exclusive_lock(DB.with_suffix(".lock")):
        init_db()
        prune_previews()
        start_worker()
        with db() as conn:
            ids = [row["id"] for row in conn.execute(
                "SELECT id FROM publishing_jobs WHERE status='queued'"
            )]
        dispatch_publications(ids)
        yield


app = FastAPI(title="ViralClip Studio", version="2.1", lifespan=lifespan)
tunnel_app = FastAPI(title="ViralClip Meta callback", docs_url=None, redoc_url=None, openapi_url=None)
RIGHTS_EVIDENCE_DIR = ROOT / "Rights" / "Evidence"
rights_router, rights_policy = make_rights_router(DB, RIGHTS_EVIDENCE_DIR)
app.include_router(rights_router)


class LimitUploadBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/api/upload":
            await self.app(scope, receive, send)
            return
        limit = MAX_VIDEO_BYTES + 1024 * 1024  # Multipart framing.
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            await Response("Límite de carga excedido.", status_code=413)(scope, receive, send)
            return
        seen = 0

        async def bounded_receive():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                # Let Starlette close multipart files already spooled before returning.
                from starlette.formparsers import MultiPartException
                raise MultiPartException("Límite de carga excedido.")
            return message

        await self.app(scope, bounded_receive, send)


app.add_middleware(LimitUploadBody)
preview_lock = threading.Lock()
queue_lock = threading.Lock()
worker_running = False
publishing_queue: list[str] = []
publishing_queue_lock = threading.Lock()
publishing_worker_running = False


@app.middleware("http")
async def local_studio_only(request: Request, call_next):
    try:
        host = urlsplit("//" + request.headers.get("host", "")).hostname
    except ValueError:
        return Response("Host inválido.", status_code=400)
    if host in {"127.0.0.1", "localhost", "::1"} and request.client and request.client.host in {"127.0.0.1", "::1"}:
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin != str(request.base_url).rstrip("/"):
            return Response("Origen no autorizado.", status_code=403)
        return await call_next(request)
    return Response("El estudio solo está disponible en este equipo.", status_code=403)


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
        conn.execute("PRAGMA journal_mode=WAL")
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
        for column, kind in (("review", "INTEGER NOT NULL DEFAULT 0"),
                             ("analysis", "TEXT"), ("decisions", "TEXT"),
                             ("goal", "TEXT NOT NULL DEFAULT 'balanced'"), ("review_draft", "TEXT"),
                             ("review_version", "INTEGER NOT NULL DEFAULT 0")):
            if column not in columns:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at)")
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
        conn.execute("""CREATE TABLE IF NOT EXISTS performance_snapshots (
            project TEXT NOT NULL, clip_file TEXT NOT NULL, clip_id TEXT NOT NULL,
            platform TEXT NOT NULL, measured_on TEXT NOT NULL, views INTEGER NOT NULL,
            likes INTEGER NOT NULL, comments INTEGER NOT NULL, shares INTEGER NOT NULL,
            saves INTEGER NOT NULL, average_watch_seconds REAL, updated_at TEXT NOT NULL,
            PRIMARY KEY(project, clip_file, clip_id, platform, measured_on)
        )""")
        conn.execute("""INSERT OR IGNORE INTO performance_snapshots
            (project, clip_file, clip_id, platform, measured_on, views, likes, comments,
             shares, saves, average_watch_seconds, updated_at)
            SELECT project, clip_file, clip_id, platform, measured_on, views, likes, comments,
                   shares, saves, average_watch_seconds, updated_at
            FROM clip_performance""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_config (
            platform TEXT PRIMARY KEY,
            credentials BLOB NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_accounts (
            connection_id TEXT PRIMARY KEY NOT NULL,
            platform TEXT NOT NULL,
            account_id TEXT NOT NULL,
            username TEXT NOT NULL,
            label TEXT NOT NULL,
            privacy_options TEXT NOT NULL,
            credentials BLOB NOT NULL,
            connected_at TEXT NOT NULL,
            expires_at INTEGER NOT NULL DEFAULT 0
        )""")
        account_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(publishing_accounts)")
        }
        if "connection_id" not in account_columns:
            conn.execute("ALTER TABLE publishing_accounts ADD COLUMN connection_id TEXT")
            account_columns.add("connection_id")
        if "label" not in account_columns:
            conn.execute("ALTER TABLE publishing_accounts ADD COLUMN label TEXT")
            account_columns.add("label")
        conn.execute(
            "UPDATE publishing_accounts SET connection_id=lower(hex(randomblob(16))) "
            "WHERE connection_id IS NULL"
        )
        conn.execute("UPDATE publishing_accounts SET label=username WHERE label IS NULL OR label=''")
        account_primary_key = [
            row["name"] for row in sorted(
                conn.execute("PRAGMA table_info(publishing_accounts)").fetchall(),
                key=lambda column: column["pk"],
            ) if row["pk"]
        ]
        if account_primary_key != ["connection_id"]:
            legacy_account_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(publishing_accounts)")
            }
            conn.execute("""CREATE TABLE publishing_accounts_multi (
                connection_id TEXT PRIMARY KEY NOT NULL,
                platform TEXT NOT NULL,
                account_id TEXT NOT NULL,
                username TEXT NOT NULL,
                label TEXT NOT NULL,
                privacy_options TEXT NOT NULL,
                credentials BLOB NOT NULL,
                connected_at TEXT NOT NULL,
                expires_at INTEGER NOT NULL DEFAULT 0
            )""")
            label_column = "label" if "label" in legacy_account_columns else "username"
            conn.execute(
                f"""INSERT INTO publishing_accounts_multi
                    (connection_id, platform, account_id, username, label, privacy_options,
                     credentials, connected_at, expires_at)
                    SELECT connection_id, platform, account_id, username, {label_column},
                           privacy_options, credentials, connected_at, expires_at
                    FROM publishing_accounts"""
            )
            conn.execute("DROP TABLE publishing_accounts")
            conn.execute(
                "ALTER TABLE publishing_accounts_multi RENAME TO publishing_accounts"
            )

        profiles_existed = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='publishing_profiles'"
        ).fetchone() is not None
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_profiles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_profile_accounts (
            profile_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            connection_id TEXT NOT NULL,
            PRIMARY KEY(profile_id, platform)
        )""")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_publishing_accounts_platform "
            "ON publishing_accounts(platform, label)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_publishing_profile_accounts_connection "
            "ON publishing_profile_accounts(connection_id)"
        )
        if not profiles_existed:
            legacy_accounts = conn.execute(
                "SELECT platform, connection_id FROM publishing_accounts"
            ).fetchall()
            if legacy_accounts:
                profile_id = uuid.uuid4().hex
                timestamp = now()
                conn.execute(
                    "INSERT INTO publishing_profiles(id, name, created_at, updated_at) "
                    "VALUES (?, 'General', ?, ?)",
                    (profile_id, timestamp, timestamp),
                )
                conn.executemany(
                    """INSERT INTO publishing_profile_accounts
                       (profile_id, platform, connection_id) VALUES (?, ?, ?)""",
                    [(profile_id, row["platform"], row["connection_id"]) for row in legacy_accounts],
                )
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
            profile_id TEXT,
            profile_name TEXT,
            destination_label TEXT,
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
        for column, kind in (
            ("connection_id", "TEXT"),
            ("file_digest", "TEXT"),
            ("remote_session", "BLOB"),
            ("published_at", "TEXT"),
            ("profile_id", "TEXT"),
            ("profile_name", "TEXT"),
            ("destination_label", "TEXT"),
        ):
            if column not in publishing_columns:
                conn.execute(f"ALTER TABLE publishing_jobs ADD COLUMN {column} {kind}")
        conn.execute("""UPDATE publishing_jobs
                        SET destination_label=(
                            SELECT label FROM publishing_accounts
                            WHERE publishing_accounts.connection_id=publishing_jobs.connection_id
                        )
                        WHERE destination_label IS NULL""")
        conn.execute("""UPDATE publishing_jobs SET published_at=updated_at
                        WHERE status='published' AND connection_id IS NULL AND published_at IS NULL""")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_publishing_jobs_created "
            "ON publishing_jobs(created_at DESC)"
        )
        conn.execute("""UPDATE jobs
                        SET status='queued', progress='Recuperado tras reiniciar', updated_at=?
                        WHERE status='running'""", (now(),))
        conn.execute(
            """UPDATE publishing_jobs
               SET status='interrupted',
                   error='ViralClip se cerró durante la publicación. Verifica la plataforma antes de volver a publicar.',
                   updated_at=?
               WHERE status='uploading' OR (status='queued' AND connection_id IS NULL)""",
            (now(),),
        )
    migrate_rights(DB)
    configure_rights_db(DB)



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
    item.pop("analysis", None)
    item.pop("decisions", None)
    item.pop("review_draft", None)
    item.pop("source_path", None)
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
            with db() as conn:
                row = conn.execute(
                    """UPDATE jobs SET status='running', progress='Preparando trabajo', updated_at=?
                       WHERE id=(SELECT id FROM jobs WHERE status='queued' ORDER BY created_at, rowid LIMIT 1)
                       RETURNING *""", (now(),),
                ).fetchone()
            if row is None:
                worker_running = False
                return
        jid = row["id"]
        update = lambda message: save_job(jid, progress=message)
        try:
            source = resolve_job_source(row)
            if row["analysis"]:
                analysis = json.loads(row["analysis"])
            else:
                analysis = analyze_source(source, row["clip_count"] or TOP_N, update,
                                          lambda source_id: learning_prior(source, source_id), goal=row["goal"])
                save_job(jid, analysis=analysis, source_path=str(source))

            if row["review"] and row["decisions"] is None and analysis["candidates"]:
                save_job(jid, status="review", progress="Candidatos listos para revisar")
                continue
            if row["decisions"] is None:
                clips = analysis["candidates"]
            else:
                clips = json.loads(row["decisions"])["approved"]
            if clips:
                quality = row["quality"] if row["quality"] in QUALITY_PROFILES else "ultra"
                with db() as conn:
                    asset = conn.execute(
                        "SELECT id FROM rights_assets WHERE source_job_id=? ORDER BY created_at DESC LIMIT 1",
                        (jid,),
                    ).fetchone()
                    if asset:
                        active_grant = conn.execute(
                            """SELECT g.id FROM rights_grants g
                               JOIN rights_grant_assets ga ON ga.grant_id=g.id
                               WHERE ga.asset_id=? AND g.approval_status='ACTIVE'
                               LIMIT 1""",
                            (asset["id"],),
                        ).fetchone()
                        if not active_grant:
                            raise RuntimeError(
                                "Exportación comercial bloqueada: el asset no tiene una autorización activa."
                            )
                result = render_revision(source, jid, analysis, clips, update, quality)
                with db() as conn:
                    asset = conn.execute(
                        "SELECT id FROM rights_assets WHERE source_job_id=? ORDER BY created_at DESC LIMIT 1",
                        (jid,),
                    ).fetchone()
                    if asset:
                        grant = conn.execute(
                            """SELECT g.id,g.version FROM rights_grants g
                               JOIN rights_grant_assets ga ON ga.grant_id=g.id
                               WHERE ga.asset_id=? AND g.approval_status='ACTIVE'
                               ORDER BY g.updated_at DESC LIMIT 1""",
                            (asset["id"],),
                        ).fetchone()
                        if grant:
                            project = result.get("video") or jid
                            for item in result.get("items", []):
                                clip_file = item.get("file")
                                clip_id = item.get("clip_id")
                                if clip_file and clip_id:
                                    snapshot = json.dumps({
                                        "grant_id": grant["id"],
                                        "grant_version": grant["version"],
                                        "linked_at": now(),
                                    }, ensure_ascii=False)
                                    conn.execute(
                                        """INSERT OR REPLACE INTO rights_clip_links
                                           (id,source_asset_id,grant_id,grant_version,project,clip_file,
                                            clip_id,linked_at,rights_snapshot)
                                           VALUES (?,?,?,?,?,?,?,?,?)""",
                                        (uuid.uuid4().hex, asset["id"], grant["id"], grant["version"],
                                         project, clip_file, clip_id, now(), snapshot),
                                    )
            else:
                result = {key: analysis[key] for key in ("clips", "requested_clips", "selection_note", "stage_seconds")}
                if row["decisions"] is not None:
                    result["selection_note"] = "No se aprobó ningún candidato."
            save_job(jid, status="done", progress="Completado", result=result, error=None)
        except Exception as exc:
            logger.exception("Falló el trabajo %s", jid)
            save_job(jid, status="error", progress=str(exc).strip() or type(exc).__name__,
                     error=traceback.format_exc()[-4000:])


def start_worker():
    global worker_running
    with queue_lock:
        if worker_running:
            return
        worker_running = True
        threading.Thread(target=worker, daemon=True, name="viralclip-processing").start()


def enqueue(jid, path, clip_count=TOP_N, quality="ultra", review=False, goal="balanced"):
    with db() as conn:
        conn.execute("""INSERT INTO jobs
        (id, filename, status, progress, source_path, clip_count, quality, review, goal, created_at, updated_at)
        VALUES (?, ?, 'queued', 'En cola', ?, ?, ?, ?, ?, ?, ?)""",
        (jid, Path(path).name, str(path), clip_count, quality, int(review), goal, now(), now()))
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rights_assets'"
        ).fetchone():
            asset_id = uuid.uuid4().hex
            digest = file_digest(Path(path))
            conn.execute(
                """INSERT OR IGNORE INTO rights_assets
                   (id,creator_id,source_job_id,source_type,source_url,source_title,
                    source_description,original_filename,original_sha256,imported_at,status,
                    created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (asset_id, None, jid, "local_file", "", Path(path).stem,
                 "", Path(path).name, digest, now(), "PENDING_REVIEW", now(), now()),
            )
            conn.execute(
                """UPDATE rights_assets SET source_job_id=? WHERE original_sha256=? AND source_job_id IS NULL""",
                (jid, digest),
            )
    start_worker()


def resolve_job_source(row):
    location = Path(row["source_path"]) if row["source_path"] else None
    if location is not None and location.is_file():
        return location
    filename = Path(row["filename"]).name
    for directory in ("Archive", "Incoming"):
        source = DIRS[directory] / filename
        if source.is_file():
            return source
    matches = sorted(DIRS["Processing"].glob(f"*/{filename}"))
    if len(matches) == 1 and matches[0].is_file():
        return matches[0]
    raise FileNotFoundError("No se encontró el archivo original del trabajo.")


Quality = Literal["fast", "balanced", "ultra"]


EditorialGoal = Literal["balanced", "teach", "story", "discussion", "portfolio"]


class ProcessRequest(BaseModel):
    path: str = Field(min_length=1)
    clip_count: int = Field(default=TOP_N, ge=1, le=8)
    quality: Quality = "ultra"
    review: bool = False
    goal: EditorialGoal = "balanced"


class CandidateDecision(BaseModel):
    candidate_id: str
    variant_id: Literal["original", "extend_end", "tighten_start"] = "original"
    approved: bool = True
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    captions: str | None = Field(default=None, max_length=5000)
    framing: Literal["auto", "fit", "speaker", "fill"] = "auto"
    orientation: Literal["vertical", "horizontal", "both"] = "vertical"
    reason: str = Field(default="", max_length=250)
    reason_code: Literal["context", "hook", "framing", "captions", "interest", "other"] | None = None


class ReviewRequest(BaseModel):
    version: int | None = Field(default=None, ge=0)
    decisions: list[CandidateDecision] = Field(min_length=1, max_length=8)


class ReviewPreviewRequest(BaseModel):
    version: int = Field(ge=0)
    candidate_id: str = Field(min_length=1, max_length=128)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    framing: Literal["auto", "fit", "speaker", "fill"] = "auto"
    orientation: Literal["vertical", "horizontal"]
    captions: str | None = Field(default=None, max_length=5000)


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


@app.get("/api/health")
def health():
    return {"workspace": str(ROOT), "service": "viralclip"}


def queued_jobs():
    with db() as conn:
        return conn.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0]


@app.get("/api/status")
def status():
    ollama = False
    models = []
    try:
        response = requests.get(OLLAMA_URL.rsplit("/", 1)[0] + "/tags", timeout=2)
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
        "queue": queued_jobs(),
        "workspace": str(ROOT),
    }


@app.post("/api/process")
def submit(body: ProcessRequest):
    source = Path(body.path).resolve()
    if not source.is_file():
        raise HTTPException(404, "El archivo indicado no existe")
    jid = uuid.uuid4().hex[:12]
    enqueue(jid, source, body.clip_count, body.quality, body.review, body.goal)
    return {"job": jid}


@app.post("/api/upload")
def upload(file: UploadFile = File(...), clip_count: int = Form(TOP_N, ge=1, le=8),
           quality: Quality = Form("ultra"), review: bool = Form(False),
           goal: EditorialGoal = Form("balanced")):
    filename = Path(file.filename or "").name
    if Path(filename).suffix.lower() not in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}:
        raise HTTPException(400, "Formato de vídeo no admitido")
    if file.size is not None and not 0 < file.size <= MAX_VIDEO_BYTES:
        raise HTTPException(413, "El vídeo está vacío o excede el límite de carga.")
    jid = uuid.uuid4().hex[:12]
    source_dir = DIRS["Archive"] / jid
    source_dir.mkdir()
    destination = source_dir / filename
    temporary = source_dir / ".upload"
    written = 0
    try:
        with temporary.open("xb") as target:
            while chunk := file.file.read(1024 * 1024):
                written += len(chunk)
                if written > MAX_VIDEO_BYTES:
                    raise HTTPException(413, "El vídeo excede el límite de carga.")
                target.write(chunk)
        if not written:
            raise HTTPException(400, "El vídeo está vacío.")
        temporary.rename(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        source_dir.rmdir()
        raise
    enqueue(jid, destination, clip_count, quality, review, goal)
    return {"job": jid, "filename": filename}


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


def job_row(jid):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if row is None:
        raise HTTPException(404, "Trabajo no encontrado")
    return row


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str, review: bool = False):
    row = job_row(jid)
    if row["status"] == "error":
        with db() as conn:
            changed = conn.execute(
                """UPDATE jobs SET status='queued', progress='En cola', error=NULL, updated_at=?
                   WHERE id=? AND status='error'""", (now(), jid),
            ).rowcount
        if changed:
            start_worker()
            return {"job": jid}
    if row["status"] == "done":
        try:
            source = resolve_job_source(row)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        new_jid = uuid.uuid4().hex[:12]
        enqueue(new_jid, source, row["clip_count"] or TOP_N, row["quality"] or "ultra", review or row["review"], row["goal"])
        return {"job": new_jid}
    raise HTTPException(409, "El trabajo ya está activo o pendiente de revisión.")


def load_review_analysis(row):
    analysis = json.loads(row["analysis"])
    if any("variants" not in candidate for candidate in analysis["candidates"]):
        transcript = read_transcript(analysis["source_id"], analysis.get("transcript_key"))
        if transcript:
            segments = transcript["segments"]
            words = [word for segment in segments for word in segment["words"]]
            for candidate in analysis["candidates"]:
                if "variants" not in candidate:
                    candidate["variants"] = review_variants(candidate, segments, words)
    return analysis


@app.get("/api/jobs/{jid}/review")
def get_review(jid: str):
    row = job_row(jid)
    if row["status"] != "review":
        raise HTTPException(409, "El trabajo no está pendiente de revisión.")
    analysis = load_review_analysis(row)
    analysis["draft"] = json.loads(row["review_draft"]) if row["review_draft"] else []
    analysis["version"] = row["review_version"]
    analysis["preferences"] = observed_preferences(reviewed_sources(exclude_source=analysis["source_id"]))
    return analysis


def candidate_choices(analysis, body):
    candidates = {candidate["candidate_id"]: candidate for candidate in analysis["candidates"]}
    if {item.candidate_id for item in body.decisions} != candidates.keys() or len(body.decisions) != len(candidates):
        raise HTTPException(400, "Marca cada candidato una sola vez.")
    for decision in body.decisions:
        candidate = candidates[decision.candidate_id]
        variants = candidate.get("variants") or [{**candidate, "id": "original"}]
        variant = next((option for option in variants if option["id"] == decision.variant_id), None)
        if variant is None:
            raise HTTPException(400, "Esa versión no existe para este candidato.")
        start = variant["start"] if decision.start is None else decision.start
        end = variant["end"] if decision.end is None else decision.end
        if decision.approved and (end > analysis["speech_end"] + 0.5 or not 1 <= end - start <= 85):
            raise HTTPException(400, "Selecciona un rango válido de 1 a 85 segundos dentro del vídeo.")
        yield decision, candidate, start, end


@app.get("/api/jobs/{jid}/review/framing")
def check_review_framing(jid: str, start: float = Query(ge=0, allow_inf_nan=False),
                         end: float = Query(gt=0, allow_inf_nan=False)):
    row = job_row(jid)
    if row["status"] != "review":
        raise HTTPException(409, "El trabajo no está pendiente de revisión.")
    if not 1 <= end - start <= 85 or end > json.loads(row["analysis"])["speech_end"] + 0.5:
        raise HTTPException(400, "Selecciona un intervalo válido para comprobar el encuadre.")
    try:
        source = resolve_job_source(row)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return inspect_center_crop(source, start, end)


@app.put("/api/jobs/{jid}/review/draft")
def save_review_draft(jid: str, body: ReviewRequest):
    row = job_row(jid)
    if row["status"] != "review" or body.version != row["review_version"]:
        raise HTTPException(409, "La revisión cambió en otra ventana. Vuelve a abrirla.")
    analysis = load_review_analysis(row)
    list(candidate_choices(analysis, body))
    with db() as conn:
        changed = conn.execute(
            """UPDATE jobs SET review_draft=?, review_version=review_version+1, updated_at=?
               WHERE id=? AND status='review' AND review_version=?""",
            (json.dumps([item.model_dump() for item in body.decisions], ensure_ascii=False),
             now(), jid, body.version),
        ).rowcount
    if not changed:
        raise HTTPException(409, "La revisión cambió en otra ventana. Vuelve a abrirla.")
    return {"version": body.version + 1}


def prune_previews():
    cache = DIRS["Processing"] / "Previews"
    cutoff = time.time() - 7 * 86400
    for path in cache.glob("*.mp4"):
        if not re.fullmatch(r"[a-f0-9]{64}(?:\.partial)?\.mp4", path.name):
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass  # The preview may still be open; retry next start.


@app.get("/api/jobs/{jid}/preview")
def get_preview(jid: str, proxy: bool = False):
    row = job_row(jid)
    if row["status"] != "review":
        raise HTTPException(409, "La vista previa solo está disponible durante la revisión.")
    try:
        source = resolve_job_source(row)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not proxy and source.suffix.lower() in {".mp4", ".webm", ".m4v"}:
        return FileResponse(source)
    source_id = json.loads(row["analysis"])["source_id"]
    cache = DIRS["Processing"] / "Previews"
    cache.mkdir(parents=True, exist_ok=True)
    preview = cache / f"{source_id}.mp4"
    with preview_lock:
        if not preview.is_file():
            temporary = preview.with_suffix(".partial.mp4")
            try:
                subprocess.run(
                    ["ffmpeg", "-nostdin", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
                     "-vf", "scale=-2:480", "-c:v", "libx264", "-preset", "ultrafast",
                     "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac",
                     "-movflags", "+faststart", str(temporary)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800, check=True,
                )
                temporary.replace(preview)
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(422, "No se pudo generar una vista previa compatible.") from exc
            finally:
                temporary.unlink(missing_ok=True)
    return FileResponse(preview, media_type="video/mp4")


@app.post("/api/jobs/{jid}/review/preview")
def render_review_preview(jid: str, body: ReviewPreviewRequest):
    row = job_row(jid)
    if row["status"] != "review" or body.version != row["review_version"]:
        raise HTTPException(409, "La revisión cambió. Vuelve a abrirla antes de crear la vista previa.")
    analysis = load_review_analysis(row)
    if not any(candidate["candidate_id"] == body.candidate_id for candidate in analysis["candidates"]):
        raise HTTPException(404, "Candidato no encontrado.")
    if not 1 <= body.end - body.start <= 85 or body.end > analysis["speech_end"] + 0.5:
        raise HTTPException(400, "Selecciona un intervalo válido para la vista previa.")
    try:
        source = resolve_job_source(row)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    if file_digest(source) != analysis["source_id"]:
        raise HTTPException(409, "El vídeo original cambió desde el análisis. Vuelve a analizarlo.")
    transcript = read_transcript(analysis["source_id"], analysis.get("transcript_key"))
    if transcript is None:
        raise HTTPException(409, "La transcripción guardada no está disponible para crear la vista previa.")
    words = [word for segment in transcript["segments"] for word in segment["words"]]
    if body.captions is not None and len(body.captions.split()) != len(
        caption_words(words, body.start, body.end)
    ):
        raise HTTPException(400, "Para conservar la sincronía, corrige palabras sin agregar ni quitar ninguna.")

    dimensions = {
        "vertical": (540, 960),
        "horizontal": (960, 540),
    }[body.orientation]
    cache_key = hashlib.sha256(json.dumps(
        ["review-preview-v1", analysis["source_id"], body.start, body.end,
         body.framing, body.orientation, body.captions],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    cache = DIRS["Processing"] / "Previews"
    cache.mkdir(parents=True, exist_ok=True)
    preview = cache / f"{cache_key}.mp4"
    with preview_lock:
        if not preview.is_file():
            with tempfile.TemporaryDirectory(prefix=f".{cache_key[:12]}-", dir=cache) as directory:
                work = Path(directory)
                make_ass(words, body.start, body.end, work / "captions.ass",
                         replacement=body.captions, orientation=body.orientation)
                temporary = work / "preview.mp4"
                try:
                    render_vertical(
                        source, body.start, body.end, "captions.ass", temporary, cwd=work,
                        quality="fast", framing=body.framing, orientation=body.orientation,
                        output_dimensions=dimensions,
                    )
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    logger.warning("No se pudo crear la vista previa del trabajo %s: %s", jid, type(exc).__name__)
                    raise HTTPException(422, "No se pudo crear la vista previa. Revisa el formato y vuelve a intentarlo.") from exc
                if not temporary.is_file() or temporary.stat().st_size == 0:
                    raise HTTPException(422, "FFmpeg no generó una vista previa válida.")
                temporary.replace(preview)
    return FileResponse(preview, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/api/jobs/{jid}/review")
def approve_review(jid: str, body: ReviewRequest):
    row = job_row(jid)
    if row["status"] != "review":
        raise HTTPException(409, "La revisión ya no está pendiente.")
    analysis = load_review_analysis(row)
    approved, feedback = [], []
    for decision, candidate, start, end in candidate_choices(analysis, body):
        entry = {"candidate_id": decision.candidate_id, "approved": decision.approved,
                 "reason": decision.reason.strip(), "reason_code": decision.reason_code}
        feedback.append(entry)
        if not decision.approved:
            continue
        entry["edit"] = {"variant_id": decision.variant_id,
                         "start_delta": round(start - candidate["start"], 3),
                         "end_delta": round(end - candidate["end"], 3),
                         "framing": decision.framing, "captions_edited": decision.captions is not None}
        if decision.captions is not None:
            transcript = read_transcript(analysis["source_id"], analysis.get("transcript_key"))
            if transcript is None:
                raise HTTPException(409, "La transcripción guardada no está disponible para corregir subtítulos.")
            words = [word for segment in transcript["segments"] for word in segment["words"]]
            if len(decision.captions.split()) != len(caption_words(words, start, end)):
                raise HTTPException(400, "Para conservar la sincronía, corrige palabras sin agregar ni quitar ninguna.")
        title = (decision.title or candidate["title"]).strip() or candidate["title"]
        entry["edit"]["title_edited"] = title != candidate["title"]
        approved.append({key: value for key, value in candidate.items() if key not in {"variants", "words", "transcript"}} |
                        {"start": start, "end": end, "title": title,
                         "title_edited": title != candidate["title"], "captions": decision.captions,
                         "framing": decision.framing, "orientation": decision.orientation})
    elapsed = (datetime.now() - datetime.fromisoformat(row["created_at"])).total_seconds()
    with db() as conn:
        changed = conn.execute(
            """UPDATE jobs SET decisions=?, review_draft=NULL, status='queued', progress='Exportación en cola', updated_at=?
               WHERE id=? AND status='review' AND review_version=?""",
            (json.dumps({"approved": approved, "feedback": feedback,
                         "seconds_to_decision": max(elapsed, 0)}, ensure_ascii=False), now(), jid,
             row["review_version"] if body.version is None else body.version),
        ).rowcount
    if not changed:
        raise HTTPException(409, "La revisión ya se guardó.")
    start_worker()
    return {"job": jid, "approved": len(approved)}


@app.get("/api/library")
def library():
    items = []
    reports = DIRS["Exports"].glob("*/report.json")
    for report in sorted(reports, reverse=True):
        if report.parent.name.startswith("."):
            continue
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
            thumbnail = PurePosixPath(filename).with_suffix(".jpg").as_posix()
            if not (project / thumbnail).is_file():
                thumbnail = None
            with db() as conn:
                rights_link = conn.execute(
                    """SELECT source_asset_id, grant_id, grant_version FROM rights_clip_links
                       WHERE project=? AND clip_file=? AND clip_id=?""",
                    (project.name, filename, clip_id),
                ).fetchone()
            rights_status = "PENDIENTE"
            if rights_link:
                with db() as conn:
                    grant = conn.execute(
                        "SELECT approval_status, validity_end FROM rights_grants WHERE id=?",
                        (rights_link["grant_id"],),
                    ).fetchone()
                if not grant:
                    rights_status = "EN REVISIÓN"
                elif grant["approval_status"] == "ACTIVE":
                    rights_status = "AUTORIZADO"
                elif grant["approval_status"] in {"REVOKED", "REJECTED", "SUSPENDED"}:
                    rights_status = grant["approval_status"]
                elif grant["approval_status"] == "EXPIRED":
                    rights_status = "VENCIDO"
                else:
                    rights_status = "EN REVISIÓN"
            clips.append({
                **clip,
                "clip_id": clip_id,
                "rights_status": rights_status,
                "rights_asset_id": rights_link["source_asset_id"] if rights_link else None,
                "rights_grant_id": rights_link["grant_id"] if rights_link else None,
                "rights_grant_version": rights_link["grant_version"] if rights_link else None,
                "video_url": f"/api/media/{quote(project.name, safe='')}/{quote(filename, safe='/')}" if filename else None,
                "thumbnail_url": f"/api/media/{quote(project.name, safe='')}/{quote(thumbnail, safe='/')}" if thumbnail else None,
            })
        items.append({"project": project.name,
                      "source_filename": data.get("source_filename", project.name),
                      "clips": clips, "seconds": data.get("seconds", 0),
                      "requested_clips": data.get("requested_clips"),
                      "selection_note": data.get("selection_note"),
                      "stage_seconds": data.get("stage_seconds", {}),
                      "exported_at": data.get("exported_at"), "source_id": data.get("source_id")})
    return sorted(items, key=lambda item: item.get("exported_at") or "", reverse=True)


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
    if project_dir.parent != exports_root or project.startswith("."):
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
                "source_id": project_data.get("source_id"),
                "duration_seconds": round(duration, 1) if duration else None,
                "score": score,
                "signals": signals,
            })
    return clips


def current_performance_records(clips=None, exclude_project=None, exclude_filename=None,
                                exclude_source=None, comparable_only=False):
    clips = available_performance_clips() if clips is None else clips
    clip_index = {
        (clip["project"], clip["clip_file"], clip["clip_id"]): clip
        for clip in clips
        if clip["project"] != exclude_project
        and (not exclude_source or clip["source_id"] != exclude_source)
        and (clip["source_id"] or clip["source_filename"] != exclude_filename)
    }
    with db() as conn:
        if comparable_only:
            rows = conn.execute("""
                WITH published AS (
                  SELECT project, clip_file, clip_id,
                         CASE platform WHEN 'youtube' THEN 'youtube_shorts'
                                       WHEN 'instagram' THEN 'instagram_reels' ELSE platform END AS platform,
                         MIN(published_at) AS published_at
                  FROM publishing_jobs WHERE status='published' AND published_at IS NOT NULL
                  GROUP BY project, clip_file, clip_id, platform HAVING COUNT(*)=1
                ), comparable AS (
                  SELECT s.*, ROW_NUMBER() OVER (
                    PARTITION BY s.project, s.clip_file, s.clip_id, s.platform
                    ORDER BY ABS(julianday(s.measured_on)-julianday(date(p.published_at))-7), s.measured_on DESC
                  ) AS preference
                  FROM performance_snapshots AS s JOIN published AS p
                  USING(project, clip_file, clip_id, platform)
                  WHERE julianday(s.measured_on)-julianday(date(p.published_at)) BETWEEN 5 AND 9
                ) SELECT * FROM comparable WHERE preference=1
            """).fetchall()
        else:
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


def reviewed_sources(exclude_source=None):
    with db() as conn:
        rows = conn.execute(
            """SELECT analysis, decisions, created_at, updated_at FROM jobs
               WHERE decisions IS NOT NULL AND analysis IS NOT NULL ORDER BY rowid DESC"""
        ).fetchall()
    by_source = {}
    for row in rows:
        analysis, decisions = json.loads(row["analysis"]), json.loads(row["decisions"])
        if analysis["source_id"] != exclude_source:
            by_source.setdefault(analysis["source_id"], (analysis, decisions))
    return list(by_source.values())


def learning_prior(source, source_id):
    try:
        records = current_performance_records(exclude_filename=source.name, exclude_source=source_id,
                                              comparable_only=True)
        cohorts = {}
        for platform in ("tiktok", "youtube_shorts", "instagram_reels"):
            for key, observation in performance_learning_prior(
                [record for record in records if record["platform"] == platform]
            ).items():
                cohorts.setdefault(key, []).append(observation)
        prior = {
            key: min(group, key=lambda item: item["strength"])
            for key, group in cohorts.items() if len({item["direction"] for item in group}) == 1
        }
        return {**editorial_learning_prior(reviewed_sources(source_id)), **prior}
    except (OSError, sqlite3.Error, ValueError):
        logger.warning("No se pudo cargar el historial de aprendizaje.")
        return {}


def save_performance_entry(conn, entry):
    key = (entry["project"], entry["clip_file"], entry["clip_id"], entry["platform"])
    exists = conn.execute(
        """SELECT 1 FROM clip_performance
           WHERE project=? AND clip_file=? AND clip_id=? AND platform=?""",
        key,
    ).fetchone() is not None
    conn.execute(
        """INSERT INTO performance_snapshots
           (project, clip_file, clip_id, platform, measured_on, views, likes, comments, shares, saves,
            average_watch_seconds, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(project, clip_file, clip_id, platform, measured_on) DO UPDATE SET
              views=excluded.views, likes=excluded.likes, comments=excluded.comments,
              shares=excluded.shares, saves=excluded.saves,
              average_watch_seconds=excluded.average_watch_seconds, updated_at=excluded.updated_at""",
        (*key, entry["measured_on"].isoformat(), entry["views"], entry["likes"], entry["comments"],
         entry["shares"], entry["saves"], entry["average_watch_seconds"], now()),
    )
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
             updated_at=excluded.updated_at
           WHERE excluded.measured_on >= clip_performance.measured_on""",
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
    reviews = reviewed_sources()
    accepted = sum(len(decisions["approved"]) for _, decisions in reviews)
    candidates = sum(len(decisions["feedback"]) for _, decisions in reviews)
    elapsed = [decisions["seconds_to_decision"] for _, decisions in reviews
               if decisions.get("seconds_to_decision") is not None and decisions["approved"]]
    return {
        "editorial": {"sources": len(reviews), "accepted": accepted, "candidates": candidates,
                      "median_seconds_to_approval": round(median(elapsed)) if elapsed else None,
                      "preferences": observed_preferences(reviews),
                      "quality": review_quality_summary(reviews)},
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
    profile_id: str = Field(min_length=1, max_length=64)
    connections: dict[str, str] = Field(default_factory=dict)


class NicheProfileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    destinations: dict[str, str] = Field(default_factory=dict)


class PublishingAccountLabelRequest(BaseModel):
    label: str = Field(min_length=1, max_length=100)


def publishing_credentials(platform):
    with db() as conn:
        row = conn.execute(
            "SELECT credentials FROM publishing_config WHERE platform=?",
            (platform,),
        ).fetchone()
    return unprotect_json(row["credentials"]) if row else None


def publishing_account(platform, connection_id):
    with db() as conn:
        return conn.execute(
            "SELECT * FROM publishing_accounts WHERE platform=? AND connection_id=?",
            (platform, connection_id),
        ).fetchone()


def publishing_profiles(conn):
    profiles = conn.execute(
        "SELECT id, name, created_at, updated_at FROM publishing_profiles ORDER BY name COLLATE NOCASE"
    ).fetchall()
    destinations = conn.execute(
        "SELECT profile_id, platform, connection_id FROM publishing_profile_accounts"
    ).fetchall()
    by_profile = {}
    for row in destinations:
        by_profile.setdefault(row["profile_id"], {})[row["platform"]] = row["connection_id"]
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "destinations": by_profile.get(row["id"], {}),
        }
        for row in profiles
    ]


def validated_profile_destinations(conn, destinations):
    if set(destinations) - set(PROVIDERS):
        raise HTTPException(400, "El perfil contiene una plataforma no admitida.")
    for platform, connection_id in destinations.items():
        account = conn.execute(
            "SELECT 1 FROM publishing_accounts WHERE platform=? AND connection_id=?",
            (platform, connection_id),
        ).fetchone()
        if account is None:
            raise HTTPException(400, f"La cuenta seleccionada de {PUBLISHING_LABELS[platform]} ya no está conectada.")
    return destinations


def publishing_job_dict(row):
    item = dict(row)
    pending = item["status"] in {"uncertain", "interrupted"}
    item["can_reconcile"] = bool(item.pop("remote_session", None)) and pending
    item["can_close_unconfirmed"] = pending and bool(item["connection_id"])
    item.pop("file_digest", None)
    item.pop("connection_id", None)
    item.pop("profile_id", None)
    item["platform_label"] = PUBLISHING_LABELS[item["platform"]]
    return item


@app.get("/api/publishing")
def get_publishing():
    with db() as conn:
        accounts = {}
        for row in conn.execute(
            "SELECT platform, username, label, privacy_options, connected_at, connection_id "
            "FROM publishing_accounts ORDER BY platform, label COLLATE NOCASE"
        ).fetchall():
            accounts.setdefault(row["platform"], []).append({
                "platform": row["platform"],
                "username": row["username"],
                "label": row["label"],
                "privacy_options": json.loads(row["privacy_options"]),
                "connected_at": row["connected_at"],
                "connection_id": row["connection_id"],
            })
        configured = {
            row["platform"] for row in conn.execute(
                "SELECT platform FROM publishing_config"
            ).fetchall()
        }
        jobs = conn.execute(
            "SELECT * FROM publishing_jobs ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
        profiles = publishing_profiles(conn)
    providers = []
    for platform in PROVIDERS:
        provider_accounts = accounts.get(platform, [])
        providers.append({
            "platform": platform,
            "label": PUBLISHING_LABELS[platform],
            "configured": platform in configured,
            "connected": bool(provider_accounts),
            "accounts": provider_accounts,
            "callback_url": callback_url(platform),
        })
    return {
        "providers": providers,
        "profiles": profiles,
        "clips": available_performance_clips(),
        "jobs": [publishing_job_dict(row) for row in jobs],
    }

@app.post("/api/publishing/profiles")
def create_publishing_profile(body: NicheProfileRequest):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Escribe un nombre para el perfil.")
    profile_id = uuid.uuid4().hex
    timestamp = now()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM publishing_profiles WHERE name=? COLLATE NOCASE",
            (name,),
        ).fetchone():
            raise HTTPException(409, "Ya existe un perfil con ese nombre.")
        destinations = validated_profile_destinations(conn, body.destinations)
        conn.execute(
            "INSERT INTO publishing_profiles(id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (profile_id, name, timestamp, timestamp),
        )
        conn.executemany(
            """INSERT INTO publishing_profile_accounts
               (profile_id, platform, connection_id) VALUES (?, ?, ?)""",
            [(profile_id, platform, connection_id) for platform, connection_id in destinations.items()],
        )
    return {"id": profile_id, "name": name, "destinations": destinations}


@app.put("/api/publishing/profiles/{profile_id}")
def update_publishing_profile(profile_id: str, body: NicheProfileRequest):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Escribe un nombre para el perfil.")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        profile = conn.execute(
            "SELECT 1 FROM publishing_profiles WHERE id=?",
            (profile_id,),
        ).fetchone()
        if profile is None:
            raise HTTPException(404, "No se encontró ese perfil.")
        if conn.execute(
            "SELECT 1 FROM publishing_profiles WHERE name=? COLLATE NOCASE AND id<>?",
            (name, profile_id),
        ).fetchone():
            raise HTTPException(409, "Ya existe un perfil con ese nombre.")
        destinations = validated_profile_destinations(conn, body.destinations)
        conn.execute(
            "UPDATE publishing_profiles SET name=?, updated_at=? WHERE id=?",
            (name, now(), profile_id),
        )
        conn.execute(
            "DELETE FROM publishing_profile_accounts WHERE profile_id=?",
            (profile_id,),
        )
        conn.executemany(
            """INSERT INTO publishing_profile_accounts
               (profile_id, platform, connection_id) VALUES (?, ?, ?)""",
            [(profile_id, platform, connection_id) for platform, connection_id in destinations.items()],
        )
    return {"id": profile_id, "name": name, "destinations": destinations}


@app.delete("/api/publishing/profiles/{profile_id}")
def delete_publishing_profile(profile_id: str):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM publishing_profiles WHERE id=?",
            (profile_id,),
        ).fetchone() is None:
            raise HTTPException(404, "No se encontró ese perfil.")
        conn.execute(
            "DELETE FROM publishing_profile_accounts WHERE profile_id=?",
            (profile_id,),
        )
        conn.execute("DELETE FROM publishing_profiles WHERE id=?", (profile_id,))
    return {"deleted": True}


@app.get("/api/publishing/jobs")
def get_publishing_jobs():
    with db() as conn:
        jobs = conn.execute(
            "SELECT * FROM publishing_jobs ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return [publishing_job_dict(row) for row in jobs]


@app.patch("/api/publishing/accounts/{connection_id}")
def rename_publishing_account(connection_id: str, body: PublishingAccountLabelRequest):
    label = body.label.strip()
    if not label:
        raise HTTPException(400, "Escribe un nombre para la cuenta.")
    with db() as conn:
        changed = conn.execute(
            "UPDATE publishing_accounts SET label=? WHERE connection_id=?",
            (label, connection_id),
        ).rowcount
    if not changed:
        raise HTTPException(404, "No se encontró esa cuenta.")
    return {"saved": True, "connection_id": connection_id, "label": label}


@app.delete("/api/publishing/accounts/{connection_id}")
def disconnect_publishing_account(connection_id: str):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute(
            "SELECT platform FROM publishing_accounts WHERE connection_id=?",
            (connection_id,),
        ).fetchone()
        if account is None:
            raise HTTPException(404, "No se encontró esa cuenta.")
        assigned = conn.execute(
            "SELECT 1 FROM publishing_profile_accounts WHERE connection_id=? LIMIT 1",
            (connection_id,),
        ).fetchone()
        if assigned:
            raise HTTPException(409, "Quita esta cuenta de sus perfiles de nicho antes de desconectarla.")
        active = conn.execute(
            """SELECT 1 FROM publishing_jobs WHERE connection_id=?
               AND status IN ('queued','uploading','uncertain','interrupted') LIMIT 1""",
            (connection_id,),
        ).fetchone()
        if active:
            raise HTTPException(409, "Esta cuenta tiene una publicación pendiente; resuélvela antes de desconectarla.")
        conn.execute("DELETE FROM publishing_accounts WHERE connection_id=?", (connection_id,))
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
        if conn.execute(
            "SELECT 1 FROM publishing_accounts WHERE platform=? LIMIT 1",
            (platform,),
        ).fetchone():
            raise HTTPException(409, "Desconecta primero las cuentas de esta plataforma.")
        conn.execute("DELETE FROM publishing_config WHERE platform=?", (platform,))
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
            "DELETE FROM publishing_oauth_states WHERE state=? AND platform=? RETURNING verifier, created_at",
            (state, platform),
        ).fetchone()
        if row is None or int(time.time()) - row["created_at"] > 600:
            expired = True
        else:
            expired = False
    if expired:
        raise HTTPException(400, "La autorización expiró o no coincide. Vuelve a conectar la cuenta.")
    try:
        verifier = unprotect_json(row["verifier"])["verifier"]
        credentials = publishing_credentials(platform)
        if credentials is None:
            raise PublishingError("Las credenciales de desarrollador ya no están configuradas.")
        accounts = exchange_accounts(platform, credentials, code, verifier)
        if not accounts:
            raise PublishingError("La plataforma no devolvió una cuenta conectable.")
        with db() as conn:
            for account in accounts:
                account_id = account.get("account_id")
                access_token = account.get("access_token")
                username = account.get("username")
                if not account_id or not access_token or not username:
                    raise PublishingError("La plataforma no devolvió una cuenta conectable.")
                existing = None
                if platform != "youtube":
                    existing = conn.execute(
                        """SELECT connection_id, username, label FROM publishing_accounts
                           WHERE platform=? AND account_id=?""",
                        (platform, account_id),
                    ).fetchone()
                if existing:
                    connection_id = existing["connection_id"]
                    label = username if existing["label"] == existing["username"] else existing["label"]
                    conn.execute(
                        """UPDATE publishing_accounts
                           SET username=?, label=?, privacy_options=?, credentials=?,
                               connected_at=?, expires_at=?
                           WHERE connection_id=?""",
                        (
                            username,
                            label,
                            json.dumps(account.get("privacy_options", [])),
                            protect_json(account),
                            now(),
                            int(account.get("expires_at", 0)),
                            connection_id,
                        ),
                    )
                else:
                    connection_id = uuid.uuid4().hex
                    if platform == "youtube":
                        count = conn.execute(
                            "SELECT COUNT(*) FROM publishing_accounts WHERE platform='youtube'"
                        ).fetchone()[0]
                        label = f"Canal de YouTube {count + 1}"
                    else:
                        label = username
                    conn.execute(
                        """INSERT INTO publishing_accounts
                           (connection_id, platform, account_id, username, label,
                            privacy_options, credentials, connected_at, expires_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            connection_id,
                            platform,
                            account_id,
                            username,
                            label,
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


@tunnel_app.get("/api/publishing/oauth/instagram/callback")
def meta_oauth_callback(state: str, code: str | None = None, error: str | None = None):
    result = complete_publishing_oauth("instagram", state, code, error)
    return RedirectResponse(CALLBACK_BASE_URL + result.headers["location"], status_code=303)


@tunnel_app.get("/api/publishing/instagram/webhook")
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


@tunnel_app.post("/api/publishing/instagram/webhook")
@app.post("/api/publishing/instagram/webhook")
async def receive_instagram_webhook(request: Request):
    credentials = publishing_credentials("instagram")
    if credentials is None or not credentials.get("app_secret"):
        raise HTTPException(503, "Configura primero la aplicación de Meta en ViralClip.")
    signature = request.headers.get("x-hub-signature-256", "")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 1024 * 1024:
            raise HTTPException(413, "Evento demasiado grande.")
        body.extend(chunk)
    if not valid_meta_webhook_signature(signature, body, credentials["app_secret"]):
        raise HTTPException(403, "Firma del webhook de Meta no válida.")
    return {"received": True}


def publication_context(row):
    account = publishing_account(row["platform"], row["connection_id"])
    if not account or not row["connection_id"]:
        raise PublishingError("La cuenta aprobada ya no está conectada. Revisa y autoriza de nuevo.")
    credentials = publishing_credentials(row["platform"])
    if credentials is None:
        raise PublishingError("Las credenciales de desarrollador ya no están configuradas.")
    original = unprotect_json(account["credentials"])
    token = refresh_tokens(row["platform"], credentials, original)
    if token is not original:
        with db() as conn:
            changed = conn.execute(
                """UPDATE publishing_accounts SET credentials=?, expires_at=?
                   WHERE platform=? AND connection_id=?""",
                (protect_json(token), int(token["expires_at"]), row["platform"], row["connection_id"]),
            ).rowcount
        if not changed:
            raise PublishingError("La cuenta cambió durante la renovación del permiso.")
    return credentials, token


def publishing_worker():
    global publishing_worker_running
    while True:
        with publishing_queue_lock:
            if not publishing_queue:
                publishing_worker_running = False
                return
            job_id = publishing_queue.pop(0)
            publishing_worker_running = True
        attempted = False
        try:
            with db() as conn:
                row = conn.execute("SELECT * FROM publishing_jobs WHERE id=? AND status='queued'", (job_id,)).fetchone()
            if row is None:
                continue
            clip = current_performance_clip(row["project"], row["clip_file"], row["clip_id"])
            _, _, clip_path = performance_clip_path(row["project"], row["clip_file"])
            if file_digest(clip_path) != row["file_digest"]:
                raise PublishingError("El archivo cambió después de aprobarse. Revisa la versión antes de publicar.")
            rights_decision = evaluate_clip_rights(
                row["project"],
                row["clip_file"],
                row["clip_id"],
                row["platform"],
                destination_account=row["connection_id"] or "",
                use_context="PAID_ADVERTISING" if (
                    row["brand_content_toggle"] or row["brand_organic_toggle"]
                ) else "AGENCY_CHANNEL",
            )
            if rights_decision["result"] != "ALLOWED":
                raise PublishingError(
                    f"Publicación bloqueada por derechos: {rights_decision['description']}"
                )
            credentials, token = publication_context(row)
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
            attempted = True
            remote_id, _ = upload_video(
                row["platform"],
                credentials,
                token,
                clip_path,
                row["title"],
                row["caption"],
                row["privacy"],
                brand_content_toggle=bool(row["brand_content_toggle"]),
                brand_organic_toggle=bool(row["brand_organic_toggle"]),
                checkpoint=lambda session: save_publishing_job(job_id, remote_session=protect_json(session)),
                session=unprotect_json(row["remote_session"]) if row["remote_session"] else None,
            )
            save_publishing_job(job_id, status="published", remote_id=remote_id, error=None, remote_session=None, published_at=now())
        except Exception as exc:
            with db() as conn:
                state = conn.execute("SELECT remote_session FROM publishing_jobs WHERE id=?", (job_id,)).fetchone()
            uncertain = bool(state and state["remote_session"]) or (attempted and isinstance(exc, requests.RequestException))
            detail = ("No hay confirmación remota. Verifica el estado antes de volver a enviar."
                      if uncertain else str(exc).strip() or type(exc).__name__)
            logger.warning("Publicación %s: %s", job_id, type(exc).__name__)
            save_publishing_job(job_id, status="uncertain" if uncertain else "failed", error=detail[:1000])


def dispatch_publications(ids):
    global publishing_worker_running
    if not ids:
        return
    with publishing_queue_lock:
        publishing_queue.extend(ids)
        if publishing_worker_running:
            return
        publishing_worker_running = True
        threading.Thread(target=publishing_worker, daemon=True).start()


@app.post("/api/publishing/jobs/{job_id}/reconcile")
def reconcile_publication(job_id: str, resume_youtube: bool = False):
    with db() as conn:
        row = conn.execute("SELECT * FROM publishing_jobs WHERE id=?", (job_id,)).fetchone()
    if not row or row["status"] not in {"uncertain", "interrupted"} or not row["remote_session"]:
        raise HTTPException(409, "No hay una sesión pendiente que se pueda verificar.")
    try:
        _, token = publication_context(row)
        session = unprotect_json(row["remote_session"])
        platform = row["platform"]
        outcome, remote_id = "uncertain", None
        if platform == "tiktok":
            state = tiktok_status(token, session["id"])
            if state == "PUBLISH_COMPLETE":
                outcome, remote_id = "published", session["id"]
            elif state == "FAILED":
                outcome = "failed"
        elif platform == "instagram":
            state = instagram_status(token, session["id"], session["version"])
            if state == "PUBLISHED":
                outcome = "published"
            elif state in {"ERROR", "EXPIRED"}:
                outcome = "failed"
        else:
            response = youtube_session_status(session["url"], session["size"])
            if response.status_code in (200, 201):
                outcome, remote_id = "published", youtube_video_id(response)
            elif response.status_code == 308 and resume_youtube:
                outcome = "queued"
    except (PublishingError, OSError, KeyError, ValueError) as exc:
        raise HTTPException(409, "No se pudo verificar la entrega con la cuenta original.") from exc
    with db() as conn:
        changed = conn.execute(
            """UPDATE publishing_jobs SET status=?, remote_id=?, error=?, updated_at=?,
                                           published_at=COALESCE(published_at, ?)
               WHERE id=? AND status=?""",
            (outcome, remote_id, None if outcome in {"published", "queued"} else
             "La plataforma no confirmó una publicación.", now(), None, job_id, row["status"]),
        ).rowcount
    if not changed:
        raise HTTPException(409, "El estado ya cambió. Actualiza el historial.")
    if outcome == "queued":
        dispatch_publications([job_id])
    return {"status": outcome}


class CloseUnconfirmed(BaseModel):
    verified_absent: Literal[True]


@app.post("/api/publishing/jobs/{job_id}/close-unconfirmed")
def close_unconfirmed(job_id: str, body: CloseUnconfirmed):
    with db() as conn:
        changed = conn.execute(
            """UPDATE publishing_jobs SET status='failed', error=?, updated_at=?
               WHERE id=? AND status IN ('uncertain','interrupted')""",
            ("El usuario verificó que no se publicó.", now(), job_id),
        ).rowcount
    if not changed:
        raise HTTPException(409, "La entrega ya no está pendiente.")
    return {"status": "failed"}


def save_publishing_job(job_id, **changes):
    changes["updated_at"] = now()
    columns = ", ".join(f"{key}=?" for key in changes)
    with db() as conn:
        conn.execute(
            f"UPDATE publishing_jobs SET {columns} WHERE id=?",
            [*changes.values(), job_id],
        )


def evaluate_clip_rights(project, clip_file, clip_id, platform,
                        destination_account="", use_context="AGENCY_CHANNEL"):
    with db() as conn:
        has_rights_assets = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rights_assets'"
        ).fetchone()
        asset_count = (
            conn.execute("SELECT COUNT(*) FROM rights_assets").fetchone()[0]
            if has_rights_assets else 0
        )
        link = conn.execute(
            """SELECT source_asset_id, grant_id FROM rights_clip_links
               WHERE project=? AND clip_file=? AND clip_id=?""",
            (project, clip_file, clip_id),
        ).fetchone()
    if asset_count == 0:
        return {
            "result": "ALLOWED",
            "reason_code": None,
            "description": "Compatibilidad temporal: aún no existen assets registrados.",
        }
    if not link:
        return {
            "result": "DENIED",
            "reason_code": "CLIP_NOT_LINKED",
            "description": "El clip no está vinculado a un asset ni a una autorización.",
        }
    policy = RightsPolicyService(DB)
    decision = policy.evaluate(
        asset_id=link["source_asset_id"],
        grant_id=link["grant_id"],
        platform=platform,
        action="publish",
        use_context=use_context,
        destination_account=destination_account,
        territory="CO",
    )
    return decision


@app.post("/api/publishing/publish")
def publish_approved_clip(body: PublishRequest):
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
    current_performance_clip(body.project, body.clip_file, body.clip_id)
    _, relative_file, path = performance_clip_path(body.project, body.clip_file)
    digest = file_digest(path)

    rights_context = "PAID_ADVERTISING" if (
        body.brand_content_toggle or body.brand_organic_toggle
    ) else "AGENCY_CHANNEL"
    rights_decisions = {}
    for platform in body.platforms:
        connection_id = body.connections.get(platform, "")
        decision = evaluate_clip_rights(
            body.project,
            relative_file.as_posix(),
            body.clip_id,
            platform,
            destination_account=connection_id,
            use_context=rights_context,
        )
        rights_decisions[platform] = decision
        if decision["result"] != "ALLOWED":
            raise HTTPException(
                409,
                f"Publicación bloqueada: {decision['description']}",
            )

    if set(body.connections) != set(body.platforms):
        raise HTTPException(400, "Confirma una cuenta concreta para cada plataforma seleccionada.")

    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        profile = conn.execute(
            "SELECT id, name FROM publishing_profiles WHERE id=?",
            (body.profile_id,),
        ).fetchone()
        if profile is None:
            raise HTTPException(409, "El perfil de nicho ya no existe. Revisa los destinos.")
        profile_destinations = {
            row["platform"]: row["connection_id"]
            for row in conn.execute(
                "SELECT platform, connection_id FROM publishing_profile_accounts WHERE profile_id=?",
                (body.profile_id,),
            ).fetchall()
        }
        accounts = {}
        for platform in body.platforms:
            connection_id = body.connections[platform]
            if profile_destinations.get(platform) != connection_id:
                raise HTTPException(409, "El perfil o sus cuentas cambiaron. Revisa los destinos antes de confirmar.")
            account = conn.execute(
                """SELECT connection_id, privacy_options, label FROM publishing_accounts
                   WHERE platform=? AND connection_id=?""",
                (platform, connection_id),
            ).fetchone()
            if account is None:
                raise HTTPException(409, f"La cuenta de {PUBLISHING_LABELS[platform]} ya no está conectada.")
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
            accounts[platform] = (privacy, connection_id, account["label"])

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
                    or row["clip_file"] != relative_file.as_posix()
                    or row["clip_id"] != body.clip_id
                    or row["title"] != body.title.strip()
                    or row["caption"] != body.caption.strip()
                    or row["privacy"] != accounts[row["platform"]][0]
                    or row["profile_id"] != body.profile_id
                    or row["connection_id"] != accounts[row["platform"]][1]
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

        for platform, (_, connection_id, _) in accounts.items():
            active = conn.execute(
                """SELECT 1 FROM publishing_jobs
                   WHERE project=? AND clip_file=? AND clip_id=? AND platform=? AND connection_id=?
                     AND (status IN ('queued','uploading','uncertain')
                          OR (status='interrupted' AND connection_id IS NOT NULL))
                   LIMIT 1""",
                (body.project, relative_file.as_posix(), body.clip_id, platform, connection_id),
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
                    brand_content_toggle, brand_organic_toggle, connection_id, file_digest,
                    profile_id, profile_name, destination_label)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    body.request_id,
                    platform,
                    body.project,
                    PurePosixPath(body.clip_file).as_posix(),
                    body.clip_id,
                    body.title.strip(),
                    body.caption.strip(),
                    accounts[platform][0],
                    now(),
                    now(),
                    int(body.brand_content_toggle if platform == "tiktok" else False),
                    int(body.brand_organic_toggle if platform == "tiktok" else False),
                    accounts[platform][1], digest,
                    body.profile_id, profile["name"], accounts[platform][2],
                ),
            )
            created.append(job_id)
    dispatch_publications(created)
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
    if project_dir.parent != exports_root or project.startswith("."):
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

    with db() as conn:
        delivery = conn.execute(
            """SELECT 1 FROM publishing_jobs WHERE project=? AND clip_file=?
               AND status IN ('queued','uploading','uncertain') LIMIT 1""",
            (project, relative_path.as_posix()),
        ).fetchone()
    if delivery:
        raise HTTPException(409, "Resuelve la entrega pendiente antes de eliminar el archivo.")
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
    if project_dir.parent != exports_root or project.startswith("."):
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