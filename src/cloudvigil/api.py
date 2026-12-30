import hmac
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from cloudvigil.config import get_settings
from cloudvigil.db import build_engine, build_session_factory, ensure_schema_and_seed
from cloudvigil.engine import (
    InvalidTransitionError,
    RunNotFoundError,
    create_or_get_run,
    record_decision,
    to_run_out,
)
from cloudvigil.guardrails import sanitize_request
from cloudvigil.models import Tenant, WorkflowRun
from cloudvigil.queue import JobBroker, RedisJobBroker
from cloudvigil.schemas import (
    ApprovalRequest,
    CreateProposalRequest,
    MetricsOut,
    RunOut,
    SpanOut,
    TenantOut,
)
from cloudvigil.telemetry import VigilSpanStore, compute_metrics, create_telemetry

_SETTINGS = get_settings()
_ENGINE = build_engine(_SETTINGS.database_url)
_SESSION_FACTORY = build_session_factory(_ENGINE)
_TRACER, _SPAN_STORE = create_telemetry(_SETTINGS.trace_export_path)
_STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    ensure_schema_and_seed(_ENGINE)
    yield


app = FastAPI(
    title="CloudVigil War-Room API",
    version="1.0.0",
    description="Layer 8 Capstone: Unifies Layers 1-7 into one Cloud Governance platform.",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    req_id = request.headers.get("X-Request-ID") or f"req-{uuid.uuid4().hex[:10]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


def get_db() -> Iterator[Session]:
    with _SESSION_FACTORY() as session:
        yield session


def get_broker() -> JobBroker:
    return RedisJobBroker(_SETTINGS.redis_url)


def get_span_store() -> VigilSpanStore:
    return _SPAN_STORE


def get_tenant_id(x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None) -> str:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header.")
    for expected, tenant_id in _SETTINGS.parsed_api_keys().items():
        if hmac.compare_digest(x_api_key, expected):
            return tenant_id
    raise HTTPException(status_code=401, detail="Invalid X-API-Key header.")


@app.get("/", response_class=HTMLResponse)
def war_room_ui() -> HTMLResponse:
    """Serve the zero-build CloudVigil War-Room Web UI."""
    if not _STATIC_INDEX.exists():
        return HTMLResponse("<h1>CloudVigil UI missing</h1>", status_code=404)
    return HTMLResponse(_STATIC_INDEX.read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "alive", "service": "cloudvigil"}


@app.get("/readyz")
def readyz(
    response: Response, broker: Annotated[JobBroker, Depends(get_broker)]
) -> dict[str, str]:
    if not broker.ping():
        response.status_code = 503
        return {"status": "not_ready", "redis": "unreachable"}
    return {"status": "ready", "redis": "ok"}


@app.get("/api/v1/tenant", response_model=TenantOut)
def get_my_tenant(
    tenant_id: Annotated[str, Depends(get_tenant_id)],
    db: Annotated[Session, Depends(get_db)],
) -> TenantOut:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return TenantOut(
        tenant_id=tenant.tenant_id,
        name=tenant.name,
        max_vcpu=tenant.max_vcpu,
        used_vcpu=tenant.used_vcpu,
        monthly_budget_inr=tenant.monthly_budget_inr,
        spent_inr=tenant.spent_inr,
        allowed_regions=list(tenant.allowed_regions),
        require_iso_for_prod=tenant.require_iso_for_prod,
    )


@app.get("/api/v1/runs", response_model=list[RunOut])
def list_runs(
    tenant_id: Annotated[str, Depends(get_tenant_id)],
    db: Annotated[Session, Depends(get_db)],
) -> list[RunOut]:
    rows = db.scalars(
        select(WorkflowRun)
        .where(WorkflowRun.tenant_id == tenant_id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(20)
    ).all()
    return [to_run_out(db, r) for r in rows]


@app.get("/api/v1/runs/{run_id}", response_model=RunOut)
def get_run(
    run_id: str,
    tenant_id: Annotated[str, Depends(get_tenant_id)],
    db: Annotated[Session, Depends(get_db)],
) -> RunOut:
    run = db.get(WorkflowRun, run_id)
    if run is None or run.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Run not found.")
    return to_run_out(db, run)


@app.post("/api/v1/runs", response_model=RunOut, status_code=202)
def create_run(
    payload: CreateProposalRequest,
    response: Response,
    tenant_id: Annotated[str, Depends(get_tenant_id)],
    db: Annotated[Session, Depends(get_db)],
    broker: Annotated[JobBroker, Depends(get_broker)],
) -> RunOut:
    if not broker.check_rate_limit(tenant_id, _SETTINGS.rate_limit_per_minute):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded.",
            headers={"Retry-After": "60"},
        )

    clean_req, _, guard = sanitize_request(payload.raw_request, payload.external_doc_text)
    if guard.blocked:
        raise HTTPException(
            status_code=400,
            detail={"reason": guard.reason, "injection_matches": guard.injection_matches},
        )

    run, created = create_or_get_run(
        db,
        broker,
        tenant_id=tenant_id,
        raw_request=clean_req,
        idempotency_key=payload.idempotency_key,
        redacted_categories=guard.redacted_categories,
    )
    if not created:
        response.status_code = 200
    return to_run_out(db, run)


@app.post("/api/v1/runs/{run_id}/decision", response_model=RunOut)
def decide_run(
    run_id: str,
    payload: ApprovalRequest,
    tenant_id: Annotated[str, Depends(get_tenant_id)],
    db: Annotated[Session, Depends(get_db)],
    broker: Annotated[JobBroker, Depends(get_broker)],
) -> RunOut:
    try:
        run = record_decision(
            db,
            broker,
            run_id=run_id,
            tenant_id=tenant_id,
            approved=payload.approved,
            reviewer=payload.reviewer,
            comment=payload.comment,
        )
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return to_run_out(db, run)


@app.get("/api/v1/traces", response_model=list[SpanOut])
def traces(
    store: Annotated[VigilSpanStore, Depends(get_span_store)],
) -> list[SpanOut]:
    return store.spans[-50:]


@app.get("/api/v1/metrics", response_model=MetricsOut)
def metrics(
    store: Annotated[VigilSpanStore, Depends(get_span_store)],
) -> MetricsOut:
    return compute_metrics(store.spans)