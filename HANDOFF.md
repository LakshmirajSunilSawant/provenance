# Handoff: Provenance (knowledge conflict and decay detection)

Last updated 2026-12-02. Read this first in the next session, then `README.md`.

## What this is

An implementation of the PRD "Provenance, Knowledge Conflict and Decay Detection" (kept outside the repository). Provenance finds where company documents disagree, routes each conflict to the owners of both sides, flags stale knowledge, and answers questions without ever blending conflicting values. It runs on the EKIP platform layer that the PRD specifies.

About 10,000 lines of Python in `provenance/` and `tests/`. Git: private GitHub repo `LakshmirajSunilSawant/provenance`, branch `main`. Local data (`data/`, `*.db`, `.venv`, `.env*`) is gitignored.

## Environment

- Project root: the repository root.
- Python venv: `.venv` (created with `--system-site-packages` to reuse the base conda torch 2.9.1+cpu). Always use `.venv/Scripts/python`. The package is installed editable with `[dev,llm]`.
- Models are cached in the Hugging Face cache: `BAAI/bge-small-en-v1.5` and `cross-encoder/ms-marco-MiniLM-L-6-v2`.
- Docker Desktop may not be running when a session starts. Start it (`C:\Program Files\Docker\Docker\Docker Desktop.exe`), then restart the dev containers that the integration tests use:
  - `docker start prov-pg prov-qdrant` (Postgres 16 on host port 55432, user/password `prov`/`prov`, db `provenance`; Qdrant v1.13.2 on port 6333)
  - If those containers are gone: `docker run -d --name prov-pg -e POSTGRES_PASSWORD=prov -e POSTGRES_USER=prov -e POSTGRES_DB=provenance -p 55432:5432 postgres:16-alpine` and `docker run -d --name prov-qdrant -p 6333:6333 qdrant/qdrant:v1.13.2`
- The compose image `enterpriseai-app:latest` (3.2 GB) is already built.
- **No credentials are set:** no `ANTHROPIC_API_KEY`, no GCP project, no `TAVILY_API_KEY`, and no `ant` CLI. Every LLM and web path falls back to an offline mode.

## Commands

```bash
.venv/Scripts/python -m pytest -q             # 104 tests. Postgres/Qdrant tests are skipped if the containers are down
.venv/Scripts/python -m provenance eval       # benchmark: seed 7 (dev) and seed 1337 (hidden), with all gates
.venv/Scripts/python -m provenance eval --retrieval-models --qdrant-url http://localhost:6333 --json reports/results.json --markdown reports/results.md
.venv/Scripts/python -m provenance serve      # UI + API on :8000. Switch users in the top-right "Acting as" menu
.venv/Scripts/python -m provenance mcp --user employee   # MCP server over stdio
docker compose up -d                          # app, postgres, qdrant, jaeger :16686, prometheus :9090, grafana :3000 (admin/admin)
```

Production-mode local run (verified working):
`PROVENANCE_DB="postgresql://prov:prov@localhost:55432/provenance#schema=demo" PROVENANCE_VECTORS=qdrant QDRANT_URL=http://localhost:6333 PROVENANCE_EMBEDDINGS=bge PROVENANCE_RERANKER=cross-encoder python -m provenance serve`

New CLI commands: `release`, `compare`, `ingest <folder>`, `codecheck [repo]`, `benchmark-v2`; `eval` gained `--baseline`, `--known-failures`, `--llm-baseline`, `--no-red-team`. Restore on boot: with a file/Postgres `PROVENANCE_DB` that already holds a corpus, the server restores instead of regenerating (cold start 54 s, warm 10 s, same open conflicts).

## Architecture map

Core, the Provenance conflict layer, in `provenance/`:

- `normalize.py`: parses values (money, durations, percentages, counts) and scopes. Scopes compare as equal, overlapping or disjoint.
- `extract.py`: rule-based claim extractor. Each claim keeps a verbatim span, and claims whose span can't be verified are rejected.
- `canonical.py`: maps subject names to entities. Order: alias table, then weighted word similarity with a penalty when a distinguishing word is swapped, then a tie-break check. Unmatched subjects go to a review queue.
- `judge.py`: rule-based comparison runs first. `HeuristicJudge` is the offline judge; `LLMJudge` uses LangChain with structured JSON output. Labels without verbatim citations are discarded.
- `pipeline.py`: the `Engine`. Covers ingest, blocking, grouping identical claims by value, detection, severity, routing, the 5 decision actions, suppression rules, decay, export, metrics and spans. Masks PII at ingestion.
- `store.py`: `Store` (SQLite) and `PostgresStore`, both with trigger-enforced append-only decisions. `open_store(url)` picks one, and a URL suffix `#schema=x` selects a Postgres schema.
- `qa.py`: `Retriever` (dense + BM25 + RRF + reranker; components come from settings) and `Answerer` (conflict-aware answers plus the answer verifier).
- `access.py`: redaction. `webhooks.py`: HMAC-signed webhooks with retries.
- `api.py`: FastAPI `/v1` plus `/v1/agent/ask`, `/v1/platform` and `/metrics`. The UI is a React app in `frontend/` (Vite, TypeScript, Tailwind v4, shadcn-style components in `src/components/ui`, motion, lucide). `npm run build` writes it to `provenance/web/app`, which is committed so pip and Docker need no Node; `api.py` serves it at `/` and mounts `/assets`. `web/index.html` is the earlier single-file UI, still served at `/classic`.
- `benchmark/`: `catalog.py` and `generator.py` (seeded corpus with an answer key), `loader.py`, `evaluate.py` (gates, baselines, ablations, `retrieval_matrix`).

