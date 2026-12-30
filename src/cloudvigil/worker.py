import signal
import sys

from opentelemetry.trace import Tracer
from sqlalchemy.orm import Session, sessionmaker

from cloudvigil.config import get_settings
from cloudvigil.db import build_engine, build_session_factory, ensure_schema_and_seed
from cloudvigil.engine import ProposalPlanner, execute_run
from cloudvigil.queue import JobBroker, RedisJobBroker
from cloudvigil.research import EvidenceProvider
from cloudvigil.telemetry import create_telemetry

_RUNNING = True


def _stop(signum: int, frame: object) -> None:
    global _RUNNING
    print(f"\n[cloudvigil-worker] Signal {signum} received; draining cleanly...")
    _RUNNING = False


def process_next(
    factory: sessionmaker[Session],
    broker: JobBroker,
    *,
    tracer: Tracer,
    timeout_seconds: int = 2,
    planner: ProposalPlanner | None = None,
    evidence_provider: EvidenceProvider | None = None,
) -> str | None:
    run_id = broker.dequeue(timeout_seconds=timeout_seconds)
    if run_id is None:
        return None
    with factory() as db:
        try:
            run = execute_run(
                db,
                run_id,
                tracer=tracer,
                planner=planner,
                evidence_provider=evidence_provider,
            )
            print(f"[cloudvigil-worker] {run_id} -> status={run.status} step={run.current_step}")
        except Exception as exc:  # noqa: BLE001
            print(f"[cloudvigil-worker] {run_id} FAILED: {exc}", file=sys.stderr)
    return run_id


def main() -> None:
    settings = get_settings()
    engine = build_engine(settings.database_url)
    ensure_schema_and_seed(engine)
    factory = build_session_factory(engine)
    broker = RedisJobBroker(settings.redis_url)
    tracer, _ = create_telemetry(settings.trace_export_path)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    print(f"[cloudvigil-worker] Listening on {settings.redis_url}...")
    while _RUNNING:
        process_next(factory, broker, tracer=tracer)
    print("[cloudvigil-worker] Stopped cleanly.")


if __name__ == "__main__":
    main()