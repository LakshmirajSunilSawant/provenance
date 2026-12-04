"""Runtime configuration (environment variables).

Every external dependency has an offline default so the system and its test
suite run without accounts; setting the variable switches to the real service.

| Variable                    | Default        | Real service                                  |
| --------------------------- | -------------- | --------------------------------------------- |
| PROVENANCE_DB               | :memory:       | sqlite path or postgresql://...               |
| PROVENANCE_VECTORS          | numpy          | qdrant (QDRANT_URL or QDRANT_PATH or :memory:) |
| PROVENANCE_EMBEDDINGS       | hashed         | bge  (BAAI/bge-small-en-v1.5)                 |
| PROVENANCE_RERANKER         | lexical        | cross-encoder (ms-marco-MiniLM-L-6-v2)        |
| PROVENANCE_LLM              | none           | anthropic | vertex                            |
| TAVILY_API_KEY              | unset          | Tavily web research                           |
| OTEL_EXPORTER_OTLP_ENDPOINT | unset          | OTLP collector (Jaeger, Tempo, Phoenix...)    |
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def load_env_file(path: str = ".env") -> list[str]:
    """Read KEY=VALUE lines from a local, gitignored .env into the environment.

    Variables already set win, so a shell or deployment can override the file.
    PROVENANCE_NO_DOTENV=1 turns this off (the test suite sets it, so tests never
    pick up real credentials). Returns the names it set."""
    if os.environ.get("PROVENANCE_NO_DOTENV") == "1" or not os.path.isfile(path):
        return []
    set_ = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
                set_.append(key)
    return set_


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    db: str = field(default_factory=lambda: _env("PROVENANCE_DB", ":memory:"))
    vectors: str = field(default_factory=lambda: _env("PROVENANCE_VECTORS", "numpy"))
    qdrant_url: str = field(default_factory=lambda: _env("QDRANT_URL"))
    qdrant_path: str = field(default_factory=lambda: _env("QDRANT_PATH", ":memory:"))
    embeddings: str = field(default_factory=lambda: _env("PROVENANCE_EMBEDDINGS", "hashed"))
    embedding_model: str = field(default_factory=lambda: _env("PROVENANCE_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"))
    reranker: str = field(default_factory=lambda: _env("PROVENANCE_RERANKER", "lexical"))
    reranker_model: str = field(default_factory=lambda: _env("PROVENANCE_RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"))
    rerank_timeout_s: float = field(default_factory=lambda: float(_env("PROVENANCE_RERANK_TIMEOUT", "0.4")))
    llm: str = field(default_factory=lambda: _env("PROVENANCE_LLM", "none"))
    generation_model: str = field(default_factory=lambda: _env("PROVENANCE_GENERATION_MODEL", "claude-opus-5-5"))
    judge_model: str = field(default_factory=lambda: _env("PROVENANCE_JUDGE_MODEL", "claude-haiku-5-5"))
    gcp_project: str = field(default_factory=lambda: _env("GOOGLE_CLOUD_PROJECT"))
    gcp_region: str = field(default_factory=lambda: _env("GOOGLE_CLOUD_REGION", "global"))
    tavily_key: str = field(default_factory=lambda: _env("TAVILY_API_KEY"))
    web_allowlist: list[str] = field(default_factory=lambda: [d for d in _env(
        "PROVENANCE_WEB_ALLOWLIST", "irs.gov,gsa.gov,nist.gov,europa.eu,gov.uk").split(",") if d])
    warehouse: str = field(default_factory=lambda: _env("PROVENANCE_WAREHOUSE", ""))
    mcp_servers: str = field(default_factory=lambda: _env("PROVENANCE_MCP_SERVERS", ""))
    openai_base_url: str = field(default_factory=lambda: _env("PROVENANCE_OPENAI_BASE_URL"))
    openai_api_key: str = field(default_factory=lambda: _env("PROVENANCE_OPENAI_API_KEY"))
    extractor: str = field(default_factory=lambda: _env("PROVENANCE_EXTRACTOR", "rules"))
    snapshots: str = field(default_factory=lambda: _env("PROVENANCE_SNAPSHOTS", ""))
    context_budget: int = field(default_factory=lambda: int(_env("PROVENANCE_CONTEXT_TOKENS", "6000")))
    restore: bool = field(default_factory=lambda: _env("PROVENANCE_RESTORE", "1") != "0")
    canonicalization: str = field(default_factory=lambda: _env("PROVENANCE_CANONICALIZATION", "lexical"))

    @property
    def llm_enabled(self) -> bool:
        return self.llm in ("anthropic", "vertex", "openai-compatible")


def settings() -> Settings:
    return Settings()
