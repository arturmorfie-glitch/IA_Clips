from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migrate(db_path: Path) -> list[str]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("""CREATE TABLE IF NOT EXISTS agency_schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )""")
        existing = {row["version"] for row in conn.execute("SELECT version FROM agency_schema_migrations")}
        if 3 not in existing:
            backup_path = db_path.with_name(db_path.stem + ".agency-backup.sqlite")
            backup = sqlite3.connect(str(backup_path), timeout=30)
            try:
                conn.backup(backup)
            finally:
                backup.close()
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS agency_workspaces (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, timezone TEXT NOT NULL DEFAULT 'America/Bogota',
                currency TEXT NOT NULL DEFAULT 'COP', status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            INSERT OR IGNORE INTO agency_workspaces
                (id,name,timezone,currency,status,created_at,updated_at)
                VALUES ('local-agency','Agencia local','America/Bogota','COP','ACTIVE',
                        strftime('%Y-%m-%dT%H:%M:%SZ','now'),strftime('%Y-%m-%dT%H:%M:%SZ','now'));
            CREATE TABLE IF NOT EXISTS agency_users (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, display_name TEXT NOT NULL,
                role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id)
            );
            CREATE TABLE IF NOT EXISTS agency_clients (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_type TEXT NOT NULL,
                legal_name TEXT, display_name TEXT NOT NULL, commercial_name TEXT,
                country TEXT, city TEXT, email TEXT, phone TEXT, website TEXT,
                tax_reference TEXT, status TEXT NOT NULL, acquisition_source TEXT,
                acquisition_notes TEXT, assigned_operator TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, archived_at TEXT,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id)
            );
            CREATE TABLE IF NOT EXISTS agency_contacts (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                name TEXT NOT NULL, role TEXT, email TEXT, phone TEXT,
                preferred_contact_channel TEXT, is_primary INTEGER NOT NULL DEFAULT 0,
                notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id)
            );
            CREATE TABLE IF NOT EXISTS agency_client_creators (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                creator_id TEXT NOT NULL, relationship_type TEXT, start_date TEXT,
                end_date TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE', notes TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id)
            );
            CREATE TABLE IF NOT EXISTS agency_services (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, service_code TEXT NOT NULL,
                name TEXT NOT NULL, description TEXT, service_category TEXT,
                default_price_minor INTEGER NOT NULL CHECK(default_price_minor >= 0),
                currency TEXT NOT NULL DEFAULT 'COP',
                billing_model TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                UNIQUE(workspace_id,service_code)
            );
            CREATE TABLE IF NOT EXISTS agency_service_packages (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL,
                description TEXT, clips_included INTEGER NOT NULL DEFAULT 0,
                source_duration_max INTEGER, revisions_included INTEGER NOT NULL DEFAULT 0,
                platforms TEXT, deliverables TEXT, validity_days INTEGER,
                price_minor INTEGER NOT NULL CHECK(price_minor >= 0), currency TEXT NOT NULL,
                conditions TEXT, active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id)
            );
            CREATE TABLE IF NOT EXISTS agency_quotes (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                quote_number TEXT NOT NULL, issue_date TEXT NOT NULL, valid_until TEXT,
                status TEXT NOT NULL DEFAULT 'DRAFT', currency TEXT NOT NULL,
                subtotal_minor INTEGER NOT NULL, discount_minor INTEGER NOT NULL,
                total_minor INTEGER NOT NULL, notes TEXT, terms_snapshot TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id),
                UNIQUE(workspace_id,quote_number)
            );
            CREATE TABLE IF NOT EXISTS agency_quote_items (
                id TEXT PRIMARY KEY, quote_id TEXT NOT NULL,
                service_id TEXT, description TEXT NOT NULL, quantity INTEGER NOT NULL,
                unit_price_minor INTEGER NOT NULL, discount_minor INTEGER NOT NULL,
                total_minor INTEGER NOT NULL, period TEXT, conditions TEXT,
                FOREIGN KEY(quote_id) REFERENCES agency_quotes(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS agency_engagements (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                quote_id TEXT, agreement_reference TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE',
                start_date TEXT NOT NULL, end_date TEXT, billing_model TEXT NOT NULL,
                currency TEXT NOT NULL, commercial_terms TEXT, acceptance_method TEXT,
                acceptance_evidence_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id)
            );
            CREATE TABLE IF NOT EXISTS agency_projects (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                engagement_id TEXT, project_code TEXT NOT NULL, name TEXT NOT NULL,
                description TEXT, status TEXT NOT NULL DEFAULT 'PLANNING',
                priority TEXT NOT NULL DEFAULT 'NORMAL', start_date TEXT, deadline TEXT,
                completion_date TEXT, assigned_operator TEXT,
                estimated_budget_minor INTEGER NOT NULL DEFAULT 0, currency TEXT NOT NULL,
                notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id),
                FOREIGN KEY(engagement_id) REFERENCES agency_engagements(id),
                UNIQUE(workspace_id,project_code)
            );
            CREATE TABLE IF NOT EXISTS agency_project_creators (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                creator_id TEXT NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id),
                UNIQUE(project_id,creator_id)
            );
            CREATE TABLE IF NOT EXISTS agency_tasks (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                title TEXT NOT NULL, description TEXT, task_type TEXT,
                status TEXT NOT NULL DEFAULT 'TODO', priority TEXT NOT NULL DEFAULT 'NORMAL',
                assigned_operator TEXT, due_at TEXT, completed_at TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id)
            );
            CREATE TABLE IF NOT EXISTS agency_batches (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                creator_id TEXT, asset_id TEXT, source_job_id TEXT,
                status TEXT NOT NULL DEFAULT 'PLANNING', clips_target INTEGER NOT NULL DEFAULT 0,
                clips_generated INTEGER NOT NULL DEFAULT 0, clips_approved INTEGER NOT NULL DEFAULT 0,
                started_at TEXT, completed_at TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id)
            );
            CREATE TABLE IF NOT EXISTS agency_deliverables (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                production_batch_id TEXT, rights_clip_link_id TEXT, clip_id TEXT NOT NULL,
                asset_id TEXT, grant_id TEXT, grant_version INTEGER, filename_reference TEXT NOT NULL,
                file_sha256 TEXT, platform_format TEXT, duration REAL,
                status TEXT NOT NULL DEFAULT 'DRAFT', delivered_at TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id),
                UNIQUE(project_id,clip_id,filename_reference)
            );
            CREATE TABLE IF NOT EXISTS agency_delivery_events (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, deliverable_id TEXT NOT NULL,
                event_type TEXT NOT NULL, actor TEXT, details TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(deliverable_id) REFERENCES agency_deliverables(id)
            );
            CREATE TABLE IF NOT EXISTS agency_approvals (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, deliverable_id TEXT NOT NULL,
                approval_type TEXT NOT NULL, status TEXT NOT NULL,
                reviewer TEXT, channel TEXT, comments TEXT, evidence_id TEXT,
                approved_at TEXT, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(deliverable_id) REFERENCES agency_deliverables(id)
            );
            CREATE TABLE IF NOT EXISTS agency_approval_events (
                id TEXT PRIMARY KEY, approval_id TEXT NOT NULL, event_type TEXT NOT NULL,
                actor TEXT, details TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(approval_id) REFERENCES agency_approvals(id)
            );
            CREATE TABLE IF NOT EXISTS agency_publication_targets (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                platform TEXT NOT NULL, destination_type TEXT NOT NULL,
                publishing_profile_id TEXT, publishing_account_id TEXT, owner_type TEXT,
                authorized_at TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE',
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id)
            );
            CREATE TABLE IF NOT EXISTS agency_posting_plans (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT NOT NULL,
                deliverable_id TEXT NOT NULL, publication_target_id TEXT NOT NULL,
                platform TEXT NOT NULL, planned_at TEXT, status TEXT NOT NULL DEFAULT 'DRAFT',
                title TEXT, description TEXT, remote_post_id TEXT, published_at TEXT,
                error_message TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id),
                FOREIGN KEY(deliverable_id) REFERENCES agency_deliverables(id),
                UNIQUE(deliverable_id,publication_target_id)
            );
            CREATE TABLE IF NOT EXISTS agency_billing_periods (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, engagement_id TEXT NOT NULL,
                period_start TEXT NOT NULL, period_end TEXT NOT NULL,
                expected_amount_minor INTEGER NOT NULL, currency TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN', issued_at TEXT, due_at TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(engagement_id) REFERENCES agency_engagements(id)
            );
            CREATE TABLE IF NOT EXISTS agency_payments (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, client_id TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK(amount_minor > 0), currency TEXT NOT NULL,
                payment_method TEXT, transaction_reference TEXT, paid_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'REGISTERED', notes TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(client_id) REFERENCES agency_clients(id),
                UNIQUE(workspace_id,transaction_reference)
            );
            CREATE TABLE IF NOT EXISTS agency_payment_allocations (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, payment_id TEXT NOT NULL,
                project_id TEXT, billing_period_id TEXT, allocation_type TEXT NOT NULL,
                amount_minor INTEGER NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(payment_id) REFERENCES agency_payments(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id)
            );
            CREATE TABLE IF NOT EXISTS agency_expenses (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id TEXT,
                category TEXT NOT NULL, description TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK(amount_minor > 0),
                currency TEXT NOT NULL, occurred_at TEXT NOT NULL,
                payment_status TEXT NOT NULL DEFAULT 'PENDING',
                evidence_reference TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id),
                FOREIGN KEY(project_id) REFERENCES agency_projects(id)
            );
            CREATE TABLE IF NOT EXISTS agency_audit_events (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, event_type TEXT NOT NULL,
                entity_type TEXT NOT NULL, entity_id TEXT, actor TEXT, details TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(workspace_id) REFERENCES agency_workspaces(id)
            );
            """)
            conn.execute("INSERT INTO agency_schema_migrations(version,name,applied_at) VALUES (3,?,?)",
                         ("agency-v3", utc_now()))
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_clients_workspace_status ON agency_clients(workspace_id,status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_projects_workspace_status ON agency_projects(workspace_id,status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_projects_client ON agency_projects(client_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_tasks_project_status ON agency_tasks(project_id,status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_deliverables_project_status ON agency_deliverables(project_id,status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_posting_project_status ON agency_posting_plans(project_id,status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_payments_client ON agency_payments(client_id,paid_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_expenses_project ON agency_expenses(project_id,occurred_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agency_audit_created ON agency_audit_events(created_at)")
            conn.commit()
        applied = []
        if 3 not in existing:
            applied.append("agency-v3")
        existing = {row["version"] for row in conn.execute("SELECT version FROM agency_schema_migrations")}
        if 4 not in existing:
            posting_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(agency_posting_plans)").fetchall()
            }
            if "updated_at" not in posting_columns:
                conn.execute("ALTER TABLE agency_posting_plans ADD COLUMN updated_at TEXT")
            conn.execute(
                "UPDATE agency_posting_plans SET updated_at=created_at WHERE updated_at IS NULL"
            )
            conn.execute(
                "INSERT INTO agency_schema_migrations(version,name,applied_at) VALUES (4,?,?)",
                ("agency-posting-v4", utc_now()),
            )
            conn.commit()
            applied.append("agency-posting-v4")
        else:
            conn.commit()
        return applied
    finally:
        conn.close()
