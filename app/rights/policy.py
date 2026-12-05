from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone


POLICY_VERSION = "rights-policy-v1"


class RightsPolicyService:
    def __init__(self, db_path):
        self.db_path = db_path

    def _conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def evaluate(self, asset_id=None, grant_id=None, platform="other", action="publish",
                 use_context="PRIVATE_REVIEW", destination_account="", territory="CO",
                 current_time=None):
        now = current_time or datetime.now(timezone.utc)
        reasons = []
        grant = None
        evidence = []
        with closing(self._conn()) as conn:
            if asset_id:
                asset = conn.execute("SELECT * FROM rights_assets WHERE id=?", (asset_id,)).fetchone()
                if not asset:
                    reasons.append(("ASSET_NOT_FOUND", "El contenido no está registrado como asset."))
                elif not asset["creator_id"]:
                    reasons.append(("CREATOR_UNKNOWN", "El creador del contenido no está identificado."))
                else:
                    creator = conn.execute("SELECT * FROM rights_creators WHERE id=?", (asset["creator_id"],)).fetchone()
                    if not creator:
                        reasons.append(("CREATOR_NOT_FOUND", "El creador registrado no existe."))
            else:
                reasons.append(("ASSET_NOT_FOUND", "No se indicó el asset que se pretende utilizar."))

            if grant_id:
                grant = conn.execute("SELECT * FROM rights_grants WHERE id=?", (grant_id,)).fetchone()
            elif asset_id:
                grant = conn.execute(
                    """SELECT g.* FROM rights_grants g
                       JOIN rights_grant_assets ga ON ga.grant_id=g.id
                       WHERE ga.asset_id=? AND g.approval_status='ACTIVE'
                       ORDER BY g.validity_end IS NULL, g.validity_end DESC LIMIT 1""",
                    (asset_id,),
                ).fetchone()
            if not grant:
                reasons.append(("GRANT_NOT_FOUND", "No existe una autorización vinculada al contenido."))

            if grant:
                evidence = conn.execute(
                    "SELECT * FROM rights_evidence WHERE grant_id=? ORDER BY created_at",
                    (grant["id"],),
                ).fetchall()
                if grant["approval_status"] != "ACTIVE":
                    reasons.append(("GRANT_INACTIVE", f"La autorización está en estado {grant['approval_status']}."))
                start = datetime.fromisoformat(grant["validity_start"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(grant["validity_end"].replace("Z", "+00:00")) if grant["validity_end"] else None
                if now < start:
                    reasons.append(("NOT_YET_VALID", "La autorización todavía no ha comenzado a ser válida."))
                if end and now > end:
                    reasons.append(("GRANT_EXPIRED", "La autorización está vencida."))
                territories = json.loads(grant["territory_scope"] or "[]")
                if territories and territory not in territories and "*" not in territories:
                    reasons.append(("TERRITORY_NOT_ALLOWED", "El territorio solicitado no está autorizado."))
                platforms = {row["platform"].lower() for row in conn.execute(
                    "SELECT platform FROM rights_grant_platforms WHERE grant_id=?", (grant["id"],)
                )}
                if platforms and platform.lower() not in platforms:
                    reasons.append(("PLATFORM_NOT_ALLOWED", "La plataforma solicitada no está autorizada."))
                actions = {row["action"].lower() for row in conn.execute(
                    "SELECT action FROM rights_grant_actions WHERE grant_id=?", (grant["id"],)
                )}
                if actions and action.lower() not in actions:
                    reasons.append(("ACTION_NOT_ALLOWED", "La acción solicitada no está autorizada."))
                if not evidence or not any(row["verification_status"] == "VERIFIED" for row in evidence):
                    reasons.append(("EVIDENCE_NOT_VERIFIED", "No existe evidencia revisada y aprobada."))
                if grant["representative_id"]:
                    representative = conn.execute(
                        "SELECT * FROM rights_representatives WHERE id=?", (grant["representative_id"],)
                    ).fetchone()
                    if not representative or representative["authority_status"] != "VERIFIED":
                        reasons.append(("REPRESENTATIVE_NOT_VERIFIED", "Las facultades del representante no están verificadas."))
                    elif representative["identity_status"] != "IDENTITY_CHECKED":
                        reasons.append(("REPRESENTATIVE_IDENTITY_UNVERIFIED", "La identidad del representante no está comprobada."))
                    else:
                        evidence_id = representative["authority_evidence_id"]
                        if not evidence_id:
                            evidence_link = conn.execute(
                                """SELECT evidence_id FROM rights_representative_evidence
                                   WHERE representative_id=? LIMIT 1""",
                                (representative["id"],),
                            ).fetchone()
                            evidence_id = evidence_link["evidence_id"] if evidence_link else None
                        evidence_ok = bool(evidence_id and conn.execute(
                            """SELECT 1 FROM rights_evidence
                               WHERE id=? AND verification_status='VERIFIED'""",
                            (evidence_id,),
                        ).fetchone())
                        if not evidence_ok:
                            reasons.append(("REPRESENTATIVE_EVIDENCE_MISSING", "No existe evidencia aceptada de las facultades del representante."))
                if use_context in {"AGENCY_SERVICE", "AGENCY_CHANNEL", "COMMERCIAL_CAMPAIGN", "PAID_ADVERTISING"}:
                    if not grant["commercial_use_allowed"]:
                        reasons.append(("COMMERCIAL_USE_DENIED", "La autorización no permite uso comercial."))
                if use_context in {"COMMERCIAL_CAMPAIGN", "PAID_ADVERTISING"}:
                    if not grant["paid_promotion_allowed"]:
                        reasons.append(("PAID_PROMOTION_DENIED", "La autorización no permite publicidad pagada."))
                    if not grant["monetization_allowed"]:
                        reasons.append(("MONETIZATION_DENIED", "La autorización no permite monetización."))
                if use_context == "AGENCY_SERVICE" and not grant["agency_service_allowed"]:
                    reasons.append(("AGENCY_SERVICE_DENIED", "La autorización no permite servicios de agencia."))
                if use_context == "CREATOR_CHANNEL" and not grant["publication_on_creator_accounts_allowed"]:
                    reasons.append(("CREATOR_ACCOUNT_DENIED", "La autorización no permite publicación en cuentas del creador."))
                if use_context == "AGENCY_CHANNEL" and not grant["publication_on_agency_accounts_allowed"]:
                    reasons.append(("AGENCY_ACCOUNT_DENIED", "La autorización no permite publicación en cuentas de agencia."))
                if action.lower() in {"monetize", "monetization"} and use_context in {"COMMERCIAL_CAMPAIGN", "PAID_ADVERTISING"}:
                    if not grant["monetization_allowed"]:
                        reasons.append(("MONETIZATION_DENIED", "La autorización no permite monetización."))

        if use_context == "PRIVATE_REVIEW":
            result = "ALLOWED"
        elif reasons:
            result = "DENIED"
        else:
            result = "ALLOWED"

        reason_code = reasons[0][0] if reasons else None
        description = reasons[0][1] if reasons else "La operación está autorizada por la política vigente."
        decision_id = uuid.uuid4().hex
        evidence_ids = [row["id"] for row in evidence]
        with closing(self._conn()) as conn:
            conn.execute(
                """INSERT INTO rights_policy_decisions
                   (id, asset_id, grant_id, action, platform, destination_account, use_context,
                    territory, result, reason_code, reason_description, evidence_snapshot,
                    policy_version, evaluated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (decision_id, asset_id, grant["id"] if grant else grant_id,
                 action, platform, destination_account, use_context, territory, result,
                 reason_code, description, json.dumps(evidence_ids), POLICY_VERSION,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            conn.commit()
        return {
            "decision_id": decision_id,
            "result": result,
            "reason_code": reason_code,
            "description": description,
            "grant_id": grant["id"] if grant else None,
            "grant_version": grant["version"] if grant else None,
            "valid_until": grant["validity_end"] if grant else None,
            "restrictions": [reason[1] for reason in reasons],
            "evidence_ids": evidence_ids,
        }
