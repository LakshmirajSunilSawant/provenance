# Decision record 0001: tracing and LLM observability

Status: accepted · Scope: PRD open question "which tracing tool"

## Context

The PRD asks for traces of every pipeline stage (extraction, canonicalisation,
blocking, comparison, judge, routing) and every agent step, with the LLM calls
visible: prompts, token counts, latency, cost. Candidates considered:
LangSmith, Langfuse, Arize Phoenix, and plain OpenTelemetry into an existing
backend (Jaeger, Tempo, Honeycomb).

## Decision

Instrument with **OpenTelemetry only**, export over **OTLP**, and recommend
**Arize Phoenix** as the default viewer for LLM-specific inspection.

* The code emits OTel spans (`provenance.platform.telemetry.span`) with stage
  names and attributes (model, route, attempt, counts). No vendor SDK is
  imported anywhere in the pipeline.
* `OTEL_EXPORTER_OTLP_ENDPOINT` selects the backend. Phoenix accepts OTLP
  directly, so it works without code changes; so do Jaeger, Tempo, Honeycomb,
  Langfuse (OTLP endpoint) and LangSmith (OTel ingestion).
* Metrics (tokens, cost, freshness, gate values, alerts) stay in Prometheus,
  because alerting already runs there.

## Reasons

1. **No lock-in.** Swapping viewers is a configuration change. Enterprise
   customers usually already run an OTel backend and will not add another.
2. **Self-hosting.** Phoenix and Langfuse can run inside the customer network,
   which the self-hosted model path requires (no document text leaves the
   network, including inside traces).
3. **Privacy.** Span attributes carry ids, counts and model names, not document
   text. Prompt capture, when wanted for debugging, is opt-in at the backend.
4. **Cost.** OTel and Phoenix are free to run; hosted tracing priced per trace
   gets expensive at ingestion volume (one trace per document).

## Consequences

* LangChain's own callbacks are not used for tracing; LLM calls are wrapped by
  `ResilientLLM`, which opens an `llm.call` span per attempt.
* Evaluation runs (the benchmark harness) are not traced; their results are
  versioned JSON reports, compared by `provenance compare`.
* Revisit if a customer standardises on a vendor whose OTel ingestion drops
  attributes the failure loop needs.