Platform layer, EKIP, in `provenance/platform/`:

- `config.py`: environment settings (`PROVENANCE_DB`, `PROVENANCE_VECTORS`, `PROVENANCE_EMBEDDINGS`, `PROVENANCE_RERANKER`, `PROVENANCE_LLM` = none|anthropic|vertex, `TAVILY_API_KEY`, `OTEL_EXPORTER_OTLP_ENDPOINT`, and others).
- `llm.py`: LangChain `ChatAnthropic` or `ChatAnthropicVertex`, with a circuit breaker, retries with backoff and jitter, and token accounting. Structured output uses `method="json_schema"`, because forced tool choice is a 400 on Opus 5.5. Default models: `claude-opus-5-5` for generation, `claude-haiku-5-5` for the judge.
- `agent.py`: LangGraph graph: planner → documents / sql / web (in parallel) → synthesize → verify. The verifier retries once, then falls back to a fixed composition of the evidence. It also removes sentences containing numbers not found in the evidence.
- `retrieval.py`: `HashedEncoder`/`BGEEncoder`, `NumpyIndex`/`QdrantIndex` (access filter applied inside the Qdrant query), and `CrossEncoderReranker` (timeout falls back to the fused order).
- `sql_agent.py`: read-only SQL over allowlisted views. On SQLite it opens `mode=ro` and installs an authorizer; on Postgres it uses a READ ONLY transaction. Text-to-SQL uses the LLM, with template intents as the fallback. `build_demo_warehouse()` builds the demo data.
- `web_agent.py`: Tavily restricted to allowlisted domains, with prompt-injection screening.
- `mcp_server.py`: FastMCP server with per-tool role checks, and `MCPToolbox`, a stdio client with a tool allowlist.
- `guardrails.py`: PII scrubbing (Luhn-checked cards) and prompt-injection detection.
- `telemetry.py`: OpenTelemetry spans (in memory, plus OTLP when configured) and Prometheus counters.

Added in the third session ("do all PRD features regardless of phase"):

- `resolutions.py` (CF-18 suggestions), `codecheck.py` (code vs docs, demo repo generator + eval), `multilingual.py` (language detection, glossary/LLM pivot keeping original spans), `failures.py` (failure loop, double labelling, kappa), `ops.py` (signals and alerts).
- `ingest/`: `parsers.py` (md+front matter, html, MediaWiki xml, docx, pdf via pypdf, json incidents), `connectors.py` (folder, SQL views, web; owner required), `snapshots.py` (content-addressed dir or S3), `worker.py` (background queue, freshness histogram).
- `extract.py`: `LLMExtractor`, `HybridExtractor`, `make_extractor` (`PROVENANCE_EXTRACTOR`). `canonical.py`: optional embedder + LLM tie-break (`PROVENANCE_CANONICALIZATION`).
- `platform/context.py` (token-aware packing), `platform/openai_compat.py` (self-hosted vLLM path), `llm.py` (prompt caching via cache_control, cost per call/answer, streaming), `agent.py` (`stream`, packed evidence, per-answer cost).
- `benchmark/redteam.py` (gate), `benchmark/regression.py` (baseline diff, known failures, quantization rule), `benchmark/v2.py` (anonymised pilot labels); `evaluate.py` adds judge agreement + kappa, self-preference harness (not run offline), severity tuning, LLM document baseline, code-vs-doc, `missed` label ids.
- Engine: per-source thresholds, severity weights + tuning, impact ratings, answer log + thumbs, online metrics, change impact, weekly digests, `Engine.restore`.
- API/UI: suggestion panel, impact rating, streaming ask with thumbs and failure reports, upload, thresholds, change impact, digest preference, Operations view. `docs/labelling-guidelines.md`, `docs/decisions/0001-tracing.md`, `deploy/alerts.yml`, extra Grafana panels.

