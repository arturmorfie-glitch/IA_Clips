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
        api.configure_rights_evidence_dir(self.root / "evidence")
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
        self.assertEqual(versions, 2)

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

    def test_evidence_upload_rejects_fake_pdf_and_accepts_real_signature(self):
        _, _, _, grant_id = self.create_active_grant()
        fake = self.client.post(
            f"/api/rights/grants/{grant_id}/evidence",
            data={"evidence_type": "Contrato firmado", "submitted_by": "Operador"},
            files={"file": ("documento.pdf", b"not-a-pdf", "application/pdf")},
        )
        self.assertEqual(fake.status_code, 400)
        valid = self.client.post(
            f"/api/rights/grants/{grant_id}/evidence",
            data={"evidence_type": "Contrato firmado", "submitted_by": "Operador"},
            files={"file": ("documento.pdf", b"%PDF-1.7\n%test", "application/pdf")},
        )
        self.assertEqual(valid.status_code, 200)
        evidence_id = valid.json()["id"]
        reviewed = self.client.post(
            f"/api/rights/evidence/{evidence_id}/review",
            json={
                "verification_status": "VERIFIED",
                "verification_notes": "Firma revisada",
                "reviewed_by": "Operador prueba",
            },
        )
        self.assertEqual(reviewed.status_code, 200)

    def test_renewal_creates_new_immutable_version(self):
        _, _, asset_id, grant_id = self.create_active_grant(platforms=["tiktok"])
        renewed = self.client.put(
            f"/api/rights/grants/{grant_id}/renew",
            json={"title": "Renovación TikTok", "validity_end": None},
        )
        self.assertEqual(renewed.status_code, 200)
        old_detail = self.client.get(f"/api/rights/grants/{grant_id}")
        new_detail = self.client.get(f"/api/rights/grants/{renewed.json()['id']}")
        self.assertEqual(old_detail.json()["grant"]["title"], "Licencia prueba")
        self.assertEqual(new_detail.json()["grant"]["title"], "Renovación TikTok")
        self.assertEqual(new_detail.json()["grant"]["parent_grant_id"], grant_id)
        self.assertEqual(new_detail.json()["grant"]["version"], 2)
        self.assertEqual(new_detail.json()["grant"]["approval_status"], "DRAFT")

    def test_representative_requires_identity_and_verified_evidence(self):
        creator_id, _, _ = self.add_creator_holder_asset()
        rejected = self.client.post("/api/rights/representatives", json={
            "creator_id": creator_id,
            "name": "Manager sin facultades",
            "authority_status": "VERIFIED",
            "identity_status": "UNVERIFIED",
            "authority_scope": "Todas las plataformas",
        })
        self.assertEqual(rejected.status_code, 409)

    def test_reviewed_evidence_cannot_be_silently_rejected(self):
        _, _, _, grant_id = self.create_active_grant()
        upload = self.client.post(
            f"/api/rights/grants/{grant_id}/evidence",
            data={"evidence_type": "Licencia firmada", "submitted_by": "Operador"},
            files={"file": ("licencia.pdf", b"%PDF-1.7\n", "application/pdf")},
        )
        evidence_id = upload.json()["id"]
        accepted = self.client.post(
            f"/api/rights/evidence/{evidence_id}/review",
            json={"verification_status": "VERIFIED", "reviewed_by": "Operador"},
        )
        self.assertEqual(accepted.status_code, 200)
        rejected = self.client.post(
            f"/api/rights/evidence/{evidence_id}/review",
            json={"verification_status": "REJECTED", "reviewed_by": "Operador"},
        )
        self.assertEqual(rejected.status_code, 409)

    def test_grant_draft_is_saved_and_restored(self):
        saved = self.client.put(
            "/api/rights/drafts/draft-test",
            json={"payload": {"title": "Borrador recuperable", "platforms": ["tiktok"]}},
        )
        self.assertEqual(saved.status_code, 200)
        restored = self.client.get("/api/rights/drafts/draft-test")
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["payload"]["title"], "Borrador recuperable")


if __name__ == "__main__":
    unittest.main()
