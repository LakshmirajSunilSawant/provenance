# Public demo image: synthetic corpus, offline components only.
# No PyTorch, no models, no LLM key: hashed embeddings, BM25 + lexical rerank,
# heuristic judge, SQLite on a volume. About 1 GB RAM.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PROVENANCE_DEMO_MODE=1 PROVENANCE_LLM=none PROVENANCE_DB=/data/provenance.db \
    PROVENANCE_EVAL_ON_START=0 PROVENANCE_EMBEDDINGS=hashed PROVENANCE_VECTORS=numpy PROVENANCE_RERANKER=lexical

WORKDIR /app
COPY pyproject.toml README.md ./
COPY provenance ./provenance
RUN pip install ".[ingest]"

RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown -R app /app /data
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=120s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["python", "-m", "provenance", "serve", "--host", "0.0.0.0", "--port", "8000"]
