# Handoff: Provenance (knowledge conflict and decay detection)

Last updated 2026-12-04. Read this first in the next session, then `README.md`.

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
.venv/Scripts/python -m pytest -q             # 130 tests. Postgres/Qdrant tests are skipped if the containers are down
.venv/Scripts/python -m provenance eval       # generated benchmark: seed 7 (tuning) and seed 1337 (same templates), all gates
.venv/Scripts/python -m provenance eval-docs  # hand-written set in evaluation/: the honest detection number
.venv/Scripts/python -m provenance audit-verify --db data/provenance.db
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

Added in the fourth session (principal-engineer review, 2026-12-04):

- `auth.py`: `PROVENANCE_AUTH=dev|proxy`. Proxy mode trusts `X-Forwarded-Email` only from `PROVENANCE_PROXY_TRUSTED` CIDRs and/or with `X-Proxy-Secret`; it fails closed at start without one. `User.email` and a directory file (`PROVENANCE_USER_DIRECTORY`). Before this, `PROVENANCE_DEV_AUTH=0` returned 401 for everything.
- `concurrency.py`: `RWLock`. `STATE.lock` is one; `@reads` and `@writes` in `api.py` classify every endpoint. Read locks are counted, not thread-owned, because Starlette iterates streaming generators across pool threads. `Engine.answer_lock` covers the writes that questions make (answer log, reach counters). `tests/test_hardening.py::test_read_endpoints_wait_for_a_writer` fails on the old code; the random stress test did not.
- Uploads: plain `def` (thread pool), body read up to the cap, `ingest/sandbox.py` parses in a child process with a timeout (plus rlimits on POSIX), `parsers.py` refuses DOCTYPE XML, DOCX zip bombs and PDFs over 1,000 pages. `limits.py`: per-user token buckets. `access.check_grant`: non-admins may name only themselves or teammates as owners, and share only with their own groups (front matter included).
- `store.py`: decisions and audit log hash-chained (`verify_chain`, `chain_head`, `GET /v1/audit/verify`); audit log now append-only by trigger; `acquire_writer_lease` (Postgres advisory lock or a file lock), taken at server start.
- `judge.py`: exchange rates via `PROVENANCE_FX_RATES` with a date; unknown currencies are not compared (they used to count as USD).
- `benchmark/external.py` + `evaluation/handwritten-v1`: labelled hand-written documents. Result: recall 0.111 (2 of 18), precision 1.0, 7 of 36 labelled statements yield a claim. **Do not tune against this set** (see `evaluation/README.md`).
- Results carry the commit with `-dirty` when tracked code differed. CI builds and type-checks the UI and fails on a stale committed build. `.gitattributes` keeps `frontend/` in LF.
- Frontend: `GET /v1/auth`; in proxy mode no bearer token is sent, the user switcher and "Switch to" buttons are hidden.
- `deploy/auth/`: oauth2-proxy compose overlay (app port unpublished, proxy on a fixed address in a private network) and an example directory.

Deploy: `Dockerfile`, `docker-compose.yml`, `deploy/` (Prometheus config, Grafana provisioning and dashboard JSON, `auth/` sign-in overlay), `.github/workflows/ci.yml`.

## Current results

- **Hand-written documents (`evaluation/handwritten-v1`): precision 1.000, recall 0.111 (2 of 18), 7 of 36 labelled statements yield a claim.** This is the number to quote.
- Generated benchmark, seed 7 (used for tuning): precision 1.000, recall 0.939, 0 false positives on 2,106 hard-negative pairs, NDCG@10 0.827, 0 blended answers, 0 access leaks. All gates pass. It shares templates with the extractor, so it shows the plumbing works, not quality.
- Seed 1337 (same templates): precision 1.000, recall 0.919. All gates pass.
- Retrieval with production models (84 questions per split, re-measured after the query-cache fix; full table in `docs/results.md` and `reports/results.md`): dev recall hashed 0.808, BGE 0.863, hybrid RRF 0.862 (MRR 0.979, 21.5 ms p95), hybrid + cross-encoder 0.886 (MRR 0.951, 323 ms p95). Seed 1337: BGE 0.846, cross-encoder 0.867.
- Qdrant client 1.20 against the pinned v1.13.2 server prints a version-compatibility warning; tests pass. Upgrading the server image would silence it.

