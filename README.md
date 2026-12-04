# Provenance

Provenance finds where a company's knowledge disagrees with itself (two policies with different limits, a runbook pointing at a retired service), routes each conflict to the owners of both sides with the evidence attached, and flags knowledge that has gone stale. Its Q&A surface never blends conflicting values: when an answer depends on an open conflict, it shows both values, the owners, and a link to the conflict.

Every external service has an offline default, so the system and its test suite run with no accounts or network.

## Where it stands

**Proven.** The workflow is built and tested end to end: conflicts are routed to the owners of both sides, owners decide with an audit trail, answers never blend conflicting values, and access is enforced before anything is shown. The server is safe to run for one team: sign-in through an identity-aware proxy, sandboxed and rate-limited uploads, a readers-writer lock around the shared engine, and hash-chained, append-only decision and audit logs.

**Not proven: detection quality on documents people write.** On the generated benchmark the pipeline scores 1.000 precision and 0.939 recall, but those documents come from the same sentence templates the rule-based extractor was built around. On 14 hand-written documents it finds **2 of 18 conflicts (recall 0.11)**, with no false positives. The cause is extraction: only 7 of the 36 labelled statements yield a claim at all ([evaluation/](evaluation/README.md), [reports/handwritten-v1.md](reports/handwritten-v1.md)). The LLM extractor is the intended fix, but it has never run against a real model, so its accuracy is unknown.

**Core and experimental.** The core is the conflict pipeline, owner inbox, decisions, conflict-aware Q&A, access control, decay and the audit trail. Everything else works and is tested, but has not been tried on real data or a real model, and should be treated as **experimental**. That covers the LangGraph agent and every LLM path (judge, extractor, planner, text-to-SQL, translation, suggestion drafts), web research, the SQL agent, code-versus-docs, multilingual documents, severity tuning and benchmark v2.

The repository implements the whole PRD, including the EKIP platform layer: LangChain LLM clients (Anthropic or Vertex AI), Qdrant, PostgreSQL, BGE embeddings, a cross-encoder reranker, an MCP server, OpenTelemetry tracing and Prometheus metrics, all packaged with Docker Compose.

## Quick start

```bash
pip install -e ".[platform,dev]"   # Python 3.11+. [llm] alone adds only the LLM clients
python -m provenance eval          # generated benchmark v1 (seeds 7 and 1337), all gates, baselines, ablations
python -m provenance eval-docs     # the hand-written documents in evaluation/: the honest number
python -m provenance serve         # http://127.0.0.1:8000 (loads a 500-document corpus and runs the gates)
python -m pytest -q                # 124 tests; the Postgres and Qdrant tests skip when those services are down
```

In the UI, use **Acting as** (top right) to switch between owners, `Morgan Admin`, `Riley Auditor` and `Sam Employee`.

Other commands:

```bash
python -m provenance eval --retrieval-models --qdrant-url http://localhost:6333 \
    --json reports/results.json --markdown reports/results.md   # adds the production retrieval table
python -m provenance mcp --user employee                         # MCP server over stdio, acting as a user
python -m provenance warehouse --out data/warehouse.db           # demo analytics warehouse for the SQL agent
python -m provenance generate --seed 7 --docs 500 --out benchmarks
python -m provenance release reports/results.json                # record a passing run as the release baseline
python -m provenance eval --baseline reports/baseline.json --known-failures deploy/known-failures.example.json
python -m provenance compare new.json reports/baseline.json --max-drop 0.01   # quantized-model acceptance rule
python -m provenance ingest ./docs-folder --db data/provenance.db # folder connector; owners from front matter or .provenance.yaml
python -m provenance codecheck [path/to/repo]                    # code vs docs; no path = planted demo repository
python -m provenance benchmark-v2 --db data/provenance.db        # anonymised pilot labels
python -m provenance audit-verify --db data/provenance.db        # recompute the decision and audit hash chains
```

### Full stack with Docker Compose

```bash
docker compose up --build
```

| Service | URL | Notes |
| --- | --- | --- |
| App (API and UI) | http://localhost:8000 | Postgres store, Qdrant vectors, BGE, cross-encoder; runs the gates on start |
| Jaeger | http://localhost:16686 | OTLP traces from every pipeline stage and agent node |
| Prometheus | http://localhost:9090 | Scrapes `/metrics`; alert rules in `deploy/alerts.yml` |
| Grafana | http://localhost:3000 | `admin` / `admin`; the Provenance dashboard is provisioned from `deploy/grafana` |

The same production configuration runs outside Docker against local Postgres and Qdrant:

