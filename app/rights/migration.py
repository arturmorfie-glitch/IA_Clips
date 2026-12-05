from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migrate(db_path: Path) -> list[str]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    needs_migration = True
    if db_path.exists():
        probe = sqlite3.connect(str(db_path), timeout=30)
        try:
            table = probe.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rights_schema_migrations'"
            ).fetchone()
            if table:
                needs_migration = probe.execute(
                    "SELECT 1 FROM rights_schema_migrations WHERE version=1"
                ).fetchone() is None
        finally:
            probe.close()
    if needs_migration and db_path.exists():
        backup = db_path.with_name(db_path.stem + ".rights-backup.sqlite")
        source = sqlite3.connect(str(db_path), timeout=30)
        target = sqlite3.connect(str(backup), timeout=30)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

    applied: list[str] = []
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("""CREATE TABLE IF NOT EXISTS rights_schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )""")
        existing = {row["version"] for row in conn.execute("SELECT version FROM rights_schema_migrations")}
        if 1 not in existing:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS rights_creators (
                id TEXT PRIMARY KEY, display_name TEXT NOT NULL, legal_name TEXT,
                creator_type TEXT NOT NULL, description TEXT, country TEXT,
                preferred_language TEXT NOT NULL DEFAULT 'es', primary_contact TEXT,
                email TEXT, phone TEXT, notes TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rights_social_profiles (
                id TEXT PRIMARY KEY, creator_id TEXT NOT NULL,
                platform TEXT NOT NULL, username TEXT, url TEXT, account_id TEXT,
                verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
                created_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES rights_creators(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_representatives (
                id TEXT PRIMARY KEY, creator_id TEXT NOT NULL, name TEXT NOT NULL,
                organization TEXT, role TEXT, email TEXT, phone TEXT, social_profiles TEXT,
                authority_status TEXT NOT NULL DEFAULT 'UNVERIFIED', authority_scope TEXT,
                authority_start TEXT, authority_end TEXT, verification_notes TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES rights_creators(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_holders (
                id TEXT PRIMARY KEY, holder_type TEXT NOT NULL, name TEXT NOT NULL,
                legal_name TEXT, country TEXT, contact TEXT, identification_reference TEXT,
                notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rights_assets (
                id TEXT PRIMARY KEY, creator_id TEXT, source_job_id TEXT,
                source_type TEXT NOT NULL, source_url TEXT, source_title TEXT,
                source_description TEXT, original_filename TEXT, original_sha256 TEXT,
                source_duration REAL, source_platform TEXT, published_at TEXT,
                imported_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES rights_creators(id) ON DELETE SET NULL
            );
            CREATE TABLE IF NOT EXISTS rights_grants (
                id TEXT PRIMARY KEY, creator_id TEXT NOT NULL, rights_holder_id TEXT NOT NULL,
                representative_id TEXT, version INTEGER NOT NULL DEFAULT 1,
                parent_grant_id TEXT, title TEXT NOT NULL, authorization_type TEXT NOT NULL,
                grantor_identity TEXT, authority_verified INTEGER NOT NULL DEFAULT 0,
                approval_status TEXT NOT NULL DEFAULT 'DRAFT', validity_start TEXT NOT NULL,
                validity_end TEXT, territory_scope TEXT NOT NULL, language_scope TEXT NOT NULL,
                commercial_use_allowed INTEGER NOT NULL DEFAULT 0,
                monetization_allowed INTEGER NOT NULL DEFAULT 0,
                attribution_required INTEGER NOT NULL DEFAULT 0,
                sublicensing_allowed INTEGER NOT NULL DEFAULT 0,
                agency_service_allowed INTEGER NOT NULL DEFAULT 0,
                client_delivery_allowed INTEGER NOT NULL DEFAULT 0,
                publication_on_creator_accounts_allowed INTEGER NOT NULL DEFAULT 0,
                publication_on_agency_accounts_allowed INTEGER NOT NULL DEFAULT 0,
                paid_promotion_allowed INTEGER NOT NULL DEFAULT 0,
                revenue_terms TEXT, limitations TEXT, approved_by TEXT, approved_at TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES rights_creators(id),
                FOREIGN KEY(rights_holder_id) REFERENCES rights_holders(id),
                FOREIGN KEY(representative_id) REFERENCES rights_representatives(id)
            );
            CREATE TABLE IF NOT EXISTS rights_grant_platforms (
                grant_id TEXT NOT NULL, platform TEXT NOT NULL,
                PRIMARY KEY(grant_id, platform),
                FOREIGN KEY(grant_id) REFERENCES rights_grants(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_grant_actions (
                grant_id TEXT NOT NULL, action TEXT NOT NULL,
                PRIMARY KEY(grant_id, action),
                FOREIGN KEY(grant_id) REFERENCES rights_grants(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_grant_assets (
                grant_id TEXT NOT NULL, asset_id TEXT NOT NULL,
                scope_type TEXT NOT NULL DEFAULT 'ASSET',
                scope_start TEXT, scope_end TEXT,
                PRIMARY KEY(grant_id, asset_id),
                FOREIGN KEY(grant_id) REFERENCES rights_grants(id) ON DELETE CASCADE,
                FOREIGN KEY(asset_id) REFERENCES rights_assets(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_evidence (
                id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, evidence_type TEXT NOT NULL,
                original_filename TEXT NOT NULL, stored_filename TEXT NOT NULL,
                storage_reference TEXT NOT NULL, sha256 TEXT NOT NULL, mime_type TEXT,
                size_bytes INTEGER NOT NULL, source_url TEXT, captured_at TEXT,
                received_at TEXT NOT NULL, submitted_by TEXT, verification_status TEXT NOT NULL,
                verification_notes TEXT, created_at TEXT NOT NULL,
                FOREIGN KEY(grant_id) REFERENCES rights_grants(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_audit_events (
                id TEXT PRIMARY KEY, event_type TEXT NOT NULL, entity_type TEXT NOT NULL,
                entity_id TEXT, actor TEXT, details TEXT, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rights_clip_links (
                id TEXT PRIMARY KEY, source_asset_id TEXT NOT NULL, grant_id TEXT NOT NULL,
                grant_version INTEGER NOT NULL, project TEXT NOT NULL, clip_file TEXT NOT NULL,
                clip_id TEXT NOT NULL, linked_at TEXT NOT NULL, rights_snapshot TEXT NOT NULL,
                UNIQUE(project, clip_file, clip_id),
                FOREIGN KEY(source_asset_id) REFERENCES rights_assets(id),
                FOREIGN KEY(grant_id) REFERENCES rights_grants(id)
            );
            CREATE TABLE IF NOT EXISTS rights_policy_decisions (
                id TEXT PRIMARY KEY, asset_id TEXT, grant_id TEXT, action TEXT NOT NULL,
                platform TEXT, destination_account TEXT, use_context TEXT NOT NULL,
                territory TEXT, result TEXT NOT NULL, reason_code TEXT, reason_description TEXT,
                evidence_snapshot TEXT, policy_version TEXT NOT NULL, evaluated_at TEXT NOT NULL
            );
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_assets_creator ON rights_assets(creator_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_grants_creator ON rights_grants(creator_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_grants_holder ON rights_grants(rights_holder_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_grants_status ON rights_grants(approval_status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_grants_validity ON rights_grants(validity_start, validity_end)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_clip_asset ON rights_clip_links(source_asset_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_clip_grant ON rights_clip_links(grant_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_evidence_grant ON rights_evidence(grant_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rights_audit_created ON rights_audit_events(created_at)")
            conn.execute("INSERT INTO rights_schema_migrations(version, name, applied_at) VALUES (1, 'rights-manager-v1', ?)", (utc_now(),))
            applied.append("rights-manager-v1")
        existing = {row["version"] for row in conn.execute("SELECT version FROM rights_schema_migrations")}
        if 2 not in existing:
            representative_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(rights_representatives)").fetchall()
            }
            if "identity_status" not in representative_columns:
                conn.execute("ALTER TABLE rights_representatives ADD COLUMN identity_status TEXT NOT NULL DEFAULT 'UNVERIFIED'")
            if "authority_evidence_id" not in representative_columns:
                conn.execute("ALTER TABLE rights_representatives ADD COLUMN authority_evidence_id TEXT")
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS rights_representative_evidence (
                representative_id TEXT NOT NULL,
                evidence_id TEXT NOT NULL,
                linked_at TEXT NOT NULL,
                PRIMARY KEY(representative_id, evidence_id),
                FOREIGN KEY(representative_id) REFERENCES rights_representatives(id) ON DELETE CASCADE,
                FOREIGN KEY(evidence_id) REFERENCES rights_evidence(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS rights_grant_drafts (
                id TEXT PRIMARY KEY,
                grant_id TEXT,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_rights_drafts_grant
                ON rights_grant_drafts(grant_id);
            """)
            conn.execute(
                "INSERT INTO rights_schema_migrations(version, name, applied_at) VALUES (2, 'rights-representative-drafts-v2', ?)",
                (utc_now(),),
            )
            applied.append("rights-representative-drafts-v2")
        conn.commit()
    finally:
        conn.close()
    return applied
