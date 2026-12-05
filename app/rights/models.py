from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


GrantStatus = Literal["DRAFT", "PENDING_REVIEW", "ACTIVE", "REJECTED", "SUSPENDED", "EXPIRED", "REVOKED", "DISPUTED"]


class CreatorCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    creator_type: str = Field(default="Otro", max_length=50)
    description: str = Field(default="", max_length=2000)
    country: str = Field(default="", max_length=100)
    preferred_language: str = Field(default="es", max_length=20)
    primary_contact: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=254)
    phone: str | None = Field(default=None, max_length=50)
    notes: str = Field(default="", max_length=4000)


class RepresentativeCreate(BaseModel):
    creator_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    organization: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=50)
    authority_status: Literal["UNVERIFIED", "VERIFIED", "REJECTED"] = "UNVERIFIED"
    identity_status: Literal["UNVERIFIED", "IDENTITY_CHECKED", "REJECTED"] = "UNVERIFIED"
    authority_scope: str = Field(default="", max_length=2000)
    authority_start: datetime | None = None
    authority_end: datetime | None = None
    verification_notes: str = Field(default="", max_length=4000)
    authority_evidence_id: str | None = Field(default=None, max_length=64)


class RepresentativeVerification(BaseModel):
    identity_status: Literal["UNVERIFIED", "IDENTITY_CHECKED", "REJECTED"]
    authority_status: Literal["UNVERIFIED", "VERIFIED", "REJECTED"]
    authority_scope: str = Field(min_length=1, max_length=2000)
    verification_notes: str = Field(default="", max_length=4000)
    evidence_id: str = Field(min_length=1, max_length=64)
    reviewed_by: str = Field(default="Operador local", max_length=200)


class EvidenceReview(BaseModel):
    verification_status: Literal["PENDING", "VERIFIED", "REJECTED"]
    verification_notes: str = Field(default="", max_length=4000)
    reviewed_by: str = Field(default="Operador local", max_length=200)


class GrantDraft(BaseModel):
    payload: dict = Field(default_factory=dict)


class GrantRenew(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    validity_start: datetime | None = None
    validity_end: datetime | None = None
    territory_scope: list[str] | None = None
    language_scope: list[str] | None = None
    commercial_use_allowed: bool | None = None
    monetization_allowed: bool | None = None
    attribution_required: bool | None = None
    sublicensing_allowed: bool | None = None
    agency_service_allowed: bool | None = None
    client_delivery_allowed: bool | None = None
    publication_on_creator_accounts_allowed: bool | None = None
    publication_on_agency_accounts_allowed: bool | None = None
    paid_promotion_allowed: bool | None = None
    revenue_terms: str | None = Field(default=None, max_length=4000)
    limitations: str | None = Field(default=None, max_length=4000)
    platforms: list[str] | None = None
    actions: list[str] | None = None
    asset_ids: list[str] | None = None


class HolderCreate(BaseModel):
    holder_type: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    legal_name: str = Field(default="", max_length=200)
    country: str = Field(default="", max_length=100)
    contact: str = Field(default="", max_length=254)
    identification_reference: str | None = Field(default=None, max_length=500)
    notes: str = Field(default="", max_length=4000)


class AssetCreate(BaseModel):
    creator_id: str | None = Field(default=None, max_length=64)
    source_job_id: str | None = Field(default=None, max_length=64)
    source_type: str = Field(default="local_file", max_length=100)
    source_url: str = Field(default="", max_length=2000)
    source_title: str = Field(default="", max_length=500)
    source_description: str = Field(default="", max_length=4000)
    original_filename: str = Field(default="", max_length=500)
    original_sha256: str | None = Field(default=None, max_length=64)


class GrantCreate(BaseModel):
    creator_id: str = Field(min_length=1, max_length=64)
    rights_holder_id: str = Field(min_length=1, max_length=64)
    representative_id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=300)
    authorization_type: str = Field(default="License", max_length=100)
    grantor_identity: str = Field(default="", max_length=500)
    validity_start: datetime
    validity_end: datetime | None = None
    territory_scope: list[str] = Field(default_factory=lambda: ["CO"])
    language_scope: list[str] = Field(default_factory=lambda: ["es"])
    commercial_use_allowed: bool = False
    monetization_allowed: bool = False
    attribution_required: bool = False
    sublicensing_allowed: bool = False
    agency_service_allowed: bool = False
    client_delivery_allowed: bool = False
    publication_on_creator_accounts_allowed: bool = False
    publication_on_agency_accounts_allowed: bool = False
    paid_promotion_allowed: bool = False
    revenue_terms: str = Field(default="", max_length=4000)
    limitations: str = Field(default="", max_length=4000)
    platforms: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    asset_ids: list[str] = Field(default_factory=list)


class GrantTransition(BaseModel):
    approved_by: str = Field(default="Operador local", max_length=200)
    notes: str = Field(default="", max_length=4000)


class EvaluateRequest(BaseModel):
    asset_id: str | None = Field(default=None, max_length=64)
    grant_id: str | None = Field(default=None, max_length=64)
    platform: str = Field(default="other", max_length=100)
    action: str = Field(default="publish", max_length=100)
    use_context: str = Field(default="PRIVATE_REVIEW", max_length=100)
    destination_account: str = Field(default="", max_length=200)
    territory: str = Field(default="CO", max_length=100)

