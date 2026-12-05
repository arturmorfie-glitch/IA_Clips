from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class AgencyClientCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_type: str = Field(min_length=1, max_length=100)
    legal_name: str = Field(default="", max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    commercial_name: str = Field(default="", max_length=200)
    country: str = Field(default="Colombia", max_length=100)
    city: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=50)
    website: str = Field(default="", max_length=500)
    status: Literal["LEAD", "CONTACTED", "QUALIFIED", "PROPOSAL_SENT", "NEGOTIATING", "ACTIVE", "PAUSED", "CLOSED", "LOST"] = "LEAD"
    acquisition_source: str = Field(default="", max_length=200)
    acquisition_notes: str = Field(default="", max_length=4000)
    assigned_operator: str = Field(default="Operador local", max_length=200)


class AgencyContactCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    role: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=50)
    preferred_contact_channel: str = Field(default="", max_length=100)
    is_primary: bool = False
    notes: str = Field(default="", max_length=4000)


class AgencyCreatorLink(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    creator_id: str = Field(min_length=1, max_length=64)
    relationship_type: str = Field(default="Gestión", max_length=100)
    start_date: date
    end_date: date | None = None
    status: Literal["ACTIVE", "PAUSED", "ENDED"] = "ACTIVE"
    notes: str = Field(default="", max_length=4000)


class AgencyServiceCreate(BaseModel):
    workspace_id: str = "local-agency"
    service_code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    service_category: str = Field(default="Producción", max_length=100)
    default_price_minor: int = Field(ge=0)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    billing_model: Literal["FIXED_MONTHLY", "FIXED_PROJECT", "PER_DELIVERABLE", "HYBRID", "PERFORMANCE_BONUS"] = "FIXED_PROJECT"


class AgencyQuoteCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    valid_until: date | None = None
    discount_minor: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=4000)
    terms_snapshot: str = Field(default="", max_length=8000)
    items: list[dict] = Field(default_factory=list)


class AgencyEngagementCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    quote_id: str | None = Field(default=None, max_length=64)
    agreement_reference: str = Field(min_length=1, max_length=200)
    start_date: date
    end_date: date | None = None
    billing_model: str = Field(min_length=1, max_length=100)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    commercial_terms: str = Field(default="", max_length=8000)
    acceptance_method: str = Field(default="MANUAL", max_length=100)
    acceptance_evidence_id: str | None = Field(default=None, max_length=64)


class AgencyProjectCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    engagement_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    priority: Literal["LOW", "NORMAL", "HIGH", "URGENT"] = "NORMAL"
    start_date: date | None = None
    deadline: date | None = None
    assigned_operator: str = Field(default="Operador local", max_length=200)
    estimated_budget_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    notes: str = Field(default="", max_length=4000)
    creator_ids: list[str] = Field(default_factory=list)


class AgencyTaskCreate(BaseModel):
    workspace_id: str = "local-agency"
    project_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    task_type: str = Field(default="General", max_length=100)
    status: Literal["TODO", "IN_PROGRESS", "DONE", "BLOCKED", "CANCELLED"] = "TODO"
    priority: Literal["LOW", "NORMAL", "HIGH", "URGENT"] = "NORMAL"
    assigned_operator: str = Field(default="Operador local", max_length=200)
    due_at: datetime | None = None


class AgencyBatchCreate(BaseModel):
    workspace_id: str = "local-agency"
    project_id: str = Field(min_length=1, max_length=64)
    creator_id: str | None = Field(default=None, max_length=64)
    asset_id: str | None = Field(default=None, max_length=64)
    source_job_id: str | None = Field(default=None, max_length=64)
    clips_target: int = Field(default=0, ge=0, le=1000)


class AgencyDeliverableCreate(BaseModel):
    workspace_id: str = "local-agency"
    project_id: str = Field(min_length=1, max_length=64)
    production_batch_id: str | None = Field(default=None, max_length=64)
    rights_clip_link_id: str | None = Field(default=None, max_length=64)
    clip_id: str = Field(min_length=1, max_length=128)
    asset_id: str | None = Field(default=None, max_length=64)
    grant_id: str | None = Field(default=None, max_length=64)
    grant_version: int | None = Field(default=None, ge=1)
    filename_reference: str = Field(min_length=1, max_length=512)
    platform_format: str = Field(default="vertical", max_length=50)


class AgencyPaymentCreate(BaseModel):
    workspace_id: str = "local-agency"
    client_id: str = Field(min_length=1, max_length=64)
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    payment_method: str = Field(default="Transferencia", max_length=100)
    transaction_reference: str = Field(default="", max_length=200)
    paid_at: datetime
    status: Literal["REGISTERED", "VOID", "REFUNDED"] = "REGISTERED"
    notes: str = Field(default="", max_length=4000)


class AgencyExpenseCreate(BaseModel):
    workspace_id: str = "local-agency"
    project_id: str | None = Field(default=None, max_length=64)
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=4000)
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="COP", min_length=3, max_length=3)
    occurred_at: datetime
    payment_status: Literal["PENDING", "PAID", "VOID"] = "PENDING"
