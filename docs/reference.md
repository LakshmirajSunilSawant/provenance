# Reference

Commands, configuration, API, MCP tools and the module map. The [README](../README.md) has the overview.

## Commands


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


## Configuration

Settings come from environment variables (`provenance/platform/config.py`). Unset means the offline default. The CLI also reads a `.env` file in the working directory, which git ignores; variables already set in the shell win. Keep API keys there, never in tracked files.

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
| `PROVENANCE_LLM=openai-compatible` | | Any server that speaks the OpenAI chat API: OpenRouter, DeepSeek, OpenAI, Groq, or a self-hosted vLLM/TGI. Set `PROVENANCE_OPENAI_BASE_URL`, `PROVENANCE_OPENAI_API_KEY` and the two model names |
| `PROVENANCE_OPENAI_JSON_MODE` | `json_schema` | `json_object` for providers that only guarantee valid JSON (DeepSeek); the schema then goes into the prompt |
| `PROVENANCE_EXTRACT_BATCH_CHARS` | `0` (one request per section) | Send neighbouring sections together, up to this many characters per request. Useful on rate-limited free tiers |
| `PROVENANCE_NO_DOTENV` | unset | `1` stops the CLI from reading `.env` (the test suite sets it) |
| `PROVENANCE_PRICES` | built-in table | JSON `{"model": [input, output, cache_read, cache_write]}` in USD per million tokens, for the cost metric |
| `PROVENANCE_CONTEXT_TOKENS` | `6000` | Token budget for agent evidence; cited passages are never truncated |
| `PROVENANCE_SNAPSHOTS` | unset | Directory or `s3://bucket/prefix` (with `PROVENANCE_S3_ENDPOINT` for MinIO, SeaweedFS or another S3-compatible store) for content-addressed source snapshots |
| `PROVENANCE_BASELINE` | `reports/baseline.json` | Release baseline the operations view compares the latest run against |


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
