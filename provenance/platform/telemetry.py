"""Observability: OpenTelemetry traces and Prometheus metrics.

Every pipeline stage, judge call and agent node opens a span, so each judge
label is traceable to its inputs and version. Spans go to an OTLP endpoint
when OTEL_EXPORTER_OTLP_ENDPOINT is set (Jaeger, Tempo, Arize Phoenix and
Langfuse all accept OTLP), and to an in-memory exporter in tests.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

_PROVIDER: TracerProvider | None = None
MEMORY = InMemorySpanExporter()

REGISTRY = CollectorRegistry()
DOCS = Counter("provenance_documents_ingested_total", "Document versions ingested", registry=REGISTRY)
CLAIMS = Counter("provenance_claims_extracted_total", "Claims extracted", registry=REGISTRY)
REJECTED = Counter("provenance_claims_rejected_total", "Claims rejected (no verifiable span)", registry=REGISTRY)
CONFLICTS = Counter("provenance_conflicts_total", "Conflicts created", ["type"], registry=REGISTRY)
DECISIONS = Counter("provenance_decisions_total", "Owner decisions", ["action"], registry=REGISTRY)
JUDGE = Counter("provenance_judge_calls_total", "Judge calls", ["judge"], registry=REGISTRY)
LLM_TOKENS = Counter("provenance_llm_tokens_total", "LLM tokens", ["route", "direction"], registry=REGISTRY)
ROUTE = Counter("provenance_agent_routes_total", "Agent routes taken", ["route"], registry=REGISTRY)
DEGRADED = Counter("provenance_degraded_answers_total", "Answers served degraded", ["reason"], registry=REGISTRY)
LLM_COST = Counter("provenance_llm_cost_usd_total", "Estimated LLM spend in USD", ["route"], registry=REGISTRY)
ANSWERS = Counter("provenance_answers_total", "Answers served", ["route"], registry=REGISTRY)
FRESHNESS = Histogram("provenance_ingest_freshness_seconds", "Time from document arrival to comparison against related claims",
                      registry=REGISTRY, buckets=(1, 5, 30, 60, 300, 900, 1800, 3600, 7200))
QUEUE = Gauge("provenance_ingest_queue_depth", "Documents waiting to be ingested", registry=REGISTRY)
EXTRACTION_FAILURE_RATE = Gauge("provenance_extraction_failure_rate", "Rejected claim share per source", ["source"], registry=REGISTRY)
UNROUTED = Gauge("provenance_unrouted_conflicts", "Open conflicts with no notified owner", registry=REGISTRY)
UNROUTED_AGE = Gauge("provenance_unrouted_oldest_hours", "Age of the oldest unrouted conflict", registry=REGISTRY)
MEDIAN_DECISION_HOURS = Gauge("provenance_median_hours_to_decision", "Median time from conflict to decision", registry=REGISTRY)
SUPPRESSED_SHARE = Gauge("provenance_suppressed_share", "Share of conflicts suppressed", registry=REGISTRY)
JUDGE_DISAGREEMENT = Gauge("provenance_judge_disagreement_rate", "Judge position-swap disagreement rate on the benchmark", registry=REGISTRY)
GATE_VALUE = Gauge("provenance_gate_value", "Latest benchmark gate value", ["gate"], registry=REGISTRY)
ALERTS = Gauge("provenance_alerts_firing", "Operational alerts currently firing", ["alert"], registry=REGISTRY)
LATENCY = Histogram("provenance_stage_seconds", "Stage latency", ["stage"], registry=REGISTRY,
                    buckets=(.001, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))


def setup(service: str = "provenance") -> TracerProvider:
    global _PROVIDER
    if _PROVIDER is not None:
        return _PROVIDER
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(SimpleSpanProcessor(MEMORY))
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
    trace.set_tracer_provider(provider)
    _PROVIDER = provider
    return provider


def tracer():
    setup()
    return trace.get_tracer("provenance")


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    t0 = time.perf_counter()
    with tracer().start_as_current_span(name) as s:
        for k, v in attrs.items():
            if v is not None:
                s.set_attribute(k, v if isinstance(v, (str, int, float, bool)) else str(v))
        try:
            yield s
        finally:
            LATENCY.labels(name).observe(time.perf_counter() - t0)


def metrics_text() -> bytes:
    return generate_latest(REGISTRY)