Deploy: `Dockerfile`, `docker-compose.yml`, `deploy/` (Prometheus config, Grafana provisioning and dashboard JSON), `.github/workflows/ci.yml`.

## Current results (benchmark v1 is synthetic; see the honesty notes in the README)

- Dev (seed 7): precision 1.000, recall 0.939, 0 false positives on 2,106 hard-negative pairs, NDCG@10 0.827, 0 blended answers, 0 access leaks. All 11 gates pass.
- Hidden (seed 1337): precision 1.000, recall 0.919. All gates pass.
- Retrieval with production models (84 questions per split, re-measured after the query-cache fix; full table in `README.md` and `reports/results.md`): dev recall hashed 0.808, BGE 0.863, hybrid RRF 0.862 (MRR 0.979, 21.5 ms p95), hybrid + cross-encoder 0.886 (MRR 0.951, 323 ms p95). Hidden split: BGE 0.846, cross-encoder 0.867.
- Qdrant client 1.20 against the pinned v1.13.2 server prints a version-compatibility warning; tests pass. Upgrading the server image would silence it.

## Unfinished work, in order

All PRD features are implemented. What remains needs things this machine does not have:

1. Run the LLM paths against a real model (set `ANTHROPIC_API_KEY` and `PROVENANCE_LLM=anthropic`): the gates with `LLMJudge`, `eval --llm-baseline`, the self-preference check (needs a second judge family), `PROVENANCE_EXTRACTOR=hybrid` and `PROVENANCE_CANONICALIZATION=llm` on the benchmark.
2. A real pilot corpus for benchmark v2, labelled with `docs/labelling-guidelines.md`.
3. Test the S3 snapshot backend against MinIO.
4. Deploy the public demo (prepared 2026-12-03, not deployed): `deploy/demo/Dockerfile` (480 MB, offline components, ~140 MB RAM, verified locally with Docker) and `fly.toml`. `flyctl` is not installed and needs the user's Fly account (`fly auth login`). Demo mode (`PROVENANCE_DEMO_MODE=1`) blocks connectors, uploads, document/source writes, webhooks, benchmark runs and admin configuration. Vercel was ruled out (stateful server, single instance).

## Known caveats to keep stating honestly

- The LLM paths (judge, planner, final answer, text-to-SQL, LLM extractor, canonicalization tie-break, suggestions, translation, streaming, OpenAI-compatible client) are tested only with scripted stand-ins. They have never called a real API, because no credentials are set.
- The Tavily web agent is tested only with a fake client.
- CI passes on GitHub (tests + gates with Postgres and Qdrant services). It first failed on mcp 2.x and missing pypdf; fixed by pinning `mcp<2` and installing the `ingest` extra.
- Extraction scores are inflated: the generator and the rule extractor share sentence templates.
- The hidden split guards against overfitting thresholds, not templates.
- The canonicalizer misses pure synonyms (for example "training budget" vs "learning and development budget"). These go to the review queue, and Q&A widens its search to queued entities so they can't hide a conflict.

## Gotchas found this session

- **Bash heredocs in this harness collapse `\\` to `\`.** Writing Python regex source through `python - <<EOF` put a literal backspace (`\x08`) into a regex once. Use the Edit/Write tools for code that contains backslashes, and run `grep -rlP "\x08" --include=*.py provenance tests` to check.
- **SQLite authorizer:** `COUNT(*)` over a view becomes a column-less read of the base table. Only that read is allowed, and only for tables behind an allowlisted view.
- **Metrics:** benchmark engines pass `PipelineOptions(emit_metrics=False)` so dashboards show live traffic only.
- **Working on the UI:** `cd frontend && npm install && npm run dev` (Vite on :5173, proxying `/v1` and `/metrics` to the API on :8000). Run `npm run build` and commit `provenance/web/app` after changes. Views live in `frontend/src/views`, the shell in `src/components/shell.tsx`, theme tokens in `src/index.css` (the accent is one variable, `--a`; every shade is mixed from it).
- **Testing the UI:** `npm run build` type-checks; then headless Chrome screenshots: `chrome.exe --headless=new --screenshot=... --virtual-time-budget=120000 http://localhost:PORT/#view`. Shorter budgets capture mid-animation and look half-rendered.
- **Bash heredocs with an apostrophe inside a Python string fail to parse** (`unexpected EOF`). Write patch scripts to the scratchpad with the Write tool and run them.
- **Severity thresholds are on the 0-100 severity scale**, and the more permissive side's threshold applies to a conflict.
- **Communication style:** the user's session has caveman mode active (terse replies). Files and docs are written in normal prose.
