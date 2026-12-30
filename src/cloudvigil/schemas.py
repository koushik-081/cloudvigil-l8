from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMPLETED = "completed"
    FAILED = "failed"


class ExtractedProposal(BaseModel):
    """Layer 1 structured extraction contract."""

    workload_name: str
    env: str
    region: str
    vcpu: int = Field(ge=1, le=256)
    ram_gb: int = Field(ge=1, le=1024)
    monthly_cost_inr: int = Field(ge=0)
    stack_component: str = Field(
        default="redis",
        description="Primary tech/service to verify online for CVEs or pricing.",
    )
    compliance_tags: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    """Layer 2 cited web evidence item."""

    title: str
    url: str
    snippet: str


class GuardrailResult(BaseModel):
    """Layer 7 input security check result."""

    blocked: bool = False
    reason: str | None = None
    injection_matches: list[str] = Field(default_factory=list)
    redacted_categories: list[str] = Field(default_factory=list)


class CreateProposalRequest(BaseModel):
    raw_request: str = Field(min_length=8, max_length=4000)
    external_doc_text: str | None = Field(default=None, max_length=6000)
    idempotency_key: str = Field(min_length=4, max_length=100)


class ApprovalRequest(BaseModel):
    approved: bool
    reviewer: str = Field(min_length=2, max_length=80)
    comment: str = Field(default="", max_length=500)


class StepOut(BaseModel):
    step_name: str
    step_order: int
    status: str
    output_data: dict[str, Any]
    completed_at: datetime


class RunOut(BaseModel):
    run_id: str
    tenant_id: str
    idempotency_key: str
    status: RunStatus
    current_step: str
    raw_request: str
    redacted_categories: list[str] = Field(default_factory=list)
    approval_reviewer: str | None = None
    approval_comment: str | None = None
    error_message: str | None = None
    steps: list[StepOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class TenantOut(BaseModel):
    tenant_id: str
    name: str
    max_vcpu: int
    used_vcpu: int
    monthly_budget_inr: int
    spent_inr: int
    allowed_regions: list[str]
    require_iso_for_prod: bool


class SpanOut(BaseModel):
    trace_id: str
    span_id: str
    name: str
    status: str
    duration_ms: float
    attributes: dict[str, Any] = Field(default_factory=dict)


class MetricsOut(BaseModel):
    total_spans: int
    error_rate: float
    p50_latency_ms: float
    p95_latency_ms: float
    total_tokens: int
    total_cost_usd: float