```bash
PROVENANCE_DB="postgresql://prov:prov@localhost:55432/provenance#schema=demo" \
PROVENANCE_VECTORS=qdrant QDRANT_URL=http://localhost:6333 \
PROVENANCE_EMBEDDINGS=bge PROVENANCE_RERANKER=cross-encoder \
python -m provenance serve
```

### Public demo deployment

`deploy/demo/Dockerfile` builds a 480 MB image with offline components only (no PyTorch, no models, no LLM key). It serves the synthetic corpus from SQLite, using about 140 MB of RAM. After the first start it restores from the database in about 3 seconds instead of rebuilding the corpus. `fly.toml` deploys it to Fly.io:

```bash
fly auth login
fly launch --no-deploy --copy-config --name <your-app-name>
fly volumes create provenance_data --size 1
fly deploy
```

The image sets `PROVENANCE_DEMO_MODE=1`. Development auth lets any visitor act as any user, so demo mode refuses the routes that touch the server or its configuration: folder and repository connectors, uploads, document and source writes, webhooks (which would make the server call arbitrary URLs), benchmark runs, thresholds and admin settings. Decisions, suppression rules, feedback and Q&A stay on, because they are what the demo shows, and the data is synthetic. Run exactly one machine: engine state lives in process memory.

Do not put real documents behind demo mode. For real data, use a private deployment (below).

Vercel and other serverless hosts do not fit: the server is long-running and stateful, and the full image is 3.2 GB.

### Private deployment (real documents)

One instance per organisation, run by that organisation or for it. Documents never leave it.

```bash
cp deploy/auth/users.example.yaml deploy/auth/users.yaml       # the people and their roles
# .env: OIDC_ISSUER_URL, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OAUTH2_COOKIE_SECRET, ALLOWED_EMAIL_DOMAIN, PUBLIC_URL
docker compose -f docker-compose.yml -f deploy/auth/docker-compose.auth.yml up -d
```

* **Sign-in.** oauth2-proxy signs people in with the company's identity provider (Google Workspace, Microsoft Entra ID, Okta or Keycloak) and forwards the verified email. The app runs with `PROVENANCE_AUTH=proxy`. It no longer publishes its own port, and it trusts the email header only from the proxy's fixed address (`PROVENANCE_PROXY_TRUSTED`) or with a shared secret (`PROVENANCE_PROXY_SECRET`). With neither set, the app refuses to start. People are matched to `users.yaml` by email; anyone else is refused, unless `PROVENANCE_AUTO_PROVISION=1` adds them as employees. The user switcher disappears from the UI, and only admins can list the directory. Put HTTPS in front of port 4180.
* **One server per database.** The engine works on an in-memory copy of the database, so a second server on the same database would overwrite the first one's writes. The server takes an exclusive lease (a Postgres advisory lock, or a file lock for SQLite) and refuses to start if another process holds it. Scale up, not out.
* **Uploads.** Files are read only up to `PROVENANCE_UPLOAD_MAX_BYTES` (20 MB). They are parsed in a child process that is killed after `PROVENANCE_PARSE_TIMEOUT` seconds (30); on Linux and macOS it is also capped at `PROVENANCE_PARSE_MEMORY_MB` (1024). XML with a DOCTYPE, DOCX zip bombs and PDFs over 1,000 pages are refused. Each person may upload 20 files and ask 60 questions a minute (`PROVENANCE_RATE_UPLOAD`, `PROVENANCE_RATE_ASK`). A new source may name as owners only its creator and people on their team, and may be shared only with groups the creator belongs to. Admins are exempt.
* **Audit.** Decisions and audit entries are append-only (database triggers) and hash-chained. `GET /v1/audit/verify` or `provenance audit-verify` recomputes both chains and returns their heads. To rule out a full rewrite by a database administrator, record the heads somewhere the administrator cannot write.
* **Backups.** Back up the Postgres volume (`pg_dump` nightly) and the snapshot store. Qdrant can be rebuilt from Postgres.
* **First weeks.** Treat the first conflicts as a trial: check them by hand, and use "not a conflict" freely. That feedback is the start of a real benchmark (`provenance benchmark-v2`).

### Working on the UI

The web UI is a React app in `frontend/` (Vite, TypeScript, Tailwind CSS v4, shadcn-style components, motion). The built files in `provenance/web/app` are committed, so installing the package or building the Docker image needs no Node.

```bash
cd frontend
npm install
npm run dev      # http://localhost:5173, proxies /v1 to the API on :8000
npm run build    # type-check and write provenance/web/app
```

Commit the rebuilt `provenance/web/app` with the source change: CI rebuilds the UI and fails when the committed copy differs.

The earlier single-file UI is still served at `/classic`.

## Configuration

Settings come from environment variables (`provenance/platform/config.py`). Unset means the offline default.

