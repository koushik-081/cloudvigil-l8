# CloudVigil — Layer 8 Capstone (`cloudvigil-l8`)

**Autonomous Cloud Governance, Provisioning & Compliance War-Room** — uniting all 7 inner engineering layers into one production-hardened platform with an interactive Web UI, live web CVE evidence, durable Redis/Postgres workflows, HITL manager approvals, OpenTelemetry tracing, and GitHub Actions CI.

## Architecture (All 8 Layers Unified)

```mermaid
flowchart LR
    UI["War-Room UI (L8)"] --> API["FastAPI + Auth + Rate Limit (L7)"]
    API --> G["Prompt-Injection & PII Guard (L7)"]
    G --> Q["Redis Queue (L5)"]
    Q --> W["Background Worker (L5)"]
    W --> S1["1. Parse Spec (L1 Native SDK)"]
    S1 --> S2["2. Web Evidence (L2 Citations)"]
    S2 --> S3["3. Policy & TCO Audit (L3+L4)"]
    S3 --> S4["4. HITL Approval Pause (L5)"]
    S4 --> S5["5. Idempotent Provision (L4+L5)"]
    W --> PG[("PostgreSQL 16 (L4+L5)")]
    W --> OTEL["OpenTelemetry Spans & Metrics (L6)"]
```

## Concentric Progression

| Layer | Capability | Where It Lives in CloudVigil |
| :--- | :--- | :--- |
| **L1** | Native `google-genai` structured output | `engine.py` (`GeminiProposalPlanner`) |
| **L2** | Live web research & cited evidence | `research.py` (`DuckDuckGoEvidenceProvider`) |
| **L3** | Deterministic policy/TCO logic | `engine.py` (`step.policy_audit`) |
| **L4** | Multi-tenant Postgres quotas & locking | `models.py`, `db.py` (`with_for_update()`) |
| **L5** | Redis queue, checkpoints, idempotency & HITL | `queue.py`, `worker.py`, `engine.py` |
| **L6** | OpenTelemetry spans + `p50`/`p95` metrics | `telemetry.py`, `/api/v1/traces`, `/api/v1/metrics` |
| **L7** | Auth, rate limit, injection guard, Docker & CI | `guardrails.py`, `api.py`, `Dockerfile`, `.github/workflows/ci.yml` |
| **L8** | War-Room Web Dashboard & Portfolio Hub | `static/index.html` served at `/` |

## Quick Start

### Run Offline Linter & End-to-End Test
```bash
uv sync
uv run ruff check .
uv run pytest -v
```

### Boot Full 4-Container Stack (Postgres + Redis + API + Worker)
```bash
cp .env.example .env
# Add your GEMINI_API_KEY to .env
docker compose up --build -d
# Open http://127.0.0.1:8080/ for the CloudVigil War-Room UI!
# Open http://127.0.0.1:8080/docs for Swagger API docs
```

### Demo Credentials
- **Tenant Alpha (`ISO-27001` Prod Required):** `vigil-alpha-key`
- **Tenant Beta (Retail):** `vigil-beta-key`