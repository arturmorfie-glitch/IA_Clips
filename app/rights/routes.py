from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import ValidationError

from .models import (
    AssetCreate, CreatorCreate, EvaluateRequest, GrantCreate,
    GrantTransition, HolderCreate, RepresentativeCreate,
)
from .policy import RightsPolicyService


router = APIRouter(prefix="/api/rights", tags=["rights"])
_active_db_path: Path | None = None
_active_policy: RightsPolicyService | None = None


class ClosingConnection(sqlite3.Connection):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False


def configure_rights_db(db_path: Path):
    global _active_db_path
    _active_db_path = db_path
    if _active_policy is not None:
        _active_policy.db_path = db_path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_router(db_path: Path, evidence_dir: Path):
    configure_rights_db(db_path)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    global _active_policy
    policy = RightsPolicyService(db_path)
    _active_policy = policy

    def conn():
        active_path = _active_db_path or db_path
        item = sqlite3.connect(str(active_path), timeout=30, factory=ClosingConnection)
        item.row_factory = sqlite3.Row
        item.execute("PRAGMA foreign_keys=ON")
        return item

    def audit(conn, event_type, entity_type, entity_id, actor="Operador local", details=None):
        conn.execute(
            """INSERT INTO rights_audit_events
               (id,event_type,entity_type,entity_id,actor,details,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (uuid.uuid4().hex, event_type, entity_type, entity_id, actor,
             json.dumps(details or {}, ensure_ascii=False), utc_now()),
        )

    @router.get("/dashboard")
    def dashboard():
        with conn() as database:
            now = utc_now()
            counts = {
                "creators": database.execute("SELECT COUNT(*) FROM rights_creators").fetchone()[0],
                "active_grants": database.execute("SELECT COUNT(*) FROM rights_grants WHERE approval_status='ACTIVE'").fetchone()[0],
                "pending_grants": database.execute("SELECT COUNT(*) FROM rights_grants WHERE approval_status='PENDING_REVIEW'").fetchone()[0],
                "revoked_grants": database.execute("SELECT COUNT(*) FROM rights_grants WHERE approval_status='REVOKED'").fetchone()[0],
                "expired_grants": database.execute("SELECT COUNT(*) FROM rights_grants WHERE approval_status='EXPIRED'").fetchone()[0],
                "assets": database.execute("SELECT COUNT(*) FROM rights_assets").fetchone()[0],
                "authorized_assets": database.execute(
                    """SELECT COUNT(DISTINCT ga.asset_id) FROM rights_grant_assets ga
                       JOIN rights_grants g ON g.id=ga.grant_id
                       WHERE g.approval_status='ACTIVE'"""
                ).fetchone()[0],
            }
            expiring = database.execute(
                """SELECT id,title,validity_end FROM rights_grants
                   WHERE approval_status='ACTIVE' AND validity_end IS NOT NULL
                   AND validity_end >= ? ORDER BY validity_end LIMIT 10""",
                (now,),
            ).fetchall()
        return {**counts, "expiring": [dict(row) for row in expiring]}

    @router.post("/creators", status_code=201)
    def create_creator(body: CreatorCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            database.execute(
                """INSERT INTO rights_creators
                   (id,display_name,legal_name,creator_type,description,country,
                    preferred_language,primary_contact,email,phone,notes,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.display_name, body.legal_name, body.creator_type, body.description,
                 body.country, body.preferred_language, body.primary_contact, body.email,
                 body.phone, body.notes, "ACTIVE", timestamp, timestamp),
            )
            audit(database, "CREATOR_CREATED", "creator", item_id)
        return {"id": item_id}

    @router.get("/creators")
    def creators():
        with conn() as database:
            rows = database.execute(
                """SELECT c.*, COUNT(g.id) AS grant_count
                   FROM rights_creators c LEFT JOIN rights_grants g ON g.creator_id=c.id
                   GROUP BY c.id ORDER BY c.display_name COLLATE NOCASE"""
            ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/creators/{item_id}")
    def creator_detail(item_id: str):
        with conn() as database:
            row = database.execute("SELECT * FROM rights_creators WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Creador no encontrado.")
            reps = database.execute("SELECT * FROM rights_representatives WHERE creator_id=?", (item_id,)).fetchall()
            assets = database.execute("SELECT * FROM rights_assets WHERE creator_id=?", (item_id,)).fetchall()
            grants = database.execute("SELECT * FROM rights_grants WHERE creator_id=?", (item_id,)).fetchall()
            audit_rows = database.execute(
                "SELECT * FROM rights_audit_events WHERE entity_id=? ORDER BY created_at DESC",
                (item_id,),
            ).fetchall()
        return {"creator": dict(row), "representatives": [dict(r) for r in reps],
                "assets": [dict(r) for r in assets], "grants": [dict(r) for r in grants],
                "history": [dict(r) for r in audit_rows]}

    @router.post("/representatives", status_code=201)
    def create_representative(body: RepresentativeCreate):
        with conn() as database:
            if not database.execute("SELECT 1 FROM rights_creators WHERE id=?", (body.creator_id,)).fetchone():
                raise HTTPException(404, "Creador no encontrado.")
            item_id = uuid.uuid4().hex
            timestamp = utc_now()
            database.execute(
                """INSERT INTO rights_representatives
                   (id,creator_id,name,organization,role,email,phone,social_profiles,
                    authority_status,authority_scope,authority_start,authority_end,
                    verification_notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.creator_id, body.name, body.organization, body.role, body.email,
                 body.phone, "{}", body.authority_status, body.authority_scope,
                 body.authority_start.isoformat() if body.authority_start else None,
                 body.authority_end.isoformat() if body.authority_end else None,
                 body.verification_notes, timestamp, timestamp),
            )
            audit(database, "REPRESENTATIVE_CREATED", "representative", item_id)
        return {"id": item_id}

    @router.get("/representatives")
    def representatives():
        with conn() as database:
            rows = database.execute("SELECT * FROM rights_representatives ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    @router.post("/holders", status_code=201)
    def create_holder(body: HolderCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            database.execute(
                """INSERT INTO rights_holders
                   (id,holder_type,name,legal_name,country,contact,identification_reference,
                    notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.holder_type, body.name, body.legal_name, body.country,
                 body.contact, body.identification_reference, body.notes, timestamp, timestamp),
            )
            audit(database, "HOLDER_CREATED", "holder", item_id)
        return {"id": item_id}

    @router.get("/holders")
    def holders():
        with conn() as database:
            rows = database.execute("SELECT * FROM rights_holders ORDER BY name COLLATE NOCASE").fetchall()
        return [dict(row) for row in rows]

    @router.post("/assets", status_code=201)
    def create_asset(body: AssetCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            if body.creator_id and not database.execute(
                "SELECT 1 FROM rights_creators WHERE id=?", (body.creator_id,)
            ).fetchone():
                raise HTTPException(404, "Creador no encontrado.")
            database.execute(
                """INSERT INTO rights_assets
                   (id,creator_id,source_job_id,source_type,source_url,source_title,
                    source_description,original_filename,original_sha256,imported_at,status,
                    created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.creator_id, body.source_job_id, body.source_type, body.source_url,
                 body.source_title, body.source_description, body.original_filename,
                 body.original_sha256, timestamp, "PENDING_REVIEW", timestamp, timestamp),
            )
            audit(database, "ASSET_CREATED", "asset", item_id)
        return {"id": item_id}

    @router.get("/assets")
    def assets():
        with conn() as database:
            rows = database.execute("SELECT * FROM rights_assets ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    @router.post("/grants", status_code=201)
    def create_grant(body: GrantCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            if not database.execute("SELECT 1 FROM rights_creators WHERE id=?", (body.creator_id,)).fetchone():
                raise HTTPException(404, "Creador no encontrado.")
            if not database.execute("SELECT 1 FROM rights_holders WHERE id=?", (body.rights_holder_id,)).fetchone():
                raise HTTPException(404, "Titular no encontrado.")
            if body.representative_id:
                rep = database.execute(
                    "SELECT * FROM rights_representatives WHERE id=? AND creator_id=?",
                    (body.representative_id, body.creator_id),
                ).fetchone()
                if not rep:
                    raise HTTPException(404, "Representante no encontrado.")
            database.execute(
                """INSERT INTO rights_grants
                   (id,creator_id,rights_holder_id,representative_id,title,authorization_type,
                    grantor_identity,authority_verified,approval_status,validity_start,validity_end,
                    territory_scope,language_scope,commercial_use_allowed,monetization_allowed,
                    attribution_required,sublicensing_allowed,agency_service_allowed,
                    client_delivery_allowed,publication_on_creator_accounts_allowed,
                    publication_on_agency_accounts_allowed,paid_promotion_allowed,revenue_terms,
                    limitations,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.creator_id, body.rights_holder_id, body.representative_id,
                 body.title, body.authorization_type, body.grantor_identity,
                 int(bool(body.representative_id)), "DRAFT",
                 body.validity_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
                 body.validity_end.astimezone(timezone.utc).isoformat(timespec="seconds") if body.validity_end else None,
                 json.dumps(body.territory_scope), json.dumps(body.language_scope),
                 int(body.commercial_use_allowed), int(body.monetization_allowed),
                 int(body.attribution_required), int(body.sublicensing_allowed),
                 int(body.agency_service_allowed), int(body.client_delivery_allowed),
                 int(body.publication_on_creator_accounts_allowed),
                 int(body.publication_on_agency_accounts_allowed),
                 int(body.paid_promotion_allowed), body.revenue_terms, body.limitations,
                 timestamp, timestamp),
            )
            database.executemany(
                "INSERT INTO rights_grant_platforms(grant_id,platform) VALUES (?,?)",
                [(item_id, platform) for platform in body.platforms],
            )
            database.executemany(
                "INSERT INTO rights_grant_actions(grant_id,action) VALUES (?,?)",
                [(item_id, action) for action in body.actions],
            )
            for asset_id in body.asset_ids:
                if not database.execute("SELECT 1 FROM rights_assets WHERE id=?", (asset_id,)).fetchone():
                    raise HTTPException(404, "Asset autorizado no encontrado.")
                database.execute(
                    "INSERT INTO rights_grant_assets(grant_id,asset_id) VALUES (?,?)",
                    (item_id, asset_id),
                )
            audit(database, "GRANT_CREATED", "grant", item_id)
        return {"id": item_id, "status": "DRAFT"}

    @router.get("/grants")
    def grants():
        with conn() as database:
            rows = database.execute(
                """SELECT g.*, c.display_name AS creator_name, h.name AS holder_name
                   FROM rights_grants g
                   JOIN rights_creators c ON c.id=g.creator_id
                   JOIN rights_holders h ON h.id=g.rights_holder_id
                   ORDER BY g.created_at DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/grants/{item_id}")
    def grant_detail(item_id: str):
        with conn() as database:
            row = database.execute("SELECT * FROM rights_grants WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Autorización no encontrada.")
            platforms = database.execute("SELECT platform FROM rights_grant_platforms WHERE grant_id=?", (item_id,)).fetchall()
            actions = database.execute("SELECT action FROM rights_grant_actions WHERE grant_id=?", (item_id,)).fetchall()
            assets = database.execute("SELECT asset_id FROM rights_grant_assets WHERE grant_id=?", (item_id,)).fetchall()
            evidence = database.execute("SELECT * FROM rights_evidence WHERE grant_id=?", (item_id,)).fetchall()
            history = database.execute(
                "SELECT * FROM rights_audit_events WHERE entity_id=? ORDER BY created_at DESC",
                (item_id,),
            ).fetchall()
        return {"grant": dict(row), "platforms": [r["platform"] for r in platforms],
                "actions": [r["action"] for r in actions],
                "assets": [r["asset_id"] for r in assets],
                "evidence": [dict(r) for r in evidence],
                "history": [dict(r) for r in history]}

    def transition(item_id: str, target: str, body: GrantTransition):
        allowed = {
            "PENDING_REVIEW": {"DRAFT"},
            "ACTIVE": {"PENDING_REVIEW"},
            "REJECTED": {"PENDING_REVIEW"},
            "SUSPENDED": {"ACTIVE"},
            "REVOKED": {"ACTIVE", "SUSPENDED", "DISPUTED"},
            "EXPIRED": {"ACTIVE"},
            "DISPUTED": {"ACTIVE"},
        }
        with conn() as database:
            row = database.execute("SELECT * FROM rights_grants WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Autorización no encontrada.")
            if row["approval_status"] not in allowed.get(target, set()):
                raise HTTPException(409, f"No se puede cambiar de {row['approval_status']} a {target}.")
            if target == "ACTIVE":
                evidence = database.execute(
                    "SELECT 1 FROM rights_evidence WHERE grant_id=? AND verification_status='VERIFIED' LIMIT 1",
                    (item_id,),
                ).fetchone()
                if not evidence:
                    raise HTTPException(409, "Una autorización activa necesita evidencia revisada.")
                if row["representative_id"]:
                    rep = database.execute(
                        "SELECT authority_status FROM rights_representatives WHERE id=?",
                        (row["representative_id"],),
                    ).fetchone()
                    if not rep or rep["authority_status"] != "VERIFIED":
                        raise HTTPException(409, "Las facultades del representante deben estar verificadas.")
                database.execute(
                    "UPDATE rights_grants SET approval_status=?,approved_by=?,approved_at=?,updated_at=? WHERE id=?",
                    (target, body.approved_by, utc_now(), utc_now(), item_id),
                )
            else:
                database.execute(
                    "UPDATE rights_grants SET approval_status=?,updated_at=? WHERE id=?",
                    (target, utc_now(), item_id),
                )
            audit(database, "GRANT_" + target, "grant", item_id, body.approved_by, {"notes": body.notes})
        return {"id": item_id, "status": target}

    @router.post("/grants/{item_id}/submit")
    def submit(item_id: str, body: GrantTransition):
        return transition(item_id, "PENDING_REVIEW", body)

    @router.post("/grants/{item_id}/approve")
    def approve(item_id: str, body: GrantTransition):
        return transition(item_id, "ACTIVE", body)

    @router.post("/grants/{item_id}/reject")
    def reject(item_id: str, body: GrantTransition):
        return transition(item_id, "REJECTED", body)

    @router.post("/grants/{item_id}/suspend")
    def suspend(item_id: str, body: GrantTransition):
        return transition(item_id, "SUSPENDED", body)

    @router.post("/grants/{item_id}/revoke")
    def revoke(item_id: str, body: GrantTransition):
        return transition(item_id, "REVOKED", body)

    @router.post("/grants/{item_id}/evidence")
    async def upload_evidence(item_id: str, evidence_type: str = Form(...),
                              submitted_by: str = Form("Operador local"),
                              verification_status: str = Form("PENDING"),
                              verification_notes: str = Form(""),
                              file: UploadFile = File(...)):
        with conn() as database:
            if not database.execute("SELECT 1 FROM rights_grants WHERE id=?", (item_id,)).fetchone():
                raise HTTPException(404, "Autorización no encontrada.")
        allowed = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                   ".png": "image/png", ".webp": "image/webp"}
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in allowed:
            raise HTTPException(400, "Formato de evidencia no admitido.")
        content = await file.read(25 * 1024 * 1024)
        if not content:
            raise HTTPException(400, "El archivo está vacío.")
        digest = hashlib.sha256(content).hexdigest()
        if suffix == ".pdf" and not content.startswith(b"%PDF"):
            raise HTTPException(400, "La firma del PDF no corresponde.")
        if suffix in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
            raise HTTPException(400, "La firma JPG no corresponde.")
        if suffix == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(400, "La firma PNG no corresponde.")
        if verification_status not in {"PENDING", "VERIFIED", "REJECTED"}:
            raise HTTPException(400, "Estado de verificación inválido.")
        evidence_id = uuid.uuid4().hex
        stored_name = evidence_id + suffix
        (evidence_dir / stored_name).write_bytes(content)
        timestamp = utc_now()
        with conn() as database:
            database.execute(
                """INSERT INTO rights_evidence
                   (id,grant_id,evidence_type,original_filename,stored_filename,storage_reference,
                    sha256,mime_type,size_bytes,source_url,captured_at,received_at,submitted_by,
                    verification_status,verification_notes,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (evidence_id, item_id, evidence_type, Path(file.filename or "evidence").name,
                 stored_name, str(evidence_dir / stored_name), digest,
                 allowed[suffix], len(content), None, None, timestamp, submitted_by,
                 verification_status, verification_notes, timestamp),
            )
            audit(database, "EVIDENCE_UPLOADED", "grant", item_id, submitted_by,
                  {"evidence_id": evidence_id, "sha256": digest, "verification_status": verification_status})
        return {"id": evidence_id, "sha256": digest}

    @router.get("/grants/{item_id}/evidence")
    def evidence(item_id: str):
        with conn() as database:
            rows = database.execute(
                "SELECT id,grant_id,evidence_type,original_filename,sha256,mime_type,size_bytes,"
                "verification_status,verification_notes,created_at FROM rights_evidence WHERE grant_id=?",
                (item_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/evidence/{evidence_id}")
    def download_evidence(evidence_id: str):
        with conn() as database:
            row = database.execute("SELECT * FROM rights_evidence WHERE id=?", (evidence_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Evidencia no encontrada.")
        path = evidence_dir / row["stored_filename"]
        if not path.is_file() or path.resolve().parent != evidence_dir.resolve():
            raise HTTPException(404, "Archivo de evidencia no disponible.")
        audit_actor = "Operador local"
        with conn() as database:
            audit(database, "EVIDENCE_DOWNLOADED", "evidence", evidence_id, audit_actor)
        return FileResponse(path, filename=row["original_filename"], media_type=row["mime_type"])

    @router.post("/evaluate")
    def evaluate(body: EvaluateRequest):
        return policy.evaluate(
            asset_id=body.asset_id, grant_id=body.grant_id, platform=body.platform,
            action=body.action, use_context=body.use_context,
            destination_account=body.destination_account, territory=body.territory,
        )

    @router.get("/audit")
    def audit_log(limit: int = 200):
        limit = max(1, min(limit, 1000))
        with conn() as database:
            rows = database.execute(
                "SELECT * FROM rights_audit_events ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/clip-links")
    def link_clip(body: dict):
        required = ("source_asset_id", "grant_id", "project", "clip_file", "clip_id")
        if any(not body.get(key) for key in required):
            raise HTTPException(422, "Faltan datos para vincular el clip.")
        with conn() as database:
            asset = database.execute("SELECT id FROM rights_assets WHERE id=?", (body["source_asset_id"],)).fetchone()
            grant = database.execute("SELECT id,version FROM rights_grants WHERE id=?", (body["grant_id"],)).fetchone()
            if not asset or not grant:
                raise HTTPException(404, "Asset o autorización no encontrada.")
            item_id = uuid.uuid4().hex
            snapshot = json.dumps({
                "grant_id": grant["id"], "grant_version": grant["version"],
                "linked_at": utc_now(),
            }, ensure_ascii=False)
            database.execute(
                """INSERT OR REPLACE INTO rights_clip_links
                   (id,source_asset_id,grant_id,grant_version,project,clip_file,clip_id,linked_at,rights_snapshot)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (item_id, body["source_asset_id"], grant["id"], grant["version"],
                 body["project"], body["clip_file"], body["clip_id"], utc_now(), snapshot),
            )
            audit(database, "CLIP_LINKED", "clip", body["clip_id"], details={
                "project": body["project"], "grant_id": grant["id"],
            })
        return {"id": item_id}

    return router, policy
