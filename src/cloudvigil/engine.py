import hashlib
import uuid
from typing import Any, Protocol

from google import genai
from google.genai import types
from opentelemetry.trace import StatusCode, Tracer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cloudvigil.config import Settings, get_settings
from cloudvigil.models import ProvisionedResource, Tenant, WorkflowRun, WorkflowStep
from cloudvigil.queue import JobBroker
from cloudvigil.research import DuckDuckGoEvidenceProvider, EvidenceProvider
from cloudvigil.schemas import ExtractedProposal, RunOut, RunStatus, StepOut

_COST_PER_TOKEN_USD = 0.00000035


class MissingAPIKeyError(RuntimeError):
    """Raised when GEMINI_API_KEY is not configured."""


class RunNotFoundError(LookupError):
    """Raised when run_id is not found."""


class InvalidTransitionError(RuntimeError):
    """Raised when an HITL decision or resume action is invalid."""


class ProposalPlanner(Protocol):
    def extract(self, raw_request: str) -> tuple[ExtractedProposal, int]: ...


class GeminiProposalPlanner:
    """Layer 1 native google-genai structured extraction."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.gemini_api_key.strip():
            raise MissingAPIKeyError("GEMINI_API_KEY is missing. Add it to .env.")
        self._client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options=types.HttpOptions(
                timeout=self.settings.request_timeout_seconds * 1000
            ),
        )

    def extract(self, raw_request: str) -> tuple[ExtractedProposal, int]:
        resp = self._client.models.generate_content(
            model=self.settings.gemini_model,
            contents=f"Extract cloud deployment proposal:\n\n{raw_request}",
            config=types.GenerateContentConfig(
                system_instruction=(
                    "Extract workload_name (kebab-case), env (dev/staging/prod), region, "
                    "vcpu, ram_gb, monthly_cost_inr, stack_component (e.g. redis/postgres), "
                    "and compliance_tags (e.g. ISO-27001). Never invent unrealistic values."
                ),
                temperature=0.0,
                response_mime_type="application/json",
                response_schema=ExtractedProposal,
            ),
        )
        if not resp.text:
            raise RuntimeError("Gemini returned empty response.")
        meta = resp.usage_metadata
        tokens = (getattr(meta, "total_token_count", 0) or 0) if meta else 0
        return ExtractedProposal.model_validate_json(resp.text), tokens


def _ticket_ref(idempotency_key: str) -> str:
    return f"CV-{hashlib.sha256(idempotency_key.encode()).hexdigest()[:8].upper()}"


def _save_step(
    db: Session, run_id: str, step_name: str, order: int, data: dict[str, Any]
) -> None:
    existing = db.scalars(
        select(WorkflowStep).where(
            WorkflowStep.run_id == run_id, WorkflowStep.step_name == step_name
        )
    ).first()
    if existing is None:
        db.add(
            WorkflowStep(
                run_id=run_id,
                step_name=step_name,
                step_order=order,
                status="completed",
                output_data=data,
            )
        )
        db.commit()


def _load_steps(db: Session, run_id: str) -> dict[str, dict[str, Any]]:
    rows = db.scalars(select(WorkflowStep).where(WorkflowStep.run_id == run_id)).all()
    return {r.step_name: dict(r.output_data) for r in rows}


def to_run_out(db: Session, run: WorkflowRun) -> RunOut:
    db.refresh(run)
    return RunOut(
        run_id=run.run_id,
        tenant_id=run.tenant_id,
        idempotency_key=run.idempotency_key,
        status=RunStatus(run.status),
        current_step=run.current_step,
        raw_request=run.raw_request,
        redacted_categories=list(run.redacted_categories or []),
        approval_reviewer=run.approval_reviewer,
        approval_comment=run.approval_comment,
        error_message=run.error_message,
        steps=[
            StepOut(
                step_name=s.step_name,
                step_order=s.step_order,
                status=s.status,
                output_data=dict(s.output_data),
                completed_at=s.completed_at,
            )
            for s in run.steps
        ],
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def create_or_get_run(
    db: Session,
    broker: JobBroker,
    *,
    tenant_id: str,
    raw_request: str,
    idempotency_key: str,
    redacted_categories: list[str],
) -> tuple[WorkflowRun, bool]:
    existing = db.scalars(
        select(WorkflowRun).where(WorkflowRun.idempotency_key == idempotency_key)
    ).first()
    if existing is not None:
        return existing, False

    run = WorkflowRun(
        run_id=f"cv-{uuid.uuid4().hex[:10]}",
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        raw_request=raw_request,
        redacted_categories=redacted_categories,
        status=RunStatus.QUEUED.value,
        current_step="parse_spec",
    )
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raced = db.scalars(
            select(WorkflowRun).where(WorkflowRun.idempotency_key == idempotency_key)
        ).first()
        if raced is not None:
            return raced, False
        raise
    broker.enqueue(run.run_id)
    return run, True


def record_decision(
    db: Session,
    broker: JobBroker,
    *,
    run_id: str,
    tenant_id: str,
    approved: bool,
    reviewer: str,
    comment: str,
) -> WorkflowRun:
    run = db.get(WorkflowRun, run_id)
    if run is None or run.tenant_id != tenant_id:
        raise RunNotFoundError(f"Run '{run_id}' not found for tenant '{tenant_id}'.")
    if run.status != RunStatus.WAITING_APPROVAL.value:
        raise InvalidTransitionError(
            f"Run '{run_id}' is '{run.status}', expected 'waiting_approval'."
        )

    run.approval_reviewer = reviewer
    run.approval_comment = comment
    _save_step(
        db,
        run_id,
        "human_approval",
        4,
        {"approved": approved, "reviewer": reviewer, "comment": comment},
    )

    if approved:
        run.status = RunStatus.APPROVED.value
        run.current_step = "provision"
        db.commit()
        broker.enqueue(run_id)
    else:
        run.status = RunStatus.REJECTED.value
        run.current_step = "done"
        db.commit()
    return run


def execute_run(
    db: Session,
    run_id: str,
    *,
    tracer: Tracer,
    planner: ProposalPlanner | None = None,
    evidence_provider: EvidenceProvider | None = None,
) -> WorkflowRun:
    """Execute the 5-step CloudVigil pipeline with checkpoints & OTel traces."""
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise RunNotFoundError(f"Run '{run_id}' not found.")
    if run.status in {RunStatus.COMPLETED.value, RunStatus.REJECTED.value}:
        return run

    active_planner = planner or GeminiProposalPlanner()
    active_evidence = evidence_provider or DuckDuckGoEvidenceProvider()
    done = _load_steps(db, run_id)

    run.status = RunStatus.RUNNING.value
    run.error_message = None
    db.commit()

    with tracer.start_as_current_span("cloudvigil.run") as root_span:
        root_span.set_attribute("run.id", run_id)
        root_span.set_attribute("tenant.id", run.tenant_id)
        try:
            # Step 1 (L1): Structured Extraction
            if "parse_spec" not in done:
                run.current_step = "parse_spec"
                db.commit()
                with tracer.start_as_current_span("step.parse_spec") as sp:
                    spec, tokens = active_planner.extract(run.raw_request)
                    sp.set_attribute("llm.tokens", tokens)
                    sp.set_attribute("llm.cost_usd", round(tokens * _COST_PER_TOKEN_USD, 6))
                data = spec.model_dump()
                _save_step(db, run_id, "parse_spec", 1, data)
                done["parse_spec"] = data

            spec = ExtractedProposal.model_validate(done["parse_spec"])

            # Step 2 (L2): Live Web CVE & Pricing Evidence
            if "web_evidence" not in done:
                run.current_step = "web_evidence"
                db.commit()
                with tracer.start_as_current_span("step.web_evidence") as sp:
                    sources = active_evidence.search_security_and_pricing(spec.stack_component)
                    sp.set_attribute("evidence.count", len(sources))
                data = {
                    "component": spec.stack_component,
                    "status": "cited" if sources else "insufficient_evidence",
                    "sources": [s.model_dump() for s in sources],
                }
                _save_step(db, run_id, "web_evidence", 2, data)
                done["web_evidence"] = data

            # Step 3 (L3 + L4): Deterministic TCO Math & Tenant Policy Audit
            if "policy_audit" not in done:
                run.current_step = "policy_audit"
                db.commit()
                with tracer.start_as_current_span("step.policy_audit"):
                    tenant = db.get(Tenant, run.tenant_id)
                    if tenant is None:
                        raise RuntimeError(f"Tenant '{run.tenant_id}' missing.")
                    violations: list[str] = []
                    allowed = {r.lower() for r in tenant.allowed_regions}
                    if spec.region.lower() not in allowed:
                        violations.append(f"Region '{spec.region}' disallowed ({sorted(allowed)}).")
                    if tenant.used_vcpu + spec.vcpu > tenant.max_vcpu:
                        rem = tenant.max_vcpu - tenant.used_vcpu
                        violations.append(f"vCPU {spec.vcpu} exceeds remaining {rem}.")
                    if tenant.spent_inr + spec.monthly_cost_inr > tenant.monthly_budget_inr:
                        rem_b = tenant.monthly_budget_inr - tenant.spent_inr
                        violations.append(
                            f"Cost {spec.monthly_cost_inr} INR exceeds remaining {rem_b} INR."
                        )
                    tags = {t.upper() for t in spec.compliance_tags}
                    if spec.env.lower() == "prod" and tenant.require_iso_for_prod:
                        if "ISO-27001" not in tags:
                            violations.append("Prod workload missing ISO-27001 compliance tag.")
                    data = {
                        "policy_passed": len(violations) == 0,
                        "violations": violations,
                        "annual_tco_inr": spec.monthly_cost_inr * 12,
                    }
                _save_step(db, run_id, "policy_audit", 3, data)
                done["policy_audit"] = data

            # Step 4 (L5): Human-in-the-Loop Pause Gate
            if "human_approval" not in done:
                run.status = RunStatus.WAITING_APPROVAL.value
                run.current_step = "human_approval"
                db.commit()
                return run

            if not done["human_approval"].get("approved", False):
                run.status = RunStatus.REJECTED.value
                run.current_step = "done"
                db.commit()
                return run

            # Step 5 (L4 + L5): Idempotent Provisioning + Atomic Tenant Quota Deduction
            if "provision" not in done:
                run.current_step = "provision"
                db.commit()
                with tracer.start_as_current_span("step.provision"):
                    res = db.scalars(
                        select(ProvisionedResource).where(
                            ProvisionedResource.idempotency_key == run.idempotency_key
                        )
                    ).first()
                    if res is None:
                        stmt = (
                            select(Tenant)
                            .where(Tenant.tenant_id == run.tenant_id)
                            .with_for_update()
                        )
                        tenant = db.scalars(stmt).first()
                        if tenant is not None:
                            tenant.used_vcpu += spec.vcpu
                            tenant.spent_inr += spec.monthly_cost_inr
                        res = ProvisionedResource(
                            idempotency_key=run.idempotency_key,
                            run_id=run_id,
                            tenant_id=run.tenant_id,
                            workload_name=spec.workload_name,
                            region=spec.region.lower(),
                            vcpu=spec.vcpu,
                            monthly_cost_inr=spec.monthly_cost_inr,
                            ticket_ref=_ticket_ref(run.idempotency_key),
                        )
                        db.add(res)
                        db.commit()
                    data = {
                        "ticket_ref": res.ticket_ref,
                        "workload_name": res.workload_name,
                        "region": res.region,
                        "vcpu": res.vcpu,
                        "monthly_cost_inr": res.monthly_cost_inr,
                    }
                _save_step(db, run_id, "provision", 5, data)

            run.status = RunStatus.COMPLETED.value
            run.current_step = "done"
            db.commit()
            return run
        except Exception as exc:  # noqa: BLE001
            root_span.set_status(StatusCode.ERROR, str(exc))
            run.status = RunStatus.FAILED.value
            run.error_message = str(exc)
            db.commit()
            raise