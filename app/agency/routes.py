from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, HTTPException

from rights.policy import RightsPolicyService
from rights.migration import migrate as migrate_rights
from .migration import migrate as migrate_agency

from .models import (
    AgencyBatchCreate, AgencyClientCreate, AgencyContactCreate,
    AgencyCreatorLink, AgencyDeliverableCreate, AgencyEngagementCreate,
    AgencyExpenseCreate, AgencyPaymentCreate, AgencyProjectCreate,
    AgencyQuoteCreate, AgencyServiceCreate, AgencyTaskCreate,
)


router = APIRouter(prefix="/api/agency", tags=["agency"])
_active_db_path: Path | None = None
_active_policy: RightsPolicyService | None = None


def configure_agency_db(db_path: Path):
    global _active_db_path
    _active_db_path = db_path
    if _active_policy is not None:
        _active_policy.db_path = db_path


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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_router(db_path: Path):
    configure_agency_db(db_path)
    global _active_policy
    policy = RightsPolicyService(db_path)
    _active_policy = policy

    def conn():
        active_path = _active_db_path or db_path
        item = sqlite3.connect(str(active_path), timeout=30, factory=ClosingConnection)
        item.row_factory = sqlite3.Row
        item.execute("PRAGMA foreign_keys=ON")
        return item

    def audit(database, workspace_id, event_type, entity_type, entity_id, actor="Operador local", details=None):
        database.execute(
            """INSERT INTO agency_audit_events
               (id,workspace_id,event_type,entity_type,entity_id,actor,details,created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (uuid.uuid4().hex, workspace_id, event_type, entity_type, entity_id,
             actor, json.dumps(details or {}, ensure_ascii=False), utc_now()),
        )

    def ensure_workspace(database, workspace_id):
        if not database.execute(
            "SELECT 1 FROM agency_workspaces WHERE id=? AND status='ACTIVE'",
            (workspace_id,),
        ).fetchone():
            raise HTTPException(404, "Workspace no encontrado.")

    @router.get("/dashboard")
    def dashboard(workspace_id: str = "local-agency"):
        with conn() as database:
            ensure_workspace(database, workspace_id)
            def scalar(sql, *params):
                return database.execute(sql, params).fetchone()[0]
            active_clients = scalar(
                "SELECT COUNT(*) FROM agency_clients WHERE workspace_id=? AND status='ACTIVE'",
                workspace_id,
            )
            leads = scalar(
                "SELECT COUNT(*) FROM agency_clients WHERE workspace_id=? AND status IN ('LEAD','CONTACTED','QUALIFIED')",
                workspace_id,
            )
            proposals = scalar(
                "SELECT COUNT(*) FROM agency_quotes WHERE workspace_id=? AND status='DRAFT'",
                workspace_id,
            )
            accepted_quotes = scalar(
                "SELECT COUNT(*) FROM agency_quotes WHERE workspace_id=? AND status='ACCEPTED'",
                workspace_id,
            )
            projects = scalar(
                "SELECT COUNT(*) FROM agency_projects WHERE workspace_id=? AND status NOT IN ('COMPLETED','CANCELLED')",
                workspace_id,
            )
            batches_running = scalar(
                """SELECT COUNT(*) FROM agency_batches
                   WHERE workspace_id=? AND status NOT IN ('COMPLETED','CANCELLED')""",
                workspace_id,
            )
            clips_pending_editing = scalar(
                """SELECT COUNT(*) FROM agency_deliverables
                   WHERE workspace_id=? AND status IN ('DRAFT','INTERNAL_REVIEW')""",
                workspace_id,
            )
            clips_pending_approval = scalar(
                """SELECT COUNT(*) FROM agency_deliverables
                   WHERE workspace_id=? AND status='CLIENT_REVIEW'""",
                workspace_id,
            )
            deliverables_pending_send = scalar(
                """SELECT COUNT(*) FROM agency_deliverables
                   WHERE workspace_id=? AND status='READY_FOR_DELIVERY'""",
                workspace_id,
            )
            posting_plans = scalar(
                "SELECT COUNT(*) FROM agency_posting_plans WHERE workspace_id=?",
                workspace_id,
            )
            posting_ready = scalar(
                "SELECT COUNT(*) FROM agency_posting_plans WHERE workspace_id=? AND status='APPROVED'",
                workspace_id,
            )
            posting_published = scalar(
                "SELECT COUNT(*) FROM agency_posting_plans WHERE workspace_id=? AND status='PUBLISHED'",
                workspace_id,
            )
            posting_failed = scalar(
                "SELECT COUNT(*) FROM agency_posting_plans WHERE workspace_id=? AND status IN ('FAILED','UNCERTAIN')",
                workspace_id,
            )
            delivered = scalar(
                "SELECT COUNT(*) FROM agency_deliverables WHERE workspace_id=? AND status='DELIVERED'",
                workspace_id,
            )
            published = scalar(
                "SELECT COUNT(*) FROM agency_deliverables WHERE workspace_id=? AND status='PUBLISHED'",
                workspace_id,
            )
            pending = scalar(
                "SELECT COUNT(*) FROM agency_deliverables WHERE workspace_id=? AND status IN ('INTERNAL_REVIEW','CLIENT_REVIEW','BLOCKED_RIGHTS')",
                workspace_id,
            )
            received = scalar(
                "SELECT COALESCE(SUM(amount_minor),0) FROM agency_payments WHERE workspace_id=? AND status='REGISTERED'",
                workspace_id,
            )
            expenses = scalar(
                "SELECT COALESCE(SUM(amount_minor),0) FROM agency_expenses WHERE workspace_id=? AND payment_status!='VOID'",
                workspace_id,
            )
            contracted = scalar(
                "SELECT COALESCE(SUM(total_minor),0) FROM agency_quotes WHERE workspace_id=? AND status='ACCEPTED'",
                workspace_id,
            )
            pending_receivable = max(contracted - received, 0)
            recent = database.execute(
                """SELECT event_type,entity_type,entity_id,actor,created_at
                   FROM agency_audit_events WHERE workspace_id=? ORDER BY created_at DESC LIMIT 12""",
                (workspace_id,),
            ).fetchall()
        return {
            "active_clients": active_clients,
            "leads": leads,
            "pending_quotes": proposals,
            "accepted_quotes": accepted_quotes,
            "active_projects": projects,
            "batches_running": batches_running,
            "clips_pending_editing": clips_pending_editing,
            "clips_pending_approval": clips_pending_approval,
            "deliverables_pending_send": deliverables_pending_send,
            "posting_plans": posting_plans,
            "posting_ready": posting_ready,
            "posting_published_confirmed": posting_published,
            "posting_failed_or_uncertain": posting_failed,
            "contracted_amount_minor": contracted,
            "pending_receivable_minor": pending_receivable,
            "clips_delivered": delivered,
            "clips_published": published,
            "clips_pending_review": pending,
            "payments_received_minor": received,
            "expenses_minor": expenses,
            "operating_margin_minor": received - expenses,
            "recent_activity": [dict(row) for row in recent],
        }

    @router.post("/simulation/run")
    def run_pilot_simulation():
        with tempfile.TemporaryDirectory(prefix="viralclip-pilot-") as directory:
            db_file = Path(directory) / "simulation.sqlite"
            migrate_rights(db_file)
            migrate_agency(db_file)
            timestamp = utc_now()
            sim_db = sqlite3.connect(str(db_file), timeout=30)
            sim_db.row_factory = sqlite3.Row
            sim_db.execute("PRAGMA foreign_keys=ON")
            creator_id = "TEST-CREATOR-DEMO"
            holder_id = "TEST-HOLDER-DEMO"
            representative_id = "TEST-REP-DEMO"
            asset_id = "TEST-ASSET-DEMO"
            grant_id = "TEST-GRANT-DEMO"
            client_id = "TEST-CLIENT-DEMO"
            quote_id = "TEST-QUOTE-DEMO"
            engagement_id = "TEST-ENGAGEMENT-DEMO"
            project_id = "TEST-PROJECT-DEMO"
            batch_id = "TEST-BATCH-DEMO"
            clip_id = "TEST-CLIP-DEMO"
            deliverable_id = "TEST-DELIVERABLE-DEMO"
            sim_db.execute(
                """INSERT INTO rights_creators
                   (id,display_name,creator_type,status,preferred_language,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (creator_id, "DEMO Creador piloto", "Streamer", "ACTIVE",
                 "es", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO rights_holders
                   (id,holder_type,name,created_at,updated_at)
                   VALUES (?,?,?,?,?)""",
                (holder_id, "Persona", "DEMO Titular piloto", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO rights_representatives
                   (id,creator_id,name,authority_status,identity_status,
                    authority_scope,authority_evidence_id,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (representative_id, creator_id, "DEMO Manager piloto",
                 "VERIFIED", "IDENTITY_CHECKED", "TikTok y YouTube",
                 "TEST-EVIDENCE-DEMO", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO rights_assets
                   (id,creator_id,source_job_id,source_type,original_filename,
                    imported_at,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (asset_id, creator_id, "TEST-JOB-DEMO", "local_file",
                 "demo-stream.mp4", timestamp, "PENDING_REVIEW", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO rights_grants
                   (id,creator_id,rights_holder_id,representative_id,version,title,
                    authorization_type,approval_status,validity_start,validity_end,
                    territory_scope,language_scope,commercial_use_allowed,
                    monetization_allowed,agency_service_allowed,
                    publication_on_creator_accounts_allowed,
                    publication_on_agency_accounts_allowed,paid_promotion_allowed,
                    created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (grant_id, creator_id, holder_id, representative_id, 1,
                 "DEMO Licencia piloto", "License", "ACTIVE", timestamp,
                 "2099-12-31T23:59:59+00:00", '["CO"]', '["es"]',
                 1, 0, 1, 1, 0, 0, timestamp, timestamp),
            )
            sim_db.execute(
                "INSERT INTO rights_grant_platforms(grant_id,platform) VALUES (?,?)",
                (grant_id, "tiktok"),
            )
            sim_db.execute(
                "INSERT INTO rights_grant_actions(grant_id,action) VALUES (?,?)",
                (grant_id, "publish"),
            )
            sim_db.execute(
                "INSERT INTO rights_grant_assets(grant_id,asset_id) VALUES (?,?)",
                (grant_id, asset_id),
            )
            sim_db.execute(
                """INSERT INTO rights_evidence
                   (id,grant_id,evidence_type,original_filename,stored_filename,
                    storage_reference,sha256,mime_type,size_bytes,received_at,
                    verification_status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("TEST-EVIDENCE-DEMO", grant_id, "Autorización escrita",
                 "demo.pdf", "demo.pdf", "SIMULATED_ONLY",
                 "0" * 64, "application/pdf", 1, timestamp, "VERIFIED", timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_clients
                   (id,workspace_id,client_type,display_name,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (client_id, "local-agency", "Streamer", "DEMO Cliente piloto",
                 "ACTIVE", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_quotes
                   (id,workspace_id,client_id,quote_number,issue_date,status,currency,
                    subtotal_minor,discount_minor,total_minor,terms_snapshot,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (quote_id, "local-agency", client_id, "DEMO-Q-001", timestamp[:10],
                 "ACCEPTED", "COP", 300000, 0, 300000,
                 '{"mode":"SIMULATION","terms":"DEMO"}', timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_engagements
                   (id,workspace_id,client_id,quote_id,agreement_reference,status,
                    start_date,billing_model,currency,commercial_terms,
                    acceptance_method,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (engagement_id, "local-agency", client_id, quote_id,
                 "DEMO-A-001", "ACTIVE", timestamp[:10], "FIXED_PROJECT",
                 "COP", '{"mode":"SIMULATION"}', "MANUAL", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_projects
                   (id,workspace_id,client_id,engagement_id,project_code,name,status,
                    priority,currency,estimated_budget_minor,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (project_id, "local-agency", client_id, engagement_id,
                 "DEMO-P-001", "DEMO Proyecto piloto", "PRODUCTION",
                 "NORMAL", "COP", 300000, timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_batches
                   (id,workspace_id,project_id,creator_id,asset_id,source_job_id,
                    status,clips_target,clips_generated,clips_approved,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (batch_id, "local-agency", project_id, creator_id, asset_id,
                 "TEST-JOB-DEMO", "PRODUCTION", 5, 1, 1, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_deliverables
                   (id,workspace_id,project_id,production_batch_id,clip_id,
                    asset_id,grant_id,grant_version,filename_reference,
                    platform_format,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (deliverable_id, "local-agency", project_id, batch_id,
                 clip_id, asset_id, grant_id, 1, "DEMO/TEST-CLIP.mp4",
                 "vertical", "APPROVED", timestamp, timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_payments
                   (id,workspace_id,client_id,amount_minor,currency,
                    payment_method,transaction_reference,paid_at,status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                ("TEST-PAYMENT-DEMO", "local-agency", client_id, 300000,
                 "COP", "SIMULATED", "DEMO-PAYMENT-001", timestamp,
                 "REGISTERED", timestamp),
            )
            sim_db.execute(
                """INSERT INTO agency_expenses
                   (id,workspace_id,project_id,category,description,
                    amount_minor,currency,occurred_at,payment_status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                ("TEST-EXPENSE-DEMO", "local-agency", project_id,
                 "Production", "DEMO gasto de edición", 50000,
                 "COP", timestamp, "PAID", timestamp),
            )
            sim_db.commit()
            policy = RightsPolicyService(db_file)
            allowed = policy.evaluate(
                asset_id=asset_id,
                grant_id=grant_id,
                platform="tiktok",
                action="publish",
                use_context="CREATOR_CHANNEL",
                destination_account="DEMO-TIKTOK-ACCOUNT",
            )
            revoked = policy.evaluate(
                asset_id=asset_id,
                grant_id=grant_id,
                platform="youtube",
                action="publish",
                use_context="AGENCY_CHANNEL",
                destination_account="DEMO-YOUTUBE-ACCOUNT",
            )
            sim_db.close()
        return {
            "mode": "SIMULATION",
            "real_publication": False,
            "safe_to_confuse": False,
            "records": [
                "TEST-CLIENT-DEMO", "TEST-CREATOR-DEMO", "TEST-GRANT-DEMO",
                "TEST-PROJECT-DEMO", "TEST-BATCH-DEMO", "TEST-CLIP-DEMO",
            ],
            "rights": {
                "authorized_platform": allowed["result"],
                "unauthorized_platform": revoked["result"],
                "unauthorized_reason": revoked["reason_code"],
            },
            "financial": {
                "contracted_minor": 300000,
                "received_minor": 300000,
                "expenses_minor": 50000,
                "estimated_result_minor": 250000,
            },
            "summary": "Recorrido ficticio completado; ninguna operación externa fue ejecutada.",
        }

    @router.post("/clients", status_code=201)
    def create_client(body: AgencyClientCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            database.execute(
                """INSERT INTO agency_clients
                   (id,workspace_id,client_type,legal_name,display_name,commercial_name,country,city,
                    email,phone,website,status,acquisition_source,acquisition_notes,
                    assigned_operator,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, ?, ?)""",
                (item_id, body.workspace_id, body.client_type, body.legal_name, body.display_name,
                 body.commercial_name, body.country, body.city, body.email, body.phone,
                 body.website, body.status, body.acquisition_source, body.acquisition_notes,
                 body.assigned_operator, timestamp, timestamp),
            )
            audit(database, body.workspace_id, "CLIENT_CREATED", "client", item_id)
        return {"id": item_id}

    @router.get("/clients")
    def list_clients(workspace_id: str = "local-agency", status: str | None = None,
                     search: str = "", page: int = 1, page_size: int = 25):
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with conn() as database:
            ensure_workspace(database, workspace_id)
            conditions = ["workspace_id=?"]
            params: list[object] = [workspace_id]
            if status:
                conditions.append("status=?")
                params.append(status)
            if search:
                conditions.append("(display_name LIKE ? OR commercial_name LIKE ? OR email LIKE ?)")
                value = f"%{search}%"
                params.extend([value, value, value])
            where = " AND ".join(conditions)
            total = database.execute(
                f"SELECT COUNT(*) FROM agency_clients WHERE {where}", params
            ).fetchone()[0]
            rows = database.execute(
                f"""SELECT c.*,
                    (SELECT COUNT(*) FROM agency_projects p WHERE p.client_id=c.id) AS project_count
                    FROM agency_clients c WHERE {where}
                    ORDER BY c.updated_at DESC LIMIT ? OFFSET ?""",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {"items": [dict(row) for row in rows],
                "total": total, "page": page, "page_size": page_size}

    @router.get("/clients/{item_id}")
    def client_detail(item_id: str, workspace_id: str = "local-agency"):
        with conn() as database:
            row = database.execute(
                "SELECT * FROM agency_clients WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Cliente no encontrado.")
            contacts = database.execute(
                "SELECT * FROM agency_contacts WHERE client_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
            creators = database.execute(
                "SELECT * FROM agency_client_creators WHERE client_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
            projects = database.execute(
                "SELECT * FROM agency_projects WHERE client_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
        return {"client": dict(row), "contacts": [dict(r) for r in contacts],
                "creators": [dict(r) for r in creators],
                "projects": [dict(r) for r in projects]}

    @router.put("/clients/{item_id}/archive")
    def archive_client(item_id: str, workspace_id: str = "local-agency"):
        timestamp = utc_now()
        with conn() as database:
            changed = database.execute(
                """UPDATE agency_clients SET status='CLOSED',archived_at=?,updated_at=?
                   WHERE id=? AND workspace_id=? AND archived_at IS NULL""",
                (timestamp, timestamp, item_id, workspace_id),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "El cliente ya está archivado o no existe.")
            audit(database, workspace_id, "CLIENT_ARCHIVED", "client", item_id)
        return {"id": item_id, "status": "CLOSED"}

    @router.post("/contacts", status_code=201)
    def create_contact(body: AgencyContactCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Cliente no encontrado.")
            if body.is_primary:
                database.execute(
                    "UPDATE agency_contacts SET is_primary=0 WHERE client_id=?",
                    (body.client_id,),
                )
            database.execute(
                """INSERT INTO agency_contacts
                   (id,workspace_id,client_id,name,role,email,phone,preferred_contact_channel,
                    is_primary,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, body.name, body.role,
                 body.email, body.phone, body.preferred_contact_channel,
                 int(body.is_primary), body.notes, timestamp, timestamp),
            )
            audit(database, body.workspace_id, "CONTACT_CREATED", "contact", item_id)
        return {"id": item_id}

    @router.post("/client-creators", status_code=201)
    def link_creator(body: AgencyCreatorLink):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Cliente no encontrado.")
            if not database.execute(
                "SELECT 1 FROM rights_creators WHERE id=?", (body.creator_id,)
            ).fetchone():
                raise HTTPException(404, "Creador de Rights Manager no encontrado.")
            database.execute(
                """INSERT INTO agency_client_creators
                   (id,workspace_id,client_id,creator_id,relationship_type,start_date,end_date,
                    status,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, body.creator_id,
                 body.relationship_type, body.start_date.isoformat(),
                 body.end_date.isoformat() if body.end_date else None,
                 body.status, body.notes, timestamp, timestamp),
            )
            audit(database, body.workspace_id, "CREATOR_LINKED", "creator", body.creator_id,
                  details={"client_id": body.client_id})
        return {"id": item_id}

    @router.post("/services", status_code=201)
    def create_service(body: AgencyServiceCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            database.execute(
                """INSERT INTO agency_services
                   (id,workspace_id,service_code,name,description,service_category,
                    default_price_minor,currency,billing_model,active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.service_code, body.name,
                 body.description, body.service_category, body.default_price_minor,
                 body.currency, body.billing_model, 1, timestamp, timestamp),
            )
        return {"id": item_id}

    @router.get("/services")
    def list_services(workspace_id: str = "local-agency"):
        with conn() as database:
            rows = database.execute(
                "SELECT * FROM agency_services WHERE workspace_id=? AND active=1 ORDER BY name",
                (workspace_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/quotes", status_code=201)
    def create_quote(body: AgencyQuoteCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Cliente no encontrado.")
            subtotal = 0
            for item in body.items:
                quantity = int(item.get("quantity", 1))
                unit = int(item.get("unit_price_minor", 0))
                discount = int(item.get("discount_minor", 0))
                if quantity < 1 or unit < 0 or discount < 0:
                    raise HTTPException(422, "Cantidad, precio o descuento inválido.")
                subtotal += quantity * unit - discount
            if subtotal < 0:
                subtotal = 0
            if body.discount_minor > subtotal:
                raise HTTPException(422, "El descuento supera el subtotal.")
            total = subtotal - body.discount_minor
            number = f"Q-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
            database.execute(
                """INSERT INTO agency_quotes
                   (id,workspace_id,client_id,quote_number,issue_date,valid_until,status,
                    currency,subtotal_minor,discount_minor,total_minor,notes,
                    terms_snapshot,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, number,
                 timestamp[:10], body.valid_until.isoformat() if body.valid_until else None,
                 "DRAFT", body.currency, subtotal, body.discount_minor, total,
                 body.notes, body.terms_snapshot, timestamp, timestamp),
            )
            for item in body.items:
                quantity = int(item.get("quantity", 1))
                unit = int(item.get("unit_price_minor", 0))
                discount = int(item.get("discount_minor", 0))
                line_total = quantity * unit - discount
                database.execute(
                    """INSERT INTO agency_quote_items
                       (id,quote_id,service_id,description,quantity,unit_price_minor,
                        discount_minor,total_minor,period,conditions)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (uuid.uuid4().hex, item_id, item.get("service_id"),
                     item.get("description", "Servicio"), quantity, unit, discount,
                     line_total, item.get("period", ""), item.get("conditions", "")),
                )
            audit(database, body.workspace_id, "QUOTE_CREATED", "quote", item_id)
        return {"id": item_id, "quote_number": number,
                "subtotal_minor": subtotal, "discount_minor": body.discount_minor,
                "total_minor": total}

    @router.post("/quotes/{item_id}/accept")
    def accept_quote(item_id: str, workspace_id: str = "local-agency"):
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT * FROM agency_quotes WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Cotización no encontrada.")
            if row["status"] != "DRAFT":
                raise HTTPException(409, "La cotización ya fue procesada.")
            changed = database.execute(
                "UPDATE agency_quotes SET status='ACCEPTED',updated_at=? WHERE id=? AND status='DRAFT'",
                (timestamp, item_id),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "La cotización cambió durante la operación.")
            existing = database.execute(
                "SELECT id FROM agency_engagements WHERE workspace_id=? AND quote_id=?",
                (workspace_id, item_id),
            ).fetchone()
            engagement_id = existing["id"] if existing else uuid.uuid4().hex
            if not existing:
                database.execute(
                    """INSERT INTO agency_engagements
                       (id,workspace_id,client_id,quote_id,agreement_reference,status,start_date,end_date,
                        billing_model,currency,commercial_terms,acceptance_method,
                        acceptance_evidence_id,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (engagement_id, workspace_id, row["client_id"], item_id,
                     f"A-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
                     "ACTIVE", timestamp[:10], None, "FIXED_PROJECT",
                     row["currency"], json.dumps({
                         "quote_number": row["quote_number"],
                         "subtotal_minor": row["subtotal_minor"],
                         "discount_minor": row["discount_minor"],
                         "total_minor": row["total_minor"],
                         "terms_snapshot": row["terms_snapshot"],
                         "accepted_at": timestamp,
                     }, ensure_ascii=False),
                     "MANUAL", None, timestamp, timestamp),
                )
            audit(database, workspace_id, "QUOTE_ACCEPTED", "quote", item_id)
        return {"id": item_id, "status": "ACCEPTED", "engagement_id": engagement_id}

    @router.get("/quotes/{item_id}")
    def quote_detail(item_id: str, workspace_id: str = "local-agency"):
        with conn() as database:
            row = database.execute(
                """SELECT q.*,c.display_name AS client_name
                   FROM agency_quotes q JOIN agency_clients c ON c.id=q.client_id
                   WHERE q.id=? AND q.workspace_id=?""",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Cotización no encontrada.")
            items = database.execute(
                "SELECT * FROM agency_quote_items WHERE quote_id=?",
                (item_id,),
            ).fetchall()
            engagements = database.execute(
                "SELECT id,status,agreement_reference FROM agency_engagements WHERE quote_id=?",
                (item_id,),
            ).fetchall()
        return {"quote": dict(row), "items": [dict(item) for item in items],
                "engagements": [dict(item) for item in engagements]}

    @router.put("/quotes/{item_id}")
    def edit_quote(item_id: str, body: dict,
                   workspace_id: str = "local-agency"):
        if str(body.get("status", "")) not in {"", "DRAFT"}:
            raise HTTPException(409, "Solo se puede editar una cotización en borrador.")
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT * FROM agency_quotes WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Cotización no encontrada.")
            if row["status"] != "DRAFT":
                raise HTTPException(409, "Solo se puede editar una cotización en borrador.")
            raw_items = body.get("items")
            items = raw_items if isinstance(raw_items, list) else [
                dict(item) for item in database.execute(
                    "SELECT * FROM agency_quote_items WHERE quote_id=?", (item_id,)
                ).fetchall()
            ]
            subtotal = 0
            normalized = []
            for item in items:
                quantity = int(item.get("quantity", 1))
                unit = int(item.get("unit_price_minor", 0))
                discount = int(item.get("discount_minor", 0))
                if quantity < 1 or unit < 0 or discount < 0:
                    raise HTTPException(422, "Cantidad, precio o descuento inválido.")
                total = quantity * unit - discount
                subtotal += total
                normalized.append({
                    "service_id": item.get("service_id"),
                    "description": item.get("description", "Servicio"),
                    "quantity": quantity,
                    "unit_price_minor": unit,
                    "discount_minor": discount,
                    "total_minor": total,
                    "period": item.get("period", ""),
                    "conditions": item.get("conditions", ""),
                })
            discount = int(body.get("discount_minor", row["discount_minor"]))
            if discount < 0 or discount > subtotal:
                raise HTTPException(422, "Descuento inválido.")
            total = subtotal - discount
            currency = str(body.get("currency", row["currency"]))
            valid_until = body.get("valid_until")
            notes = str(body.get("notes", row["notes"] or ""))
            terms = str(body.get("terms_snapshot", row["terms_snapshot"] or ""))
            changed = database.execute(
                """UPDATE agency_quotes SET valid_until=?,status=?,
                   currency=?,subtotal_minor=?,discount_minor=?,total_minor=?,
                   notes=?,terms_snapshot=?,updated_at=?
                   WHERE id=? AND workspace_id=? AND status='DRAFT'""",
                (valid_until, body.get("status", "DRAFT"), currency, subtotal,
                 discount, total, notes, terms, timestamp, item_id, workspace_id),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "La cotización cambió durante la edición.")
            if raw_items is not None:
                database.execute("DELETE FROM agency_quote_items WHERE quote_id=?", (item_id,))
                database.executemany(
                    """INSERT INTO agency_quote_items
                       (id,quote_id,service_id,description,quantity,unit_price_minor,
                        discount_minor,total_minor,period,conditions)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    [(uuid.uuid4().hex, item_id, item["service_id"],
                      item["description"], item["quantity"], item["unit_price_minor"],
                      item["discount_minor"], item["total_minor"],
                      item["period"], item["conditions"]) for item in normalized],
                )
            audit(database, workspace_id, "QUOTE_EDITED", "quote", item_id)
        return {"id": item_id, "subtotal_minor": subtotal,
                "discount_minor": discount, "total_minor": total}

    @router.put("/quotes/{item_id}/status")
    def quote_status(item_id: str, body: dict,
                     workspace_id: str = "local-agency"):
        target = str(body.get("status", "")).upper()
        if target not in {"SENT", "REJECTED", "EXPIRED", "CANCELLED"}:
            raise HTTPException(422, "Estado de cotización inválido.")
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT status FROM agency_quotes WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Cotización no encontrada.")
            if row["status"] not in {"DRAFT", "SENT"}:
                raise HTTPException(409, "La cotización ya fue procesada.")
            changed = database.execute(
                "UPDATE agency_quotes SET status=?,updated_at=? WHERE id=? AND status=?",
                (target, timestamp, item_id, row["status"]),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "La cotización cambió durante la operación.")
            audit(database, workspace_id, "QUOTE_STATUS_CHANGED", "quote", item_id,
                  details={"from": row["status"], "to": target})
        return {"id": item_id, "status": target}

    @router.get("/engagements")
    def list_engagements(workspace_id: str = "local-agency",
                         client_id: str | None = None):
        with conn() as database:
            if client_id:
                rows = database.execute(
                    "SELECT * FROM agency_engagements WHERE workspace_id=? AND client_id=? ORDER BY created_at DESC",
                    (workspace_id, client_id),
                ).fetchall()
            else:
                rows = database.execute(
                    "SELECT * FROM agency_engagements WHERE workspace_id=? ORDER BY created_at DESC",
                    (workspace_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/engagements", status_code=201)
    def create_engagement(body: AgencyEngagementCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Cliente no encontrado.")
            if body.quote_id:
                quote = database.execute(
                    "SELECT status FROM agency_quotes WHERE id=? AND workspace_id=?",
                    (body.quote_id, body.workspace_id),
                ).fetchone()
                if not quote or quote["status"] != "ACCEPTED":
                    raise HTTPException(409, "El acuerdo requiere una cotización aceptada.")
            database.execute(
                """INSERT INTO agency_engagements
                   (id,workspace_id,client_id,quote_id,agreement_reference,status,start_date,end_date,
                    billing_model,currency,commercial_terms,acceptance_method,
                    acceptance_evidence_id,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, body.quote_id,
                 body.agreement_reference, "ACTIVE", body.start_date.isoformat(),
                 body.end_date.isoformat() if body.end_date else None,
                 body.billing_model, body.currency, body.commercial_terms,
                 body.acceptance_method, body.acceptance_evidence_id,
                 timestamp, timestamp),
            )
            audit(database, body.workspace_id, "ENGAGEMENT_CREATED", "engagement", item_id)
        return {"id": item_id, "status": "ACTIVE"}

    @router.post("/projects", status_code=201)
    def create_project(body: AgencyProjectCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            client = database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone()
            if not client:
                raise HTTPException(404, "Cliente no encontrado.")
            if body.engagement_id:
                engagement = database.execute(
                    """SELECT id,status,end_date FROM agency_engagements
                       WHERE id=? AND workspace_id=? AND client_id=?""",
                    (body.engagement_id, body.workspace_id, body.client_id),
                ).fetchone()
                if not engagement or engagement["status"] != "ACTIVE":
                    raise HTTPException(409, "El proyecto requiere un acuerdo activo válido.")
            if body.start_date and body.deadline and body.deadline < body.start_date:
                raise HTTPException(422, "La fecha límite no puede ser anterior al inicio.")
            code = f"P-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
            database.execute(
                """INSERT INTO agency_projects
                   (id,workspace_id,client_id,engagement_id,project_code,name,description,status,
                    priority,start_date,deadline,completion_date,assigned_operator,
                    estimated_budget_minor,currency,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, body.engagement_id, code,
                 body.name, body.description, "PLANNING", body.priority,
                 body.start_date.isoformat() if body.start_date else None,
                 body.deadline.isoformat() if body.deadline else None,
                 None, body.assigned_operator, body.estimated_budget_minor,
                 body.currency, body.notes, timestamp, timestamp),
            )
            for creator_id in dict.fromkeys(body.creator_ids):
                if not database.execute(
                    "SELECT 1 FROM agency_client_creators WHERE workspace_id=? AND client_id=? AND creator_id=?",
                    (body.workspace_id, body.client_id, creator_id),
                ).fetchone():
                    raise HTTPException(409, "El creador no está vinculado a este cliente.")
                database.execute(
                    """INSERT OR IGNORE INTO agency_project_creators
                       (id,workspace_id,project_id,creator_id,created_at)
                       VALUES (?,?,?,?,?)""",
                    (uuid.uuid4().hex, body.workspace_id, item_id, creator_id, timestamp),
                )
            audit(database, body.workspace_id, "PROJECT_CREATED", "project", item_id)
        return {"id": item_id, "project_code": code}

    @router.get("/projects")
    def list_projects(workspace_id: str = "local-agency",
                      status: str | None = None, page: int = 1, page_size: int = 25):
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with conn() as database:
            ensure_workspace(database, workspace_id)
            conditions = ["workspace_id=?"]
            params: list[object] = [workspace_id]
            if status:
                conditions.append("status=?")
                params.append(status)
            where = " AND ".join(conditions)
            total = database.execute(
                f"SELECT COUNT(*) FROM agency_projects WHERE {where}", params
            ).fetchone()[0]
            rows = database.execute(
                f"""SELECT p.*, c.display_name AS client_name
                    FROM agency_projects p
                    JOIN agency_clients c ON c.id=p.client_id
                    WHERE p.{where}
                    ORDER BY p.updated_at DESC LIMIT ? OFFSET ?""",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {"items": [dict(row) for row in rows],
                "total": total, "page": page, "page_size": page_size}

    @router.get("/projects/{item_id}")
    def project_detail(item_id: str, workspace_id: str = "local-agency"):
        with conn() as database:
            project = database.execute(
                """SELECT p.*,c.display_name AS client_name
                   FROM agency_projects p
                   JOIN agency_clients c ON c.id=p.client_id
                   WHERE p.id=? AND p.workspace_id=?""",
                (item_id, workspace_id),
            ).fetchone()
            if not project:
                raise HTTPException(404, "Proyecto no encontrado.")
            creators = database.execute(
                """SELECT pc.creator_id,r.display_name,r.creator_type
                   FROM agency_project_creators pc
                   LEFT JOIN rights_creators r ON r.id=pc.creator_id
                   WHERE pc.project_id=? AND pc.workspace_id=?""",
                (item_id, workspace_id),
            ).fetchall()
            tasks = database.execute(
                "SELECT * FROM agency_tasks WHERE project_id=? AND workspace_id=? ORDER BY due_at",
                (item_id, workspace_id),
            ).fetchall()
            batches = database.execute(
                "SELECT * FROM agency_batches WHERE project_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
            deliverables = database.execute(
                "SELECT * FROM agency_deliverables WHERE project_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
            posting = database.execute(
                "SELECT * FROM agency_posting_plans WHERE project_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
            expenses = database.execute(
                "SELECT * FROM agency_expenses WHERE project_id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchall()
        return {
            "project": dict(project),
            "creators": [dict(row) for row in creators],
            "tasks": [dict(row) for row in tasks],
            "batches": [dict(row) for row in batches],
            "deliverables": [dict(row) for row in deliverables],
            "posting": [dict(row) for row in posting],
            "expenses": [dict(row) for row in expenses],
        }

    @router.put("/projects/{item_id}")
    def edit_project(item_id: str, body: dict,
                     workspace_id: str = "local-agency"):
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT * FROM agency_projects WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Proyecto no encontrado.")
            if row["status"] in {"COMPLETED", "CANCELLED"}:
                raise HTTPException(409, "No se puede editar un proyecto cerrado.")
            name = str(body.get("name", row["name"])).strip()
            description = str(body.get("description", row["description"] or "")).strip()
            priority = str(body.get("priority", row["priority"])).upper()
            if not name:
                raise HTTPException(422, "El nombre del proyecto es obligatorio.")
            if priority not in {"LOW", "NORMAL", "HIGH", "URGENT"}:
                raise HTTPException(422, "Prioridad inválida.")
            deadline = body.get("deadline", row["deadline"])
            start_date = body.get("start_date", row["start_date"])
            if start_date and deadline and deadline < start_date:
                raise HTTPException(422, "La fecha límite no puede ser anterior al inicio.")
            operator = str(body.get("assigned_operator", row["assigned_operator"] or "Operador local"))
            notes = str(body.get("notes", row["notes"] or ""))
            budget = int(body.get("estimated_budget_minor", row["estimated_budget_minor"]))
            if budget < 0:
                raise HTTPException(422, "El presupuesto no puede ser negativo.")
            changed = database.execute(
                """UPDATE agency_projects SET name=?,description=?,priority=?,
                   start_date=?,deadline=?,assigned_operator=?,
                   estimated_budget_minor=?,notes=?,updated_at=?
                   WHERE id=? AND workspace_id=?""",
                (name, description, priority, start_date, deadline, operator,
                 budget, notes, timestamp, item_id, workspace_id),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "El proyecto cambió durante la edición.")
            audit(database, workspace_id, "PROJECT_EDITED", "project", item_id)
        return {"id": item_id}

    @router.put("/projects/{item_id}/status")
    def change_project_status(item_id: str, body: dict,
                              workspace_id: str = "local-agency"):
        allowed = {"PLANNING", "ONBOARDING", "READY", "PRODUCTION", "INTERNAL_REVIEW",
                   "CLIENT_REVIEW", "APPROVED", "DELIVERY", "PUBLISHED", "COMPLETED",
                   "BLOCKED", "CANCELLED"}
        target = str(body.get("status", "")).upper()
        if target not in allowed:
            raise HTTPException(422, "Estado de proyecto inválido.")
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT status FROM agency_projects WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Proyecto no encontrado.")
            changed = database.execute(
                """UPDATE agency_projects SET status=?,completion_date=?,
                   updated_at=? WHERE id=? AND workspace_id=? AND status=?""",
                (target, timestamp if target in {"COMPLETED", "CANCELLED"} else None,
                 timestamp, item_id, workspace_id, row["status"]),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "El proyecto cambió durante la operación.")
            audit(database, workspace_id, "PROJECT_STATUS_CHANGED", "project", item_id,
                  details={"from": row["status"], "to": target})
        return {"id": item_id, "status": target}

    @router.post("/tasks", status_code=201)
    def create_task(body: AgencyTaskCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_projects WHERE id=? AND workspace_id=?",
                (body.project_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Proyecto no encontrado.")
            database.execute(
                """INSERT INTO agency_tasks
                   (id,workspace_id,project_id,title,description,task_type,status,priority,
                    assigned_operator,due_at,completed_at,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.project_id, body.title, body.description,
                 body.task_type, body.status, body.priority, body.assigned_operator,
                 body.due_at.isoformat() if body.due_at else None,
                 timestamp if body.status == "DONE" else None, timestamp),
            )
            audit(database, body.workspace_id, "TASK_CREATED", "task", item_id)
        return {"id": item_id}

    @router.get("/tasks")
    def list_tasks(workspace_id: str = "local-agency", project_id: str | None = None):
        with conn() as database:
            if project_id:
                rows = database.execute(
                    """SELECT * FROM agency_tasks WHERE workspace_id=? AND project_id=?
                       ORDER BY due_at IS NULL, due_at""",
                    (workspace_id, project_id),
                ).fetchall()
            else:
                rows = database.execute(
                    """SELECT * FROM agency_tasks WHERE workspace_id=? AND status!='DONE'
                       ORDER BY due_at IS NULL, due_at LIMIT 500""",
                    (workspace_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/batches")
    def list_batches(workspace_id: str = "local-agency",
                     project_id: str | None = None):
        with conn() as database:
            if project_id:
                rows = database.execute(
                    "SELECT * FROM agency_batches WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC",
                    (workspace_id, project_id),
                ).fetchall()
            else:
                rows = database.execute(
                    "SELECT * FROM agency_batches WHERE workspace_id=? ORDER BY created_at DESC LIMIT 500",
                    (workspace_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/batches", status_code=201)
    def create_batch(body: AgencyBatchCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            project = database.execute(
                "SELECT status FROM agency_projects WHERE id=? AND workspace_id=?",
                (body.project_id, body.workspace_id),
            ).fetchone()
            if not project:
                raise HTTPException(404, "Proyecto no encontrado.")
            if project["status"] in {"COMPLETED", "CANCELLED"}:
                raise HTTPException(409, "No se puede producir bajo un proyecto cerrado.")
            if body.source_job_id:
                if not database.execute(
                    "SELECT 1 FROM jobs WHERE id=?", (body.source_job_id,)
                ).fetchone():
                    raise HTTPException(404, "Job audiovisual no encontrado.")
            if body.asset_id:
                if not database.execute(
                    "SELECT 1 FROM rights_assets WHERE id=?", (body.asset_id,)
                ).fetchone():
                    raise HTTPException(404, "Asset de derechos no encontrado.")
            database.execute(
                """INSERT INTO agency_batches
                   (id,workspace_id,project_id,creator_id,asset_id,source_job_id,status,
                    clips_target,clips_generated,clips_approved,started_at,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.project_id, body.creator_id,
                 body.asset_id, body.source_job_id, "PLANNING", body.clips_target,
                 0, 0, timestamp, timestamp),
            )
            audit(database, body.workspace_id, "BATCH_CREATED", "batch", item_id,
                  details={"source_job_id": body.source_job_id})
        return {"id": item_id}

    @router.post("/deliverables", status_code=201)
    def create_deliverable(body: AgencyDeliverableCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        file_sha = None
        try:
            relative = Path(body.filename_reference)
            candidate = relative if relative.is_absolute() else (Path(db_path).parent.parent / "Exports" / relative)
            if candidate.is_file():
                file_sha = hashlib.sha256(candidate.read_bytes()).hexdigest()
        except OSError:
            file_sha = None
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            project = database.execute(
                "SELECT * FROM agency_projects WHERE id=? AND workspace_id=?",
                (body.project_id, body.workspace_id),
            ).fetchone()
            if not project:
                raise HTTPException(404, "Proyecto no encontrado.")
            engagement = None
            if project["engagement_id"]:
                engagement = database.execute(
                    "SELECT status,end_date FROM agency_engagements WHERE id=?",
                    (project["engagement_id"],),
                ).fetchone()
            if not engagement or engagement["status"] != "ACTIVE":
                raise HTTPException(409, "El proyecto no tiene un acuerdo comercial activo.")
            if body.grant_id and body.asset_id:
                decision = policy.evaluate(
                    asset_id=body.asset_id,
                    grant_id=body.grant_id,
                    platform="other",
                    action="deliver",
                    use_context="AGENCY_SERVICE",
                    territory="CO",
                )
                if decision["result"] != "ALLOWED":
                    status = "BLOCKED_RIGHTS"
                else:
                    status = "DRAFT"
            else:
                status = "BLOCKED_RIGHTS"
            database.execute(
                """INSERT OR IGNORE INTO agency_deliverables
                   (id,workspace_id,project_id,production_batch_id,rights_clip_link_id,
                    clip_id,asset_id,grant_id,grant_version,filename_reference,file_sha256,
                    platform_format,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.project_id, body.production_batch_id,
                 body.rights_clip_link_id, body.clip_id, body.asset_id, body.grant_id,
                 body.grant_version, body.filename_reference, file_sha,
                 body.platform_format, status, timestamp, timestamp),
            )
            audit(database, body.workspace_id, "DELIVERABLE_CREATED", "deliverable", item_id,
                  details={"status": status, "grant_id": body.grant_id})
        return {"id": item_id, "status": status}

    @router.put("/deliverables/{item_id}/status")
    def change_deliverable_status(item_id: str, body: dict,
                                  workspace_id: str = "local-agency"):
        allowed = {"DRAFT", "INTERNAL_REVIEW", "CLIENT_REVIEW", "APPROVED",
                   "REJECTED", "READY_FOR_DELIVERY", "DELIVERED", "SCHEDULED",
                   "PUBLISHED", "BLOCKED_RIGHTS", "WITHDRAWAL_REVIEW"}
        target = str(body.get("status", "")).upper()
        if target not in allowed:
            raise HTTPException(422, "Estado de entregable inválido.")
        if target in {"APPROVED", "DELIVERED", "PUBLISHED"}:
            reviewer = str(body.get("reviewer", "Operador local"))
            channel = str(body.get("channel", "MANUAL"))
            comments = str(body.get("comments", ""))
            evidence_id = body.get("evidence_id")
        else:
            reviewer = channel = comments = evidence_id = None
        timestamp = utc_now()
        with conn() as database:
            row = database.execute(
                "SELECT status,grant_id,asset_id FROM agency_deliverables WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Entregable no encontrado.")
            if row["status"] == "BLOCKED_RIGHTS" and target not in {"BLOCKED_RIGHTS", "WITHDRAWAL_REVIEW"}:
                raise HTTPException(409, "El entregable bloqueado por derechos no puede avanzar.")
            if target in {"APPROVED", "DELIVERED", "PUBLISHED"}:
                if not row["grant_id"] or not row["asset_id"]:
                    raise HTTPException(409, "Falta vincular derechos al entregable.")
                decision = policy.evaluate(
                    asset_id=row["asset_id"],
                    grant_id=row["grant_id"],
                    platform="other",
                    action="deliver",
                    use_context="AGENCY_SERVICE",
                )
                if decision["result"] != "ALLOWED":
                    raise HTTPException(
                        409,
                        f"Operación bloqueada por derechos: {decision['description']}",
                    )
            changed = database.execute(
                """UPDATE agency_deliverables SET status=?,delivered_at=?,
                   updated_at=? WHERE id=? AND workspace_id=? AND status=?""",
                (target, timestamp if target == "DELIVERED" else None,
                 timestamp, item_id, workspace_id, row["status"]),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "El entregable cambió durante la operación.")
            approval_id = None
            if target in {"APPROVED", "REJECTED"}:
                approval_id = uuid.uuid4().hex
                version = database.execute(
                    "SELECT COALESCE(MAX(version),0)+1 FROM agency_approvals WHERE deliverable_id=?",
                    (item_id,),
                ).fetchone()[0]
                database.execute(
                    """INSERT INTO agency_approvals
                       (id,workspace_id,deliverable_id,approval_type,status,reviewer,channel,
                        comments,evidence_id,approved_at,version,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (approval_id, workspace_id, item_id,
                     "CLIENT" if target == "APPROVED" else "CLIENT",
                     target, reviewer, channel, comments, evidence_id,
                     timestamp if target == "APPROVED" else None, version, timestamp),
                )
            database.execute(
                """INSERT INTO agency_delivery_events
                   (id,workspace_id,deliverable_id,event_type,actor,details,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, workspace_id, item_id,
                 "DELIVERABLE_STATUS_CHANGED", reviewer or "Operador local",
                 json.dumps({"from": row["status"], "to": target}),
                 timestamp),
            )
            audit(database, workspace_id, "DELIVERABLE_STATUS_CHANGED", "deliverable",
                  item_id, reviewer or "Operador local",
                  {"from": row["status"], "to": target})
        return {"id": item_id, "status": target}

    @router.get("/deliverables")
    def list_deliverables(workspace_id: str = "local-agency",
                          project_id: str | None = None,
                          page: int = 1, page_size: int = 25):
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with conn() as database:
            conditions = ["workspace_id=?"]
            params: list[object] = [workspace_id]
            if project_id:
                conditions.append("project_id=?")
                params.append(project_id)
            where = " AND ".join(conditions)
            total = database.execute(
                f"SELECT COUNT(*) FROM agency_deliverables WHERE {where}", params
            ).fetchone()[0]
            rows = database.execute(
                f"""SELECT * FROM agency_deliverables WHERE {where}
                    ORDER BY created_at DESC LIMIT ? OFFSET ?""",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {"items": [dict(row) for row in rows],
                "total": total, "page": page, "page_size": page_size}

    @router.post("/publication-targets", status_code=201)
    def create_publication_target(body: dict):
        workspace_id = str(body.get("workspace_id", "local-agency"))
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, workspace_id)
            project_id = str(body.get("project_id", "")).strip()
            if not database.execute(
                "SELECT 1 FROM agency_projects WHERE id=? AND workspace_id=?",
                (project_id, workspace_id),
            ).fetchone():
                raise HTTPException(404, "Proyecto no encontrado.")
            platform = str(body.get("platform", "")).strip().lower()
            destination_type = str(body.get("destination_type", "")).upper()
            if destination_type not in {"CREATOR_ACCOUNT", "AGENCY_ACCOUNT"}:
                raise HTTPException(422, "Tipo de destino inválido.")
            account_id = str(body.get("publishing_account_id", "")).strip()
            if account_id:
                account = database.execute(
                    "SELECT connection_id,platform FROM publishing_accounts WHERE connection_id=?",
                    (account_id,),
                ).fetchone()
                if not account or account["platform"].lower() != platform:
                    raise HTTPException(409, "La cuenta no está conectada o no corresponde a la plataforma.")
            database.execute(
                """INSERT INTO agency_publication_targets
                   (id,workspace_id,project_id,platform,destination_type,publishing_profile_id,
                    publishing_account_id,owner_type,authorized_at,status)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (item_id, workspace_id, project_id, platform, destination_type,
                 body.get("publishing_profile_id"), account_id or None,
                 body.get("owner_type", ""), timestamp, "ACTIVE"),
            )
            audit(database, workspace_id, "PUBLICATION_TARGET_CREATED",
                  "publication_target", item_id)
        return {"id": item_id}

    @router.post("/posting-plans", status_code=201)
    def create_posting_plan(body: dict):
        workspace_id = str(body.get("workspace_id", "local-agency"))
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, workspace_id)
            project_id = str(body.get("project_id", "")).strip()
            deliverable_id = str(body.get("deliverable_id", "")).strip()
            target_id = str(body.get("publication_target_id", "")).strip()
            project = database.execute(
                "SELECT status,engagement_id FROM agency_projects WHERE id=? AND workspace_id=?",
                (project_id, workspace_id),
            ).fetchone()
            if not project or project["status"] in {"COMPLETED", "CANCELLED"}:
                raise HTTPException(409, "El proyecto no está activo.")
            if project["engagement_id"]:
                engagement = database.execute(
                    "SELECT status FROM agency_engagements WHERE id=? AND workspace_id=?",
                    (project["engagement_id"], workspace_id),
                ).fetchone()
                if not engagement or engagement["status"] != "ACTIVE":
                    raise HTTPException(409, "El acuerdo comercial del proyecto no está activo.")
            else:
                raise HTTPException(409, "El proyecto no tiene un acuerdo comercial vinculado.")
            deliverable = database.execute(
                """SELECT status,grant_id,asset_id FROM agency_deliverables
                   WHERE id=? AND workspace_id=? AND project_id=?""",
                (deliverable_id, workspace_id, project_id),
            ).fetchone()
            if not deliverable or deliverable["status"] != "APPROVED":
                raise HTTPException(409, "El entregable debe estar aprobado antes de programarlo.")
            target = database.execute(
                """SELECT platform,destination_type,publishing_account_id,status
                   FROM agency_publication_targets
                   WHERE id=? AND workspace_id=? AND project_id=?""",
                (target_id, workspace_id, project_id),
            ).fetchone()
            if not target or target["status"] != "ACTIVE":
                raise HTTPException(404, "Destino de publicación no disponible.")
            use_context = "CREATOR_CHANNEL" if target["destination_type"] == "CREATOR_ACCOUNT" else "AGENCY_CHANNEL"
            decision = policy.evaluate(
                asset_id=deliverable["asset_id"],
                grant_id=deliverable["grant_id"],
                platform=target["platform"],
                action="publish",
                use_context=use_context,
                destination_account=target["publishing_account_id"] or "",
            )
            if decision["result"] != "ALLOWED":
                raise HTTPException(
                    409,
                    f"Publicación bloqueada por derechos: {decision['description']}",
                )
            database.execute(
                """INSERT INTO agency_posting_plans
                   (id,workspace_id,project_id,deliverable_id,publication_target_id,platform,
                    planned_at,status,title,description,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, workspace_id, project_id, deliverable_id, target_id,
                 target["platform"], body.get("planned_at"),
                 "APPROVED", str(body.get("title", "")), str(body.get("description", "")),
                 timestamp),
            )
            audit(database, workspace_id, "POSTING_PLAN_APPROVED", "posting_plan", item_id,
                  details={"rights_decision": decision["decision_id"]})
        return {"id": item_id, "status": "APPROVED",
                "rights_decision": decision["decision_id"]}

    @router.get("/publication-targets")
    def list_publication_targets(workspace_id: str = "local-agency",
                                 project_id: str | None = None):
        with conn() as database:
            if project_id:
                rows = database.execute(
                    "SELECT * FROM agency_publication_targets WHERE workspace_id=? AND project_id=?",
                    (workspace_id, project_id),
                ).fetchall()
            else:
                rows = database.execute(
                    "SELECT * FROM agency_publication_targets WHERE workspace_id=? ORDER BY authorized_at DESC",
                    (workspace_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/posting-plans")
    def list_posting_plans(workspace_id: str = "local-agency",
                           project_id: str | None = None):
        with conn() as database:
            if project_id:
                rows = database.execute(
                    "SELECT * FROM agency_posting_plans WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC",
                    (workspace_id, project_id),
                ).fetchall()
            else:
                rows = database.execute(
                    "SELECT * FROM agency_posting_plans WHERE workspace_id=? ORDER BY created_at DESC",
                    (workspace_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/posting-plans/{item_id}/execute")
    def execute_posting_plan(item_id: str, body: dict,
                             workspace_id: str = "local-agency"):
        if body.get("confirmed") is not True:
            raise HTTPException(422, "Se requiere confirmación explícita.")
        with conn() as database:
            plan = database.execute(
                "SELECT * FROM agency_posting_plans WHERE id=? AND workspace_id=?",
                (item_id, workspace_id),
            ).fetchone()
            if not plan:
                raise HTTPException(404, "Plan de publicación no encontrado.")
            if plan["status"] in {"PUBLISHED", "PUBLISHING"}:
                raise HTTPException(409, "La publicación ya fue iniciada.")
            target = database.execute(
                "SELECT * FROM agency_publication_targets WHERE id=? AND workspace_id=?",
                (plan["publication_target_id"], workspace_id),
            ).fetchone()
            deliverable = database.execute(
                "SELECT * FROM agency_deliverables WHERE id=? AND workspace_id=?",
                (plan["deliverable_id"], workspace_id),
            ).fetchone()
            project = database.execute(
                "SELECT project_code FROM agency_projects WHERE id=? AND workspace_id=?",
                (plan["project_id"], workspace_id),
            ).fetchone()
            if not target or not deliverable or not project:
                raise HTTPException(409, "El plan tiene relaciones incompletas.")
            if deliverable["status"] != "APPROVED":
                raise HTTPException(409, "El entregable ya no está aprobado.")
            if not target["publishing_profile_id"] or not target["publishing_account_id"]:
                raise HTTPException(409, "El destino no tiene perfil y cuenta fijados.")
            account = database.execute(
                """SELECT privacy_options FROM publishing_accounts
                   WHERE connection_id=? AND platform=?""",
                (target["publishing_account_id"], plan["platform"]),
            ).fetchone()
            if not account:
                raise HTTPException(409, "La cuenta social ya no está conectada.")
            profile_destination = database.execute(
                """SELECT 1 FROM publishing_profile_accounts
                   WHERE profile_id=? AND platform=? AND connection_id=?""",
                (target["publishing_profile_id"], plan["platform"],
                 target["publishing_account_id"]),
            ).fetchone()
            if not profile_destination:
                raise HTTPException(409, "La cuenta no pertenece al perfil fijado.")
            use_context = ("CREATOR_CHANNEL"
                           if target["destination_type"] == "CREATOR_ACCOUNT"
                           else "AGENCY_CHANNEL")
            decision = policy.evaluate(
                asset_id=deliverable["asset_id"],
                grant_id=deliverable["grant_id"],
                platform=plan["platform"],
                action="publish",
                use_context=use_context,
                destination_account=target["publishing_account_id"],
            )
            if decision["result"] != "ALLOWED":
                raise HTTPException(
                    409,
                    f"Publicación bloqueada por derechos: {decision['description']}",
                )
            reference = deliverable["filename_reference"].replace("\\", "/")
            parts = [part for part in reference.split("/") if part]
            clip_file = "/".join(parts[1:]) if len(parts) > 1 else parts[0]
            project_folder = parts[0] if len(parts) > 1 else project["project_code"]
            privacy_options = json.loads(account["privacy_options"] or "[]")
            if not privacy_options:
                raise HTTPException(409, "La cuenta no tiene opciones de privacidad disponibles.")
            changed = database.execute(
                "UPDATE agency_posting_plans SET status='PUBLISHING',updated_at=? WHERE id=? AND status='APPROVED'",
                (utc_now(), item_id),
            ).rowcount
            if changed != 1:
                raise HTTPException(409, "El plan cambió antes de ejecutarse.")
            audit(database, workspace_id, "POSTING_PLAN_EXECUTION_REQUESTED",
                  "posting_plan", item_id,
                  details={"rights_decision": decision["decision_id"]})
        try:
            import api as api_module
            publish_body = api_module.PublishRequest(
                request_id=str(uuid.uuid4()),
                project=project_folder,
                clip_file=clip_file,
                clip_id=deliverable["clip_id"],
                platforms=[plan["platform"]],
                title=str(plan["title"] or deliverable["clip_id"]),
                caption=str(plan["description"] or ""),
                privacy={plan["platform"]: privacy_options[0]},
                confirmed=True,
                profile_id=target["publishing_profile_id"],
                connections={plan["platform"]: target["publishing_account_id"]},
            )
            result = api_module.publish_approved_clip(publish_body)
        except Exception as exc:
            with conn() as database:
                database.execute(
                    "UPDATE agency_posting_plans SET status='FAILED',error_message=?,updated_at=? WHERE id=?",
                    (str(exc)[:1000], utc_now(), item_id),
                )
                audit(database, workspace_id, "POSTING_PLAN_FAILED",
                      "posting_plan", item_id, details={"error": str(exc)[:1000]})
            raise HTTPException(409, "No fue posible iniciar la publicación existente.") from exc
        return {"id": item_id, "status": "PUBLISHING", "publishing": result,
                "rights_decision": decision["decision_id"]}

    @router.post("/service-packages", status_code=201)
    def create_service_package(body: dict):
        workspace_id = str(body.get("workspace_id", "local-agency"))
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        price = int(body.get("price_minor", 0))
        if price < 0:
            raise HTTPException(422, "El precio no puede ser negativo.")
        with conn() as database:
            ensure_workspace(database, workspace_id)
            database.execute(
                """INSERT INTO agency_service_packages
                   (id,workspace_id,name,description,clips_included,source_duration_max,
                    revisions_included,platforms,deliverables,validity_days,price_minor,
                    currency,conditions,active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, workspace_id, str(body.get("name", "")).strip(),
                 str(body.get("description", "")),
                 int(body.get("clips_included", 0)),
                 body.get("source_duration_max"),
                 int(body.get("revisions_included", 0)),
                 json.dumps(body.get("platforms", [])),
                 json.dumps(body.get("deliverables", [])),
                 body.get("validity_days"),
                 price, str(body.get("currency", "COP")),
                 str(body.get("conditions", "")), 1, timestamp, timestamp),
            )
        return {"id": item_id}

    @router.get("/service-packages")
    def list_service_packages(workspace_id: str = "local-agency"):
        with conn() as database:
            rows = database.execute(
                "SELECT * FROM agency_service_packages WHERE workspace_id=? AND active=1 ORDER BY name",
                (workspace_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @router.get("/quotes")
    def list_quotes(workspace_id: str = "local-agency",
                    status: str | None = None, page: int = 1, page_size: int = 25):
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with conn() as database:
            conditions = ["q.workspace_id=?"]
            params: list[object] = [workspace_id]
            if status:
                conditions.append("q.status=?")
                params.append(status)
            where = " AND ".join(conditions)
            total = database.execute(
                f"SELECT COUNT(*) FROM agency_quotes q WHERE {where}", params
            ).fetchone()[0]
            rows = database.execute(
                f"""SELECT q.*,c.display_name AS client_name
                    FROM agency_quotes q JOIN agency_clients c ON c.id=q.client_id
                    WHERE {where} ORDER BY q.created_at DESC LIMIT ? OFFSET ?""",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {"items": [dict(row) for row in rows],
                "total": total, "page": page, "page_size": page_size}

    @router.post("/payments", status_code=201)
    def create_payment(body: AgencyPaymentCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if not database.execute(
                "SELECT 1 FROM agency_clients WHERE id=? AND workspace_id=?",
                (body.client_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Cliente no encontrado.")
            if body.transaction_reference:
                duplicate = database.execute(
                    """SELECT 1 FROM agency_payments
                       WHERE workspace_id=? AND transaction_reference=?""",
                    (body.workspace_id, body.transaction_reference),
                ).fetchone()
                if duplicate:
                    raise HTTPException(409, "La referencia de pago ya fue registrada.")
            contracted = database.execute(
                """SELECT COALESCE(SUM(q.total_minor),0)
                   FROM agency_quotes q
                   WHERE q.workspace_id=? AND q.client_id=? AND q.status='ACCEPTED'""",
                (body.workspace_id, body.client_id),
            ).fetchone()[0]
            received = database.execute(
                """SELECT COALESCE(SUM(amount_minor),0) FROM agency_payments
                   WHERE workspace_id=? AND client_id=? AND status='REGISTERED'""",
                (body.workspace_id, body.client_id),
            ).fetchone()[0]
            if contracted and received + body.amount_minor > contracted:
                raise HTTPException(
                    409,
                    "El pago supera el saldo disponible de las cotizaciones aceptadas.",
                )
            database.execute(
                """INSERT INTO agency_payments
                   (id,workspace_id,client_id,amount_minor,currency,payment_method,
                    transaction_reference,paid_at,status,notes,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.client_id, body.amount_minor,
                 body.currency, body.payment_method, body.transaction_reference,
                 body.paid_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                 body.status, body.notes, timestamp),
            )
            audit(database, body.workspace_id, "PAYMENT_REGISTERED", "payment", item_id,
                  details={"amount_minor": body.amount_minor, "currency": body.currency})
        return {"id": item_id}

    @router.post("/expenses", status_code=201)
    def create_expense(body: AgencyExpenseCreate):
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        with conn() as database:
            ensure_workspace(database, body.workspace_id)
            if body.project_id and not database.execute(
                "SELECT 1 FROM agency_projects WHERE id=? AND workspace_id=?",
                (body.project_id, body.workspace_id),
            ).fetchone():
                raise HTTPException(404, "Proyecto no encontrado.")
            database.execute(
                """INSERT INTO agency_expenses
                   (id,workspace_id,project_id,category,description,amount_minor,currency,
                    occurred_at,payment_status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.workspace_id, body.project_id, body.category,
                 body.description, body.amount_minor, body.currency,
                 body.occurred_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                 body.payment_status, timestamp),
            )
            audit(database, body.workspace_id, "EXPENSE_REGISTERED", "expense", item_id,
                  details={"amount_minor": body.amount_minor, "currency": body.currency})
        return {"id": item_id}

    @router.post("/billing-periods", status_code=201)
    def create_billing_period(body: dict):
        workspace_id = str(body.get("workspace_id", "local-agency"))
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        period_start = str(body.get("period_start", "")).strip()
        period_end = str(body.get("period_end", "")).strip()
        expected = int(body.get("expected_amount_minor", 0))
        engagement_id = str(body.get("engagement_id", "")).strip()
        if not period_start or not period_end or expected < 0:
            raise HTTPException(422, "Periodo o importe inválido.")
        with conn() as database:
            ensure_workspace(database, workspace_id)
            engagement = database.execute(
                "SELECT id,status FROM agency_engagements WHERE id=? AND workspace_id=?",
                (engagement_id, workspace_id),
            ).fetchone()
            if not engagement or engagement["status"] != "ACTIVE":
                raise HTTPException(409, "El acuerdo no está activo.")
            database.execute(
                """INSERT INTO agency_billing_periods
                   (id,workspace_id,engagement_id,period_start,period_end,
                    expected_amount_minor,currency,status,due_at,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (item_id, workspace_id, engagement_id, period_start, period_end,
                 expected, str(body.get("currency", "COP")), "OPEN",
                 body.get("due_at"), timestamp),
            )
            audit(database, workspace_id, "BILLING_PERIOD_CREATED",
                  "billing_period", item_id)
        return {"id": item_id}

    @router.post("/payment-allocations", status_code=201)
    def allocate_payment(body: dict):
        workspace_id = str(body.get("workspace_id", "local-agency"))
        item_id = uuid.uuid4().hex
        timestamp = utc_now()
        payment_id = str(body.get("payment_id", "")).strip()
        project_id = body.get("project_id")
        period_id = body.get("billing_period_id")
        amount = int(body.get("amount_minor", 0))
        allocation_type = str(body.get("allocation_type", "PAYMENT"))
        if amount <= 0:
            raise HTTPException(422, "La asignación debe tener un importe positivo.")
        with conn() as database:
            ensure_workspace(database, workspace_id)
            payment = database.execute(
                """SELECT amount_minor,status FROM agency_payments
                   WHERE id=? AND workspace_id=?""",
                (payment_id, workspace_id),
            ).fetchone()
            if not payment or payment["status"] != "REGISTERED":
                raise HTTPException(409, "El pago no está registrado.")
            allocated = database.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM agency_payment_allocations WHERE payment_id=?",
                (payment_id,),
            ).fetchone()[0]
            if allocated + amount > payment["amount_minor"]:
                raise HTTPException(409, "La asignación supera el importe recibido.")
            if project_id:
                if not database.execute(
                    "SELECT 1 FROM agency_projects WHERE id=? AND workspace_id=?",
                    (project_id, workspace_id),
                ).fetchone():
                    raise HTTPException(404, "Proyecto no encontrado.")
            database.execute(
                """INSERT INTO agency_payment_allocations
                   (id,workspace_id,payment_id,project_id,billing_period_id,
                    allocation_type,amount_minor,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (item_id, workspace_id, payment_id, project_id, period_id,
                 allocation_type, amount, timestamp),
            )
            audit(database, workspace_id, "PAYMENT_ALLOCATED",
                  "payment", payment_id,
                  details={"allocation_id": item_id, "amount_minor": amount})
        return {"id": item_id}

    @router.get("/finance/summary")
    def finance_summary(workspace_id: str = "local-agency",
                        project_id: str | None = None):
        with conn() as database:
            if project_id:
                client = database.execute(
                    "SELECT client_id FROM agency_projects WHERE id=? AND workspace_id=?",
                    (project_id, workspace_id),
                ).fetchone()
                if not client:
                    raise HTTPException(404, "Proyecto no encontrado.")
                payments = database.execute(
                    """SELECT COALESCE(SUM(p.amount_minor),0) FROM agency_payments p
                       JOIN agency_payment_allocations a ON a.payment_id=p.id
                       WHERE p.workspace_id=? AND a.project_id=? AND p.status='REGISTERED'""",
                    (workspace_id, project_id),
                ).fetchone()[0]
                expenses = database.execute(
                    """SELECT COALESCE(SUM(amount_minor),0) FROM agency_expenses
                       WHERE workspace_id=? AND project_id=? AND payment_status!='VOID'""",
                    (workspace_id, project_id),
                ).fetchone()[0]
                budget = database.execute(
                    "SELECT COALESCE(estimated_budget_minor,0) FROM agency_projects WHERE id=?",
                    (project_id,),
                ).fetchone()[0]
            else:
                payments = database.execute(
                    "SELECT COALESCE(SUM(amount_minor),0) FROM agency_payments WHERE workspace_id=? AND status='REGISTERED'",
                    (workspace_id,),
                ).fetchone()[0]
                expenses = database.execute(
                    "SELECT COALESCE(SUM(amount_minor),0) FROM agency_expenses WHERE workspace_id=? AND payment_status!='VOID'",
                    (workspace_id,),
                ).fetchone()[0]
                budget = 0
        return {
            "payments_received_minor": payments,
            "expenses_minor": expenses,
            "operating_margin_minor": payments - expenses,
            "estimated_budget_minor": budget,
        }

    @router.get("/audit")
    def agency_audit(workspace_id: str = "local-agency",
                     limit: int = 100):
        limit = max(1, min(limit, 1000))
        with conn() as database:
            rows = database.execute(
                """SELECT * FROM agency_audit_events WHERE workspace_id=?
                   ORDER BY created_at DESC LIMIT ?""",
                (workspace_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    return router