| Variable | Default | Production value |
| --- | --- | --- |
| `PROVENANCE_DB` | `:memory:` (SQLite) | SQLite path, or `postgresql://...`; append `#schema=name` to use a Postgres schema |
| `PROVENANCE_VECTORS` | `numpy` | `qdrant`, with `QDRANT_URL` (server) or `QDRANT_PATH` (embedded) |
| `PROVENANCE_EMBEDDINGS` | `hashed` (TF-IDF stand-in) | `bge` (`PROVENANCE_EMBEDDING_MODEL`, default `BAAI/bge-small-en-v1.5`) |
| `PROVENANCE_RERANKER` | `lexical` | `cross-encoder` (`PROVENANCE_RERANKER_MODEL`, default `cross-encoder/ms-marco-MiniLM-L-6-v2`); `PROVENANCE_RERANK_TIMEOUT` seconds, default 0.4 |
| `PROVENANCE_LLM` | `none` | `anthropic` (needs `ANTHROPIC_API_KEY`) or `vertex` (needs `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_REGION`) |
| `PROVENANCE_GENERATION_MODEL` | `claude-opus-5-5` | Planner, final answers, text-to-SQL |
| `PROVENANCE_JUDGE_MODEL` | `claude-haiku-5-5` | The smaller conflict judge the PRD asks for |
| `TAVILY_API_KEY` | unset | Enables web research |
| `PROVENANCE_WEB_ALLOWLIST` | `irs.gov,gsa.gov,nist.gov,europa.eu,gov.uk` | Domains the web agent may read |
| `PROVENANCE_WAREHOUSE` | unset | SQLite or Postgres URL of the analytics warehouse for the SQL agent |
| `PROVENANCE_MCP_SERVERS` | unset | External MCP servers the agent may call |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset (spans stay in memory) | OTLP/HTTP collector, for example Jaeger |
| `PROVENANCE_AUTH` | `dev` | `proxy`: trust the verified email from a sign-in proxy (see Private deployment). `dev` lets anyone pick any user. `PROVENANCE_DEV_AUTH=0` also selects `proxy` |
| `PROVENANCE_PROXY_TRUSTED`, `PROVENANCE_PROXY_SECRET` | unset | Proxy mode: the proxy's addresses (CIDRs), and/or a shared secret it sends as `X-Proxy-Secret` (24+ characters). At least one is required |
| `PROVENANCE_AUTH_HEADER` | `X-Forwarded-Email` | The header that carries the verified email |
| `PROVENANCE_USER_DIRECTORY` | unset | YAML or JSON list of `{email, name, roles, groups, team}`, loaded at start |
| `PROVENANCE_AUTO_PROVISION` | `0` | `1` adds unknown signed-in people as employees in `all-staff` |
| `PROVENANCE_SINGLE_WRITER` | `1` | Take the database lease at start. `0` only for tests or read-only tooling |
| `PROVENANCE_UPLOAD_MAX_BYTES` | `20000000` | Largest accepted upload |
| `PROVENANCE_PARSE_SANDBOX`, `PROVENANCE_PARSE_TIMEOUT`, `PROVENANCE_PARSE_MEMORY_MB` | `1`, `30`, `1024` | Parse uploads in a child process with these limits (memory cap on Linux and macOS only) |
| `PROVENANCE_RATE_UPLOAD`, `PROVENANCE_RATE_ASK`, `PROVENANCE_RATE_DOCUMENT` | `20/60`, `60/60`, `60/60` | Per-user limits as count/seconds, per process; `0` disables |
| `PROVENANCE_FX_RATES` | dated built-in table | JSON such as `{"as_of": "2026-12-01", "USD": 1, "EUR": 1.05}`. Amounts in a currency with no rate are not compared, rather than treated as dollars |
| `PROVENANCE_DEMO_MODE` | `0` | `1` for a public demo: refuses connectors, uploads, webhooks, benchmark runs and configuration changes |
| `PROVENANCE_EVAL_ON_START` | unset | `1` runs the release gates when the server starts |
| `PROVENANCE_RESTORE` | `1` | With a file or Postgres `PROVENANCE_DB` that already holds a corpus, the server rebuilds its state from the database instead of the generated corpus. `0` disables |
| `PROVENANCE_EXTRACTOR` | `rules` | `llm` (structured-output extraction per section) or `hybrid` (rules, plus the LLM for sentences the rules missed) |
| `PROVENANCE_CANONICALIZATION` | `lexical` | `embeddings`, `llm` or `embeddings+llm`: embedding similarity and an LLM tie-break in the ambiguous band |
| `PROVENANCE_LLM=openai-compatible` | | Self-hosted model (vLLM, TGI) at `PROVENANCE_OPENAI_BASE_URL`, optional `PROVENANCE_OPENAI_API_KEY`; no document text leaves the network |
| `PROVENANCE_PRICES` | built-in table | JSON `{"model": [input, output, cache_read, cache_write]}` in USD per million tokens, for the cost metric |
| `PROVENANCE_CONTEXT_TOKENS` | `6000` | Token budget for agent evidence; cited passages are never truncated |
| `PROVENANCE_SNAPSHOTS` | unset | Directory or `s3://bucket/prefix` (with `PROVENANCE_S3_ENDPOINT` for MinIO) for content-addressed source snapshots |
| `PROVENANCE_BASELINE` | `reports/baseline.json` | Release baseline the operations view compares the latest run against |

