# Provenance API + UI
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models TRANSFORMERS_CACHE=/models

WORKDIR /app

# CPU-only torch keeps the image small; BGE and the cross-encoder run on CPU.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.9.1

COPY pyproject.toml README.md ./
COPY provenance ./provenance
RUN pip install ".[platform,ingest]"

# Bake the embedding and reranker models into the image (no download at start).
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('BAAI/bge-small-en-v1.5'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"

RUN useradd --create-home --uid 10001 app && mkdir -p /app/data && chown -R app /app /models
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=120s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["python", "-m", "provenance", "serve", "--host", "0.0.0.0", "--port", "8000"]
