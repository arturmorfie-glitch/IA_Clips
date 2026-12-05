import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api
from rights.policy import RightsPolicyService


class RightsManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "rights-test.sqlite"
        patcher = patch.object(api, "DB", self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        api.init_db()
        api.init_db()
        self.client = TestClient(
            api.app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 51000),
        )

    def add_creator_holder_asset(self):
        creator = self.client.post("/api/rights/creators", json={
            "display_name": "Creadora prueba",
            "creator_type": "Streamer",
            "country": "Colombia",
        })
        self.assertEqual(creator.status_code, 201)
        creator_id = creator.json()["id"]
        holder = self.client.post("/api/rights/holders", json={
            "holder_type": "Persona",
            "name": "Titular prueba",
        })
        self.assertEqual(holder.status_code, 201)
        asset = self.client.post("/api/rights/assets", json={
            "creator_id": creator_id,
            "source_type": "local_file",
            "original_filename": "stream.mp4",
        })
        self.assertEqual(asset.status_code, 201)
        return creator_id, holder.json()["id"], asset.json()["id"]

    def create_active_grant(self, platforms=None, monetization=False, agency_channel=True):
        creator_id, holder_id, asset_id = self.add_creator_holder_asset()
        now = datetime.now(timezone.utc)
        grant = self.client.post("/api/rights/grants", json={
            "creator_id": creator_id,
            "rights_holder_id": holder_id,
            "title": "Licencia prueba",
            "validity_start": now.isoformat(),
            "validity_end": (now + timedelta(days=30)).isoformat(),
            "territory_scope": ["CO"],
            "language_scope": ["es"],
            "commercial_use_allowed": True,
            "monetization_allowed": monetization,
            "agency_service_allowed": True,
            "publication_on_creator_accounts_allowed": True,
            "publication_on_agency_accounts_allowed": agency_channel,
            "platforms": platforms or ["tiktok"],
            "actions": ["edit", "publish", "deliver"],
            "asset_ids": [asset_id],
        })
        self.assertEqual(grant.status_code, 201)
        grant_id = grant.json()["id"]
        with api.db() as conn:
            conn.execute(
                """INSERT INTO rights_evidence
                   (id,grant_id,evidence_type,original_filename,stored_filename,storage_reference,
                    sha256,mime_type,size_bytes,received_at,verification_status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, grant_id, "Contrato firmado", "contrato.pdf",
                 "contrato.pdf", "C:\\\\Temp\\\\contrato.pdf", "a" * 64,
                 "application/pdf", 10, now.isoformat(), "VERIFIED", now.isoformat()),
            )
        submitted = self.client.post(
            f"/api/rights/grants/{grant_id}/submit",
            json={"approved_by": "Operador prueba", "notes": "Enviar"},
        )
        self.assertEqual(submitted.status_code, 200)
        approved = self.client.post(
            f"/api/rights/grants/{grant_id}/approve",
            json={"approved_by": "Operador prueba", "notes": "Aprobada"},
        )
        self.assertEqual(approved.status_code, 200)
        return creator_id, holder_id, asset_id, grant_id

    def test_migration_is_idempotent_and_tables_exist(self):
        api.init_db()
        with api.db() as conn:
            tables = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'rights_%'"
                ).fetchall()
            }
            versions = conn.execute(
                "SELECT COUNT(*) FROM rights_schema_migrations"
            ).fetchone()[0]
        self.assertIn("rights_creators", tables)
        self.assertIn("rights_grants", tables)
        self.assertEqual(versions, 1)

    def test_platform_and_monetization_are_enforced(self):
        _, _, asset_id, grant_id = self.create_active_grant(
            platforms=["tiktok"], monetization=False
        )
        policy = RightsPolicyService(self.db)
        youtube = policy.evaluate(
            asset_id=asset_id, grant_id=grant_id, platform="youtube",
            action="publish", use_context="AGENCY_CHANNEL",
        )
        tiktok = policy.evaluate(
            asset_id=asset_id, grant_id=grant_id, platform="tiktok",
            action="publish", use_context="AGENCY_CHANNEL",
        )
        monetized = policy.evaluate(
            asset_id=asset_id, grant_id=grant_id, platform="tiktok",
            action="publish", use_context="PAID_ADVERTISING",
        )
        self.assertEqual(youtube["result"], "DENIED")
        self.assertEqual(youtube["reason_code"], "PLATFORM_NOT_ALLOWED")
        self.assertEqual(tiktok["result"], "ALLOWED", tiktok)
        self.assertIn(monetized["reason_code"], {"MONETIZATION_DENIED", "PAID_PROMOTION_DENIED"})

    def test_revocation_blocks_new_evaluation_immediately(self):
        _, _, asset_id, grant_id = self.create_active_grant(platforms=["tiktok"])
        revoked = self.client.post(
            f"/api/rights/grants/{grant_id}/revoke",
            json={"approved_by": "Operador prueba", "notes": "Revocación"},
        )
        self.assertEqual(revoked.status_code, 200)
        decision = RightsPolicyService(self.db).evaluate(
            asset_id=asset_id,
            grant_id=grant_id,
            platform="tiktok",
            action="publish",
            use_context="AGENCY_CHANNEL",
        )
        self.assertEqual(decision["result"], "DENIED")
        self.assertEqual(decision["reason_code"], "GRANT_INACTIVE")

    def test_expired_grant_is_denied(self):
        _, _, asset_id, grant_id = self.create_active_grant()
        with api.db() as conn:
            conn.execute(
                "UPDATE rights_grants SET validity_end=? WHERE id=?",
                ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), grant_id),
            )
        decision = RightsPolicyService(self.db).evaluate(
            asset_id=asset_id,
            grant_id=grant_id,
            platform="tiktok",
            action="publish",
            use_context="AGENCY_CHANNEL",
        )
        self.assertEqual(decision["result"], "DENIED")
        self.assertEqual(decision["reason_code"], "GRANT_EXPIRED")

    def test_unlinked_asset_cannot_be_evaluated_commercially(self):
        creator_id, holder_id, asset_id = self.add_creator_holder_asset()
        decision = RightsPolicyService(self.db).evaluate(
            asset_id=asset_id,
            grant_id=None,
            platform="tiktok",
            action="publish",
            use_context="AGENCY_CHANNEL",
        )
        self.assertEqual(decision["result"], "DENIED")
        self.assertEqual(decision["reason_code"], "GRANT_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