## Unfinished work, in order

All PRD features are implemented. The open problem is detection quality on real writing.

1. Extraction on real documents. A development set of real pages now exists: `evaluation/gitlab-handbook-dev` (10 GitLab handbook pages, 11 conflicts, 10 look-alikes; rules give recall 0.091, precision 0.5). Tune against it, then run `handwritten-v1` once. Next: run `PROVENANCE_EXTRACTOR=hybrid` with a real model on both sets and report accuracy and cost per document. The user will supply a non-Anthropic key; use `PROVENANCE_LLM=openai-compatible` (`PROVENANCE_OPENAI_BASE_URL`, `PROVENANCE_OPENAI_API_KEY` in a gitignored `.env`), change default model names, and check that the provider supports `json_schema` structured output.
2. The engine keeps state in memory, so one process owns a database (lease enforced). Moving claims, conflicts and blocks into indexed tables queried in place would allow replicas; not started.
3. Done 2026-12-04: Postgres tests for the hash chain (tamper detection, reopen, upgrade of an old schema) and the advisory-lock lease (second holder refused, other schema allowed, released when the connection closes) pass locally and in CI's Postgres service.
4. Run the LLM paths against a real model (set `ANTHROPIC_API_KEY` and `PROVENANCE_LLM=anthropic`): the gates with `LLMJudge`, `eval --llm-baseline`, the self-preference check (needs a second judge family), `PROVENANCE_EXTRACTOR=hybrid` and `PROVENANCE_CANONICALIZATION=llm` on the benchmark.
2. A real pilot corpus for benchmark v2, labelled with `docs/labelling-guidelines.md`.
3. Done 2026-12-04: `test_snapshots_on_s3_compatible_storage` passes against SeaweedFS (`docker run -d --name prov-s3 -p 8333:8333 chrislusf/seaweedfs:latest server -s3 -dir=/data`; from Git Bash prefix `MSYS_NO_PATHCONV=1`). MinIO images are no longer pullable from Docker Hub or quay.io. CI has no S3 service, so the test skips there.
4. Fly deploy: dropped by the user on 2026-12-04 (run everything locally with `docker compose`). Prepared files kept: `deploy/demo/Dockerfile` (480 MB, offline components, ~140 MB RAM, verified locally with Docker) and `fly.toml`. `flyctl` is not installed and needs the user's Fly account (`fly auth login`). Demo mode (`PROVENANCE_DEMO_MODE=1`) blocks connectors, uploads, document/source writes, webhooks, benchmark runs and admin configuration. Vercel was ruled out (stateful server, single instance).

## Known caveats to keep stating honestly

- The LLM paths (judge, planner, final answer, text-to-SQL, LLM extractor, canonicalization tie-break, suggestions, translation, streaming, OpenAI-compatible client) are tested only with scripted stand-ins. They have never called a real API, because no credentials are set.
- The Tavily web agent is tested only with a fake client.
- CI passes on GitHub (tests + gates with Postgres and Qdrant services). It first failed on mcp 2.x and missing pypdf; fixed by pinning `mcp<2` and installing the `ingest` extra.
- Extraction scores on the generated benchmark are inflated: the generator and the rule extractor share sentence templates. On hand-written documents recall is 0.111.
- Seed 1337 guards against overfitting thresholds, not templates. Do not call it a hidden test set.
- The canonicalizer misses pure synonyms (for example "training budget" vs "learning and development budget"). These go to the review queue, and Q&A widens its search to queued entities so they can't hide a conflict.

