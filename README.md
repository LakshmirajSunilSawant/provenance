# Provenance

**Find where your company's documents disagree with each other, and get each disagreement to the people who can fix it.**

Company knowledge drifts. The expense policy says meals are capped at $80, the credit-card policy says $100. An old copy of a policy is still on the wiki after the limits changed. A runbook still points at a service that was retired last year. People find these by getting the wrong answer.

Provenance reads the documents, finds statements that contradict each other, and sends each conflict to the owners of both sides with the two passages side by side. Owners decide what is true, and every decision is logged. When someone asks a question whose answer depends on an open conflict, Provenance shows both values and who owns them instead of picking one.

![The owner inbox, listing open conflicts by severity](docs/images/inbox.png)

## What it does

- **Finds conflicts.** It finds different values for the same thing ($80 vs $100 per meal), outdated copies of a page, references to retired services, and rules whose scopes overlap. Each claim keeps the exact words it came from, and anything that can't be traced back to the text is thrown away.
- **Avoids false alarms.** Rules for different regions, the same value written two ways ("$75 per day" and "USD 75 daily"), or a version that says it replaces an older one are not reported as conflicts.
- **Routes to owners.** Both owners are notified. If one of them can't read the other document, they see that a restricted document disagrees, but not its contents.
- **Records decisions.** Five actions: retire one side, update one side, clarify the scope, mark it not a conflict, or defer. The decision log and audit log are append-only and hash-chained, so later edits are detectable.
- **Answers questions safely.** Search over the documents respects access rights, and an answer never blends two conflicting values.
- **Flags stale knowledge.** A page is flagged when its review date has passed and related pages have changed since.

## Quick start

```bash
pip install -e ".[platform,ingest,dev]"   # Python 3.11+
python -m provenance serve                # http://127.0.0.1:8000, loads a 500-document demo corpus
```

Use **Acting as** (top right) to see the app as an owner, an admin, an auditor or an employee.

Run it on your own folder of documents. Each file needs an owner, given in front matter or in a `.provenance.yaml` in the folder:

```bash
python -m provenance ingest ./my-docs --db data/provenance.db
```

Run the full stack (Postgres, Qdrant, Jaeger, Prometheus, Grafana) with `docker compose up --build`. See [docs/deployment.md](docs/deployment.md).

## How it works

```mermaid
flowchart LR
    A[Documents] --> B[Extract claims<br/>with exact quotes]
    B --> C[Match subjects<br/>to entities]
    C --> D[Compare claims<br/>about the same thing]
    D --> E[Check scope:<br/>do both rules apply?]
    E --> F[Score severity,<br/>route to owners]
    F --> G[Inbox, decisions,<br/>audit log]
    B -.-> Q[Q&A that shows<br/>both sides of a conflict]
```

1. **Extract.** Each document is split into sections and turned into claims: subject, value, scope and the exact sentence. Rules handle common sentence shapes. An LLM (optional) reads the rest, and its quotes must match the text word for word.
2. **Canonicalize.** "Laptop refresh cycle" and "refresh cycle for laptops" become one entity. Unclear matches go to a review queue instead of being guessed.
3. **Compare.** Only claims about the same entity are compared. Values are normalised first, so `36 months` equals `3 years` and `$75 per day` equals `USD 75 daily`. Deterministic rules decide most pairs. A judge model, if configured, handles the rest and must cite the text.
4. **Scope.** Two rules that apply to different regions, tiers or teams are not a conflict.
5. **Route and decide.** Severity combines how often the topic is asked about, how sensitive it is, and how far apart the two versions are in age.

The module map is in [docs/reference.md](docs/reference.md#how-it-works).

## Results

Measured detection on documents written by people is **low**. This is the main open problem.

| Test set | What it is | Conflicts found | Precision |
| --- | --- | --- | --- |
| [GitLab handbook](evaluation/gitlab-handbook-dev/README.md) | 10 real pages from GitLab's public handbook, including the 2022 and 2023 versions of two of them; 11 labelled conflicts | 1 of 11 (rules) | 0.50 |
| [Hand-written set](evaluation/README.md) | 14 realistic documents for a fictional company; 18 labelled conflicts | 2 of 18 (rules) | 1.00 |
| Generated benchmark | 500 documents built from templates; 114 planted conflicts | 107 of 114 | 1.00 |

The generated benchmark shows that the pipeline works on the patterns it was built for. Its documents share sentence templates with the rule-based extractor, so its score says little about real writing. On real pages the rules miss most claims: limits inside table cells, bullet points whose subject is in the heading above, numbers written as words. The LLM extractor is meant to close that gap. Its first full run, on a free OpenRouter model, used up the free tier's 50 requests a day partway through, so it still has no measured score.

Full tables, baselines, ablations and retrieval numbers: [docs/results.md](docs/results.md).

## Using an LLM

Everything works offline by default. To use a model, put the settings in a `.env` file in the project folder (git ignores it):

```bash
PROVENANCE_LLM=openai-compatible
PROVENANCE_OPENAI_BASE_URL=https://openrouter.ai/api/v1      # or DeepSeek, OpenAI, Groq, a local vLLM
PROVENANCE_OPENAI_API_KEY=...
PROVENANCE_GENERATION_MODEL=...
PROVENANCE_JUDGE_MODEL=...
```

Anthropic (`PROVENANCE_LLM=anthropic`) and Vertex AI (`PROVENANCE_LLM=vertex`) are supported directly. Then measure the LLM extractor on a test set:

```bash
python -m provenance eval-docs evaluation/gitlab-handbook-dev --extractor hybrid
```

All settings are listed in [docs/reference.md](docs/reference.md#configuration).

## Status

**Works and tested:** the conflict pipeline, owner inbox, decisions with an audit trail, conflict-aware Q&A, access control, stale-knowledge detection, sign-in through an identity-aware proxy, sandboxed uploads, Postgres and Qdrant storage, S3 snapshots. There are 130 tests, and CI runs them against real Postgres and Qdrant on every push.

**Built but not proven on real data:** every LLM path (extractor, judge, agent planner, text-to-SQL, translation, suggested resolutions), web research, the SQL agent, comparing code against docs, multilingual documents and severity tuning. All of these are tested with scripted stand-ins in place of a real model.

**Known limits:**
- Detection on real writing is low (see Results).
- One server process owns a database, so it scales up, not out.
- Synonyms the matcher doesn't know ("training budget" vs "learning and development budget") go to a review queue instead of being matched.

## Documentation

| Page | Contents |
| --- | --- |
| [docs/deployment.md](docs/deployment.md) | Docker Compose, production settings, private deployment with sign-in, working on the UI |
| [docs/reference.md](docs/reference.md) | All commands, configuration, the module map, platform layer, MCP server, API |
| [docs/results.md](docs/results.md) | Every benchmark table and what it does and doesn't show |
| [evaluation/](evaluation/README.md) | The labelled test sets and how to add your own |
| [docs/labelling-guidelines.md](docs/labelling-guidelines.md) | How to label conflicts |

## Tech

Python, FastAPI, React. LangGraph and LangChain for the agent and model clients. Qdrant, PostgreSQL, BGE embeddings and a cross-encoder reranker for retrieval and storage. MCP server, OpenTelemetry, Prometheus, Grafana, Docker Compose.
