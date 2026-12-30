import math
from collections.abc import Sequence
from pathlib import Path

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import StatusCode, Tracer

from cloudvigil.schemas import MetricsOut, SpanOut


class VigilSpanStore(SpanExporter):
    """Exports OpenTelemetry spans to memory + optional JSONL file."""

    def __init__(self, export_path: str | Path | None = None) -> None:
        self.export_path = Path(export_path) if export_path else None
        self.spans: list[SpanOut] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if self.export_path is not None:
            self.export_path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.export_path.open("a", encoding="utf-8")
        else:
            handle = None
        try:
            for span in spans:
                ctx = span.get_span_context()
                dur = round(max(0, (span.end_time or 0) - (span.start_time or 0)) / 1_000_000, 2)
                status = "ERROR" if span.status.status_code == StatusCode.ERROR else "OK"
                rec = SpanOut(
                    trace_id=f"{ctx.trace_id:032x}",
                    span_id=f"{ctx.span_id:016x}",
                    name=span.name,
                    status=status,
                    duration_ms=dur,
                    attributes=dict(span.attributes or {}),
                )
                self.spans.append(rec)
                if handle is not None:
                    handle.write(rec.model_dump_json() + "\n")
        finally:
            if handle is not None:
                handle.close()
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def create_telemetry(export_path: str | Path | None = None) -> tuple[Tracer, VigilSpanStore]:
    store = VigilSpanStore(export_path=export_path)
    provider = TracerProvider(resource=Resource.create({"service.name": "cloudvigil"}))
    provider.add_span_processor(SimpleSpanProcessor(store))
    return provider.get_tracer("cloudvigil"), store


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = max(0, min(math.ceil((pct / 100.0) * len(sorted_vals)) - 1, len(sorted_vals) - 1))
    return round(sorted_vals[idx], 2)


def compute_metrics(spans: list[SpanOut]) -> MetricsOut:
    total = len(spans)
    if total == 0:
        return MetricsOut(
            total_spans=0,
            error_rate=0.0,
            p50_latency_ms=0.0,
            p95_latency_ms=0.0,
            total_tokens=0,
            total_cost_usd=0.0,
        )
    errors = sum(1 for s in spans if s.status == "ERROR")
    durations = sorted(s.duration_ms for s in spans)
    tokens = sum(int(s.attributes.get("llm.tokens", 0) or 0) for s in spans)
    cost = sum(float(s.attributes.get("llm.cost_usd", 0.0) or 0.0) for s in spans)
    return MetricsOut(
        total_spans=total,
        error_rate=round(errors / total, 4),
        p50_latency_ms=_percentile(durations, 50),
        p95_latency_ms=_percentile(durations, 95),
        total_tokens=tokens,
        total_cost_usd=round(cost, 6),
    )