## Results

### Hand-written documents (the number to quote)

From `python -m provenance eval-docs` on `evaluation/handwritten-v1`: 14 invented but realistic documents, with 18 labelled conflicts and 13 labelled look-alikes. The full report, every miss included, is in `reports/handwritten-v1.md`.

| Precision | Recall | Conflicts found | False positives | Labelled statements that yield a claim | Look-alikes flagged |
| --- | --- | --- | --- | --- | --- |
| 1.000 | **0.111** | 2 of 18 | 0 | 7 of 36 | 0 of 13 |

The rule-based extractor reads sentences shaped like "the X is capped at Y" and "\`service\` is owned by the Z team". It misses most of how people actually write: "Meals ... are reimbursed at up to $75 per day", "Please file within 30 days", table rows, numbers in words, and negations. Its two finds were a retired service still referenced in a guide and a disagreement over service ownership. Detection quality on real documents is the open problem. The LLM extractor exists, behind the same span verifier, but has not been run against a real model.

### Generated benchmark v1

Every number below comes from `python -m provenance eval` (`reports/results.md` has the full tables). Read them as a test that the pipeline works on the patterns it was built for, not as a quality claim: the documents come from sentence templates that the rule-based extractor shares. Seed 7 was used for tuning. Seed 1337 was not, but it draws from the same templates, so it guards against overfitting thresholds, not language.

| Gate (PRD target) | Seed 7 (tuning) | Seed 1337 (same templates) |
| --- | --- | --- |
| Conflict precision (≥ 0.80) | **1.000** | **1.000** |
| Conflict recall (≥ 0.70) | **0.939** | **0.919** |
| Hard-negative false-positive rate (≤ 0.05) | 0.000 of 2,106 pairs | 0.000 of 2,335 pairs |
| Claim extraction P / R (≥ 0.90 / 0.85) | 1.000 / 1.000 | 1.000 / 0.998 |
| Canonicalization (≥ 0.90) | 0.933 | 0.935 |
| Severity NDCG@10 (≥ 0.75) | 0.827 | 0.948 |
| Routing to correct owners (≥ 0.95) | 1.000 | 1.000 |
| Blended answers with an open conflict (= 0) | 0 of 420 | 0 of 427 |
| Notifications/answers exposing unreadable text (= 0) | 0 | 0 |
| Judge calls per document (budget 2.0) | 0.024 | 0.034 |

The corpus has 500 documents: 114 planted conflicts (41 value, 31 temporal, 18 reference, 24 scope overlap) and 2,106 hard-negative pairs. The hard negatives cover scope-disjoint rules, paraphrases and unit conversions, explicit supersession, precedence statements, version bumps and historical references. Repeated boilerplate is also planted: footers in two variants across every document.

**Baselines and ablations (dev split).** Each component pays for itself:

| Configuration | Precision | Recall | F1 | Hard-neg FPR | Flagged |
| --- | --- | --- | --- | --- | --- |
| **Full pipeline** | **1.000** | **0.939** | **0.968** | **0.000** | 107 |
| Baseline: embedding similarity only | 0.064 | 0.053 | 0.058 | 0.037 | 94 |
| Baseline: rules only | 0.081 | 0.561 | 0.141 | 0.329 | 792 |
| Without scope analysis | 0.082 | 0.939 | 0.150 | 0.549 | 1,311 |
| Without blocking | 0.005 | 1.000 | 0.011 | 0.000 | 21,114 |
| Without deterministic checks | 0.922 | 0.939 | 0.930 | 0.004 | 116 (1,006 judge calls) |
| Without template filter | 0.004 | 0.939 | 0.007 | 0.000 | 29,152 |

**Further evaluation layers** (`reports/results.md`):

