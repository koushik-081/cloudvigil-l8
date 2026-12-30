from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared SQLAlchemy base for CloudVigil."""


class Tenant(Base):
    __tablename__ = "tenants"

    tenant_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    max_vcpu: Mapped[int] = mapped_column(Integer, nullable=False)
    used_vcpu: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    monthly_budget_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    spent_inr: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allowed_regions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    require_iso_for_prod: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("tenants.tenant_id"), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, index=True
    )
    raw_request: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_categories: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    current_step: Mapped[str] = mapped_column(String(50), nullable=False)
    approval_reviewer: Mapped[str | None] = mapped_column(String(80), nullable=True)
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    steps: Mapped[list["WorkflowStep"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="WorkflowStep.step_order",
    )


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    __table_args__ = (UniqueConstraint("run_id", "step_name", name="uq_cv_run_step"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workflow_runs.run_id", ondelete="CASCADE"), index=True
    )
    step_name: Mapped[str] = mapped_column(String(50), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    output_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    run: Mapped["WorkflowRun"] = relationship(back_populates="steps")


class ProvisionedResource(Base):
    __tablename__ = "provisioned_resources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workflow_runs.run_id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[str] = mapped_column(String(50), nullable=False)
    workload_name: Mapped[str] = mapped_column(String(100), nullable=False)
    region: Mapped[str] = mapped_column(String(50), nullable=False)
    vcpu: Mapped[int] = mapped_column(Integer, nullable=False)
    monthly_cost_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    ticket_ref: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )