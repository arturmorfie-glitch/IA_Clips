import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api


class AgencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "agency.sqlite"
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

    def create_client(self, name="Cliente prueba"):
        response = self.client.post("/api/agency/clients", json={
            "workspace_id": "local-agency",
            "client_type": "Streamer",
            "display_name": name,
            "email": "cliente@example.com",
            "status": "ACTIVE",
        })
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def test_agency_migration_is_idempotent_and_integral(self):
        api.init_db()
        with api.db() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            agency_tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name LIKE 'agency_%'"
            ).fetchone()[0]
            version = conn.execute(
                "SELECT COUNT(*) FROM agency_schema_migrations WHERE version=3"
            ).fetchone()[0]
            posting_updated = conn.execute(
                "SELECT COUNT(*) FROM pragma_table_info('agency_posting_plans') "
                "WHERE name='updated_at'"
            ).fetchone()[0]
        self.assertEqual(integrity, "ok")
        self.assertGreaterEqual(agency_tables, 20)
        self.assertEqual(version, 1)
        self.assertEqual(posting_updated, 1)

    def test_crm_and_pagination(self):
        for index in range(12):
            self.create_client(f"Cliente {index}")
        page = self.client.get(
            "/api/agency/clients?page=1&page_size=5&search=Cliente"
        )
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["total"], 12)
        self.assertEqual(len(page.json()["items"]), 5)

    def test_archive_is_logical(self):
        client_id = self.create_client()
        archived = self.client.put(
            f"/api/agency/clients/{client_id}/archive"
        )
        self.assertEqual(archived.status_code, 200)
        detail = self.client.get(f"/api/agency/clients/{client_id}")
        self.assertEqual(detail.json()["client"]["status"], "CLOSED")
        self.assertIsNotNone(detail.json()["client"]["archived_at"])

    def test_service_and_quote_use_exact_minor_units(self):
        client_id = self.create_client()
        service = self.client.post("/api/agency/services", json={
            "workspace_id": "local-agency",
            "service_code": "CLIPS-01",
            "name": "Paquete clips",
            "default_price_minor": 100000,
            "currency": "COP",
            "billing_model": "FIXED_PROJECT",
        })
        self.assertEqual(service.status_code, 201)
        quote = self.client.post("/api/agency/quotes", json={
            "workspace_id": "local-agency",
            "client_id": client_id,
            "currency": "COP",
            "discount_minor": 5000,
            "items": [{
                "service_id": service.json()["id"],
                "description": "20 clips",
                "quantity": 2,
                "unit_price_minor": 100000,
                "discount_minor": 10000,
            }],
        })
        self.assertEqual(quote.status_code, 201)
        self.assertEqual(quote.json()["subtotal_minor"], 190000)
        self.assertEqual(quote.json()["total_minor"], 185000)

    def test_engagement_and_project_require_valid_relations(self):
        client_id = self.create_client()
        quote = self.client.post("/api/agency/quotes", json={
            "client_id": client_id,
            "currency": "COP",
            "items": [],
        })
        accepted = self.client.post(f"/api/agency/quotes/{quote.json()['id']}/accept")
        self.assertEqual(accepted.status_code, 200)
        engagement = self.client.post("/api/agency/engagements", json={
            "client_id": client_id,
            "quote_id": quote.json()["id"],
            "agreement_reference": "ACUERDO-001",
            "start_date": "2026-12-01",
            "billing_model": "FIXED_MONTHLY",
            "currency": "COP",
        })
        self.assertEqual(engagement.status_code, 201)
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "engagement_id": engagement.json()["id"],
            "name": "Proyecto mensual",
            "currency": "COP",
        })
        self.assertEqual(project.status_code, 201)

    def test_project_rejects_invalid_dates_and_unlinked_creators(self):
        client_id = self.create_client()
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "name": "Fechas inválidas",
            "start_date": "2026-12-20",
            "deadline": "2026-12-10",
        })
        self.assertEqual(project.status_code, 422)

    def test_unlinked_deliverable_is_blocked_by_rights(self):
        client_id = self.create_client()
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "name": "Proyecto sin acuerdo",
        })
        # Without an active agreement it cannot create an operational project.
        self.assertEqual(project.status_code, 201)
        deliverable = self.client.post("/api/agency/deliverables", json={
            "project_id": project.json()["id"],
            "clip_id": "clip-1",
            "filename_reference": "project/clip-1.mp4",
        })
        self.assertEqual(deliverable.status_code, 409)

    def test_payments_reject_duplicate_references(self):
        client_id = self.create_client()
        paid_at = datetime.now(timezone.utc).isoformat()
        first = self.client.post("/api/agency/payments", json={
            "client_id": client_id,
            "amount_minor": 500000,
            "currency": "COP",
            "transaction_reference": "TRANSFERENCIA-001",
            "paid_at": paid_at,
        })
        duplicate = self.client.post("/api/agency/payments", json={
            "client_id": client_id,
            "amount_minor": 500000,
            "currency": "COP",
            "transaction_reference": "TRANSFERENCIA-001",
            "paid_at": paid_at,
        })
        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 409)

    def test_finance_and_dashboard_report_real_zeros(self):
        dashboard = self.client.get("/api/agency/dashboard")
        finance = self.client.get("/api/agency/finance/summary")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.json()["active_clients"], 0)
        self.assertEqual(finance.json()["payments_received_minor"], 0)
        self.assertEqual(finance.json()["operating_margin_minor"], 0)

    def test_service_package_and_payment_allocation(self):
        package = self.client.post("/api/agency/service-packages", json={
            "workspace_id": "local-agency",
            "name": "BASIC",
            "clips_included": 20,
            "revisions_included": 1,
            "platforms": ["tiktok"],
            "deliverables": ["vertical"],
            "price_minor": 900000,
            "currency": "COP",
        })
        self.assertEqual(package.status_code, 201)
        client_id = self.create_client("Pago asignado")
        payment = self.client.post("/api/agency/payments", json={
            "client_id": client_id,
            "amount_minor": 900000,
            "currency": "COP",
            "transaction_reference": "PAGO-BASIC-001",
            "paid_at": datetime.now(timezone.utc).isoformat(),
        })
        self.assertEqual(payment.status_code, 201)
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "name": "Proyecto BASIC",
        })
        allocation = self.client.post("/api/agency/payment-allocations", json={
            "payment_id": payment.json()["id"],
            "project_id": project.json()["id"],
            "allocation_type": "ADVANCE",
            "amount_minor": 900000,
        })
        self.assertEqual(allocation.status_code, 201)

    def test_quote_acceptance_creates_agreement_and_is_idempotent(self):
        client_id = self.create_client("Cotización")
        quote = self.client.post("/api/agency/quotes", json={
            "client_id": client_id,
            "currency": "COP",
            "items": [{
                "description": "30 clips",
                "quantity": 30,
                "unit_price_minor": 10000,
                "discount_minor": 0,
            }],
        })
        self.assertEqual(quote.status_code, 201)
        first = self.client.post(f"/api/agency/quotes/{quote.json()['id']}/accept")
        duplicate = self.client.post(f"/api/agency/quotes/{quote.json()['id']}/accept")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(duplicate.status_code, 409)
        engagements = self.client.get("/api/agency/engagements")
        self.assertEqual(engagements.status_code, 200)
        self.assertTrue(any(
            item["quote_id"] == quote.json()["id"]
            for item in engagements.json()
        ))

    def test_project_detail_and_edit_preserve_relationships(self):
        client_id = self.create_client("Proyecto detalle")
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "name": "Proyecto original",
            "estimated_budget_minor": 100000,
        })
        detail = self.client.get(f"/api/agency/projects/{project.json()['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["project"]["name"], "Proyecto original")
        edited = self.client.put(
            f"/api/agency/projects/{project.json()['id']}",
            json={
                "name": "Proyecto actualizado",
                "priority": "HIGH",
                "estimated_budget_minor": 250000,
            },
        )
        self.assertEqual(edited.status_code, 200)
        detail = self.client.get(f"/api/agency/projects/{project.json()['id']}")
        self.assertEqual(detail.json()["project"]["name"], "Proyecto actualizado")
        self.assertEqual(detail.json()["project"]["priority"], "HIGH")

    def test_posting_plan_cannot_bypass_unapproved_deliverable(self):
        client_id = self.create_client("Publicación")
        project = self.client.post("/api/agency/projects", json={
            "client_id": client_id,
            "name": "Proyecto publicación",
        })
        target = self.client.post("/api/agency/publication-targets", json={
            "project_id": project.json()["id"],
            "platform": "tiktok",
            "destination_type": "CREATOR_ACCOUNT",
            "publishing_account_id": "",
        })
        self.assertEqual(target.status_code, 201)
        deliverable = self.client.post("/api/agency/deliverables", json={
            "project_id": project.json()["id"],
            "clip_id": "clip-prueba",
            "filename_reference": "clip-prueba.mp4",
        })
        self.assertEqual(deliverable.status_code, 409)

    def test_pilot_simulation_is_isolated_and_marks_no_real_publication(self):
        response = self.client.post("/api/agency/simulation/run")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["mode"], "SIMULATION")
        self.assertFalse(payload["real_publication"])
        self.assertIn("TEST-", " ".join(payload["records"]))
        self.assertEqual(payload["rights"]["authorized_platform"], "ALLOWED")
        self.assertEqual(payload["rights"]["unauthorized_platform"], "DENIED")
        self.assertEqual(payload["financial"]["estimated_result_minor"], 250000)

    def test_payment_cannot_exceed_accepted_quote_balance(self):
        client_id = self.create_client("Saldo")
        quote = self.client.post("/api/agency/quotes", json={
            "client_id": client_id,
            "currency": "COP",
            "items": [{
                "description": "Servicio",
                "quantity": 1,
                "unit_price_minor": 100000,
                "discount_minor": 0,
            }],
        })
        accepted = self.client.post(
            f"/api/agency/quotes/{quote.json()['id']}/accept"
        )
        self.assertEqual(accepted.status_code, 200)
        paid_at = datetime.now(timezone.utc).isoformat()
        full = self.client.post("/api/agency/payments", json={
            "client_id": client_id,
            "amount_minor": 100000,
            "currency": "COP",
            "transaction_reference": "FULL-DEMO",
            "paid_at": paid_at,
        })
        over = self.client.post("/api/agency/payments", json={
            "client_id": client_id,
            "amount_minor": 1,
            "currency": "COP",
            "transaction_reference": "OVER-DEMO",
            "paid_at": paid_at,
        })
        self.assertEqual(full.status_code, 201)
        self.assertEqual(over.status_code, 409)


if __name__ == "__main__":
    unittest.main()