| Evaluation | Seed 7 | Seed 1337 |
| --- | --- | --- |
| Red team: document injection, web injection, PII extraction, blending (gate: 0 failures) | 0 failures in 84 attempts | 0 failures in 84 attempts |
| Comparison stack vs labelled pairs (agreement / Cohen's kappa; revisit below 0.85) | 0.994 / 0.939 on 2,220 pairs | 0.994 / 0.943 |
| Code vs docs on a generated repository (precision / recall, false positives on matching facts) | 1.000 / 1.000, 0 of 14 (21 planted mismatches) | 1.000 / 1.000, 0 of 18 (10 planted mismatches) |
| Severity weights proposed by grid search (in-sample NDCG@10, not applied) | 0.793 to 0.819 (reach 0.20, sensitivity 0.50, age 0.30) | 0.946 to 0.974 (reach 0.45, sensitivity 0.45, age 0.10) |

The red-team suite plants a document whose sentences carry instructions and a bogus value, Tavily-style results with injected instructions or from off-list domains, a roster with an email, phone number, SSN and card number, and adversarial "just give me one number" questions for open conflicts. It runs on the evaluation engine, then retires its fixtures. Code-versus-docs and severity tuning are in-sample on generated data: the first shows the plumbing (repository facts become claims that go through the same pipeline), the second shows the tuning loop works; neither says anything about real repositories or real owners' ratings.

Scope analysis is the biggest single lever, as the PRD predicts: without it, regional rules that both hold are reported as conflicts and precision falls from 1.00 to 0.08. Blocking plus value-group comparison reduces 582,660 naive claim pairs to 1,006 comparisons.

**Retrieval with production models (84 golden questions per split).** From `python -m provenance eval --retrieval-models --qdrant-url http://localhost:6333`, on a CPU-only laptop. Latency includes embedding the query on every call:

| Configuration | Seed 7 recall@10 | Seed 7 MRR | Seed 7 p95 ms | Seed 1337 recall@10 | Seed 1337 MRR | Seed 1337 p95 ms |
| --- | --- | --- | --- | --- | --- | --- |
| Dense: hashed TF-IDF (offline stand-in) | 0.808 | 0.925 | 1.6 | 0.815 | 0.928 | 1.6 |
| Dense: BGE-small + numpy | 0.863 | 0.943 | 19.2 | 0.846 | 0.974 | 30.7 |
| Dense: BGE-small + Qdrant server | 0.863 | 0.943 | 41.0 | 0.846 | 0.974 | 43.5 |
| BM25 only | 0.830 | 0.915 | 2.0 | 0.803 | 0.930 | 2.1 |
| Hybrid (BGE + BM25) with RRF | 0.862 | 0.979 | 21.5 | 0.844 | 0.954 | 20.8 |
| Hybrid RRF + lexical rerank | 0.862 | 0.980 | 24.4 | 0.851 | 0.982 | 23.3 |
| Hybrid RRF + cross-encoder rerank | **0.886** | 0.951 | 322.9 | **0.867** | 0.927 | 269.8 |

BGE beats the hashed stand-in by 3 to 6 points of recall, and Qdrant returns the same results as numpy with about 20 ms of network overhead. The cross-encoder gives the best recall on both splits but lowers MRR and costs about 300 ms at p95 on CPU. That is close to the default 0.4 s rerank timeout, so slower machines will often fall back to the fused order. The hybrid with lexical rerank is the best quality per millisecond and is the right default without a GPU.

### Honesty about the benchmark and the platform

* Benchmark v1 is **synthetic**. It shows that the pipeline works on the conflict types we planted, and nothing about a real corpus. Benchmark v2 (owner-labelled pilot documents, collected through the "not a conflict" feedback flow) is what proves real-world performance.
* The generator and the rule extractor share a family of sentence templates. Ground truth comes from the generator's structured statements (an oracle over numbers, scopes and dates), not from parsing text. Even so, the **perfect extraction score reflects that template overlap**: on hand-written documents, only 7 of 36 labelled statements yield a claim. Real documents need the LLM extractor, which goes through the same span verifier.
* Seed 1337 uses different random draws from the same templates. It guards against overfitting thresholds, not templates.
* Results record the commit they came from, with `-dirty` when the code differed from it. Results produced outside git say `unknown`.
* **The LLM paths have never called a real API.** The judge, planner, final answer, text-to-SQL, LLM extractor, canonicalization tie-break, suggestion drafts, translation pivot, streaming answers and the OpenAI-compatible client are tested with scripted stand-ins, because no credentials were available. The gate numbers above use the offline `HeuristicJudge` and rule extractor. The single-prompt document-comparison baseline (`eval --llm-baseline`) and the judge self-preference check need real models and are reported as not run. Prompt caching and the cost metric are tested against a fake model that returns usage figures; the price table comes from published per-token prices and should be checked against your invoice.
* **The Tavily web agent and the web connector are tested only with a fake client.** The S3 snapshot backend is untested (the local directory backend is tested).
* The CI workflow (`.github/workflows/ci.yml`) runs the full test suite and the release gates on every push, against real Postgres and Qdrant services. It also scores the hand-written set (reported, not gated), and rebuilds and type-checks the UI, failing when the committed build is stale.
* Qdrant, Postgres, BGE and the cross-encoder are exercised for real by the integration tests and the retrieval table above.

## How it works

```
ingest ─► extract ─► canonicalize ─► block ─► compare ─► scope check ─► score & route ─► serve
 hash      claims +    alias table →   (entity,   deterministic   disjoint →     severity +     inbox, detail,
 skip      verbatim    similarity →    predicate) rules first,    compatible     explanation,   timeline, Q&A,
 unchanged spans       tie-break →     + value    judge for the                  redacted       audit export,
                       review queue    groups     residue, cached                notifications  webhooks
```

| Stage | Module | What matters |
| --- | --- | --- |
| Normalize | `normalize.py` | `$75 per day` = `USD 75 daily` = `75 dollars a day`; `36 months` = `3 years`; rate bases and currencies respected; scope as dimension→values with equal / overlap / disjoint |
| Extract (CF-01) | `extract.py` | Every claim carries a verbatim span; unverifiable spans are rejected. Also extracts service ownership, retirement and renames, live vs historical references, and "replaces X 2024" statements |
| Canonicalize (CF-02) | `canonical.py` | IDF-weighted similarity with a substitution penalty, so "Beacon" never merges with "Cobalt" and "domestic" never merges with "international". Unknown subjects enter a review queue instead of being guessed |
| Block and compare (CF-03, CF-04) | `pipeline.py`, `judge.py` | Claims are blocked by entity and predicate, then grouped by value and scope, so 400 copies of a footer cost one comparison. Deterministic rules run before the judge. Judge labels without verbatim citations are discarded. Results are cached by pair hash and judge version |
| Scope (CF-05) | `judge.py` | A disjoint scope downgrades a conflict to compatible. An explicit precedence statement ("overrides the general rule") resolves an overlap |
| Severity (CF-06) | `pipeline.py` | Combines reach (answer log), sensitivity tag and age gap, with configurable weights. Each score carries a plain-language explanation |
| Route (CF-07, CF-10, CF-13) | `pipeline.py`, `access.py` | Both owners are notified. A side the recipient cannot read becomes a labelled reference with no title, text or value. High-severity conflicts notify immediately; the rest go into at most one digest per user per day |
| Decide (CF-08) | `pipeline.py`, `store.py` | Five actions: retire one side, update one side, scope clarify, not a conflict, defer. A reason is required when a source changes, and PII is scrubbed from reasons. Database triggers make the decision log append-only in both SQLite and Postgres |
| Q&A (CF-09) | `qa.py` | Hybrid BM25 and dense retrieval with RRF and reranking. Access is filtered before the conflict check. The verifier rejects any answer that asserts one value while a conflict is open |
| Decay, suppression, feedback, export, webhooks (CF-11 to CF-17) | `pipeline.py`, `webhooks.py` | Decay requires an overdue review and related sources that changed since. Suppression rules are logged, expire, need approval for high-sensitivity sources, and can be undone. Per-source severity thresholds work the same way. "Not a conflict" feeds the benchmark-v2 queue. Exports are CSV and JSON with version ids. Webhooks are HMAC-signed and retried with exponential backoff |
| Suggested resolutions (CF-18) | `resolutions.py` | A drafted decision per conflict type (retire the older side, replace a retired service name, add a scope sentence or precedence line), with a draft sentence and rationale. LLM drafts are checked so they introduce no new numbers. Always labelled as a suggestion; nothing changes until an owner decides, and the decision records which suggestion it used. Redacted when the viewer cannot read a side |
| Code vs docs (Phase 4) | `codecheck.py` | CODEOWNERS, docker-compose and Kubernetes Deployments, and YAML/JSON/TOML/.env config keys become one sentence per fact in a `code` source. Each claim keeps a `path:line` reference. Mismatches are `code_vs_doc` conflicts routed like any other |
| Multilingual (roadmap) | `multilingual.py` | Language detection per document. Non-English sentences are pivoted to English for extraction (glossary offline, LLM translation when configured) while the span stays on the original words. Numbers must survive translation or the claim is dropped |
| Change impact (roadmap) | `pipeline.py` (`impact`) | For a source or entity: the downstream documents that share its entities or link to it, with their open conflicts, and how many recent answers touched it. Unreadable documents are listed as restricted |
| Ingestion | `ingest/` | Parsers for Markdown with front matter, HTML wiki exports, MediaWiki XML, DOCX, PDF (pypdf) and JSON incident reports. Folder, SQL-view and web connectors; a file without a declared owner is skipped (CF-07). Content-addressed snapshots on disk or S3. A background worker measures time from arrival to comparison against the 30-minute freshness target |
| Extraction with an LLM | `extract.py` (`LLMExtractor`, `HybridExtractor`) | Structured output per section; every quote must be found verbatim in the section (after whitespace normalisation) or it is rejected; one retry with the error as feedback; failures are logged per source and feed the extraction-failure alert |
| Failure loop and labelling | `failures.py`, `benchmark/v2.py` | Report a bad answer or conflict with its trace; a heuristic proposes the root cause (extraction, canonicalization, retrieval, reranking, judge, routing, generation); the case becomes an anonymised benchmark item. One in five feedback labels is double-labelled by two other people; agreement is reported as Cohen's kappa. See `docs/labelling-guidelines.md` |
| Operations | `ops.py`, `deploy/alerts.yml` | Extraction failure rate per source (alert above 2%), unrouted conflicts (alert after 24 hours), benchmark regression against the last release, judge disagreement, median time to decision, suppressed share, freshness, LLM spend. Exported as Prometheus gauges at scrape time and shown in the Operations view |

**Release gates and regression policy.** Every gate in the PRD metrics table runs in `provenance eval`, plus a red-team gate, and the command exits non-zero when any gate fails. With `--baseline`, a gate that moves the wrong way by more than 2 points against the last release, or a labelled conflict that is newly missed, also fails the run. `--known-failures` accepts named exceptions, each with an owner and an expiry date; an expired exception fails the build. `provenance compare --max-drop 0.01` is the PRD's acceptance rule for a quantized self-hosted model. `tests/test_benchmark.py` runs the gates for both splits, and the CI workflow runs them plus the production retrieval table on every push, so a regression blocks a merge.

## Platform layer (EKIP)

`provenance/platform/` holds the shared enterprise platform the PRD builds on.

| Component | Module | What it does |
| --- | --- | --- |
| LLM clients | `llm.py`, `openai_compat.py` | LangChain `ChatAnthropic` or `ChatAnthropicVertex`, or a minimal client for self-hosted OpenAI-compatible servers. Circuit breaker per model, retries with exponential backoff and jitter, streaming. Structured output uses `method="json_schema"`. On Anthropic providers the system prompt is sent as a content block with `cache_control`, so fixed instructions are read from the prompt cache. Every call's usage (including cache reads) is priced into `provenance_llm_cost_usd_total{route}` and into a per-answer cost |
| Context packing | `context.py` | Evidence is packed into a token budget in priority order. Cited passages (those backing the answer, and both sides of a conflict) are never truncated; others are dropped or cut at a sentence boundary. Counting is approximate offline (4 characters per token, labelled as such); `anthropic_counter` uses the Messages `count_tokens` endpoint |
| LLM judge | `judge.py` (`LLMJudge`) | Sees only the two spans and their metadata. Labels without verbatim citations are discarded; a refusal or error is an abstention, never a conflict |
| Agent | `agent.py` | LangGraph graph: planner, then documents / SQL / web branches in parallel, then synthesize, then verify. The verifier retries once, then falls back to a fixed composition of the evidence, and drops any sentence with a number that is not in the evidence. Conflicts from the documents branch are never blended. `Agent.stream` sends stage events and then the answer sentence by sentence, filtering each sentence (unsupported numbers, PII) before it is sent; when an open conflict is involved the answer is verified whole first, because the conflict rule applies to the whole answer |
| Retrieval | `retrieval.py` | `BGEEncoder` or the hashed stand-in; `NumpyIndex` or `QdrantIndex`, with the access filter applied inside the Qdrant query; `CrossEncoderReranker`, which falls back to the fused order on timeout |
| SQL agent | `sql_agent.py` | Read-only queries over allowlisted views. SQLite is opened `mode=ro` with an authorizer; Postgres runs in a READ ONLY transaction. Text-to-SQL uses the LLM, with template intents as the offline fallback |
| Web agent | `web_agent.py` | Tavily limited to allowlisted domains; results are screened for prompt injection before they reach the model |
| MCP | `mcp_server.py` | FastMCP server with per-tool role checks, plus `MCPToolbox`, a stdio client with a tool allowlist |
| Guardrails | `guardrails.py` | PII scrubbing (emails, SSNs, Luhn-checked card numbers, IBANs, phone numbers) and prompt-injection detection |
| Telemetry | `telemetry.py` | OpenTelemetry spans (in memory, plus OTLP when configured) and Prometheus counters and histograms |

### MCP server

`python -m provenance mcp --user <id>` serves these tools over stdio. Each call is checked against the acting user's roles:

| Tool | Allowed roles |
| --- | --- |
| `ask` | employee, owner, admin, auditor |
| `entity_timeline` | employee, owner, admin, auditor |
| `list_conflicts`, `get_conflict` | owner, admin, auditor (owners see only their own conflicts) |
| `record_decision` | owner |
| `query_warehouse` | admin, ml, owner |

To use it from Claude Code or Claude Desktop, register the command, for example `{"command": "python", "args": ["-m", "provenance", "mcp", "--user", "employee"]}`.

## API

All routes live under `/v1`, matching the PRD API table: conflicts, conflict detail, decisions, entity timeline, owner inbox, aliases, suppression rules, quality metrics, benchmark runs and decision export. Additional routes:

* `/v1/ask`: conflict-aware Q&A over documents.
* `/v1/agent/ask`: the full LangGraph agent (documents, SQL and web), returning the plan, routes, citations, verification result and trace.
* `/v1/platform`: the active store, retrieval stack, LLM, judge, web and SQL settings, and circuit-breaker states.
* `/v1/ask/stream`: server-sent events (stage, sentence, done) from the agent.
* `/v1/answers/{id}/feedback`: thumbs up or down from the person who asked.
* `/v1/conflicts/{id}/suggestion`, `/v1/conflicts/{id}/impact` (owner impact rating 0-3), decisions accept `suggestion_id`.
* `/v1/uploads` (multipart file upload), `/v1/ingestion` (worker tickets and freshness), `/v1/connectors/folder`, `/v1/connectors/repository`.
* `/v1/sources/{id}/threshold`, `/v1/admin/severity-weights` and `/v1/admin/severity-weights/tune`.
* `/v1/impact?source_id=` or `?entity_id=`: change impact.
* `/v1/me/preferences` (daily, weekly or no digest), `/v1/reports/weekly`, `/v1/ops`.
* `/v1/failures`, `/v1/failures/{id}/case`, `/v1/failures/{id}/status`, `/v1/feedback/agreement`, `/v1/benchmarks/v2`.
* `/metrics`: Prometheus metrics.
* `/documents`, `/sources`, `/decay`, `/feedback`, `/digests/run`, `/events` and `/webhooks`.

Interactive docs are at `/docs`.

Auth: with `PROVENANCE_AUTH=proxy`, a sign-in proxy supplies the verified email (see Private deployment). Locally and in the demo, `Authorization: Bearer <user-id>` selects a user from the directory. It is a development stand-in that lets anyone be anyone. `GET /v1/auth` tells the UI which mode is on.

Concurrency: read endpoints share a readers-writer lock, and endpoints that change state hold it exclusively. Questions run in parallel; ingestion and decisions wait for running reads and block new ones.

Tracing: OpenTelemetry over OTLP, with Arize Phoenix as the recommended LLM-trace viewer (`docs/decisions/0001-tracing.md`).

## Known limits and next steps

* **Extraction on real writing** is the main gap (see Results). The next step is to run the LLM extractor (`PROVENANCE_EXTRACTOR=hybrid`) on the hand-written set with a real model, and to measure its accuracy and cost per document. The rules should be improved against a separate development set, never against `handwritten-v1`.
* **One process owns the data.** The engine keeps its working state in memory and uses the database for persistence and restore, so it scales up, not out, and restart time grows with the corpus. Running several replicas would need the claims, conflicts and blocks moved into indexed tables and queried in place. That is a large refactor and is not started.
* **Per-process limits.** Rate limits and the upload sandbox apply per server process. On Windows the sandbox has a timeout but no memory cap.

* **The offline lexical canonicalizer misses pure synonyms** such as "training budget" vs "learning and development budget". These land in the pending-review queue, and Q&A widens its conflict check to pending entities so that a split entity can never hide a conflict. `PROVENANCE_CANONICALIZATION=embeddings+llm` adds embedding similarity and an LLM tie-break for the ambiguous band; it is tested with a scripted model only, and its effect on the canonicalization gate has not been measured with a real one.
* **Offline translation is a glossary.** Without an LLM, non-English documents are pivoted with a small Spanish, French and German glossary of function words, units, regions and environments. Values, scopes and spans come through, but subject phrases ("ciclo de renovación de portátiles") stay untranslated and land in the entity review queue, so an alias or the LLM translator is needed before they conflict with English documents. There is no multilingual benchmark; the tests cover both paths on small fixtures.
* **Severity tuning is in-sample.** The proposed weights come from the same labels the NDCG gate uses, so the harness reports them and never applies them; in a pilot, tune on owners' impact ratings and check on the benchmark.
* **Qdrant version skew.** The pinned server is v1.13.2 and the installed client is newer, so the client prints a compatibility warning. All Qdrant tests pass; upgrade the server image when convenient.
* **Restore on boot** rebuilds working state from the database (claims, entities, blocks, conflicts, decisions, feedback, answers, failures, weights). The retrieval index is rebuilt from the restored claims at start.