## LLM provider (2026-12-04)

The user supplied a DeepSeek key, stored only in the gitignored `.env` (the CLI now loads `.env`; tests set `PROVENANCE_NO_DOTENV=1` so they never read it). Settings: `PROVENANCE_LLM=openai-compatible`, base URL `https://api.deepseek.com`, models `deepseek-v4-pro` (generation) and `deepseek-flash` (judge), `PROVENANCE_OPENAI_JSON_MODE=json_object` (schema goes in the prompt). On 2026-12-04 the account balance was $0.00 and every call returned `insufficient_balance_error`, so no LLM path has run yet. Add DeepSeek prices with `PROVENANCE_PRICES` before reporting cost. The key was pasted in chat; the user was told to rotate it.

## LLM run status (2026-12-04, end of session)

- OpenRouter key in `.env` (free tier: free models only, 50 requests a day, $0 credit). Model `nvidia/nemotron-3.5-super-vl:free`, JSON mode `json_schema`. DeepSeek settings are kept commented out in `.env` (balance $0).
- New: `eval-docs --extractor rules|llm|hybrid`; `PROVENANCE_EXTRACT_BATCH_CHARS` groups neighbouring sections per request; `eval-docs` warns and lists sections that failed extraction.
- The first hybrid run on `gitlab-handbook-dev` (batch 10,000 chars) took 27 min and hit the 50/day limit, so it is incomplete and unscored. Next: rerun when the quota resets (or after the user adds credit; $10 of OpenRouter credit raises free models to 1,000 requests a day), with a larger batch size to stay under 50 calls. Then run `handwritten-v1` once.
- Known LLM-extractor issue on real pages: any `status` claim that is not a rename becomes `retired`, so "reimbursable" or "prohibited" become retirement claims. Fix before trusting LLM status claims.
- README was rewritten (short overview, screenshot `docs/images/inbox.png`); detail moved to `docs/reference.md`, `docs/deployment.md`, `docs/results.md`.
- Git history was rewritten and force-pushed to drop Claude co-author lines. Never add Claude attribution to commits or PRs (user instruction). Local branch `backup-before-coauthor-removal` holds the old history, never pushed; delete when the user agrees.

## Gotchas found this session

- **Bash heredocs in this harness collapse `\\` to `\`** (it bit again in session four: a `\\n` in an f-string became a real newline). Writing Python regex source through `python - <<EOF` put a literal backspace (`\x08`) into a regex once. Use the Edit/Write tools for code that contains backslashes, and run `grep -rlP "\x08" --include=*.py provenance tests` to check.
- **SQLite authorizer:** `COUNT(*)` over a view becomes a column-less read of the base table. Only that read is allowed, and only for tables behind an allowlisted view.
- **Metrics:** benchmark engines pass `PipelineOptions(emit_metrics=False)` so dashboards show live traffic only.
- **Working on the UI:** `cd frontend && npm install && npm run dev` (Vite on :5173, proxying `/v1` and `/metrics` to the API on :8000). Run `npm run build` and commit `provenance/web/app` after changes. Views live in `frontend/src/views`, the shell in `src/components/shell.tsx`, theme tokens in `src/index.css` (the accent is one variable, `--a`; every shade is mixed from it).
- **Testing the UI:** `npm run build` type-checks; then headless Chrome screenshots: `chrome.exe --headless=new --screenshot=... --virtual-time-budget=120000 http://localhost:PORT/#view`. Shorter budgets capture mid-animation and look half-rendered.
- **Bash heredocs with an apostrophe inside a Python string fail to parse** (`unexpected EOF`). Write patch scripts to the scratchpad with the Write tool and run them.
- **Severity thresholds are on the 0-100 severity scale**, and the more permissive side's threshold applies to a conflict.
- **Communication style:** the user's session has caveman mode active (terse replies). Files and docs are written in normal prose.
