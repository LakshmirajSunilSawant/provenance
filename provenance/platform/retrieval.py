"""Retrieval components: encoders, vector indexes and rerankers.

* `BGEEncoder`: BAAI/bge-small-en-v1.5 via sentence-transformers, batched at
  64, with the BGE query instruction. `HashedEncoder` is the offline fallback.
* `QdrantIndex`: Qdrant collection with access groups in the payload, so the
  access filter runs inside the vector search. Works against a server
  (QDRANT_URL), an on-disk path, or in-process ':memory:' mode.
* `CrossEncoderReranker`: ms-marco cross-encoder with a concurrency cap and a
  timeout; on timeout the fused order is used and the result is flagged.
"""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from .config import Settings
from .telemetry import span

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Encoder(Protocol):
    name: str
    dim: int

    def fit(self, docs: list[str]) -> None: ...
    def encode(self, texts: list[str]) -> np.ndarray: ...
    def encode_query(self, text: str) -> np.ndarray: ...


class HashedEncoder:
    """Offline stand-in: hashed unigram/bigram/char-trigram TF-IDF."""

    def __init__(self, dim: int = 4096):
        from ..qa import DenseEncoder
        self._inner = DenseEncoder(dim)
        self.dim = dim
        self.name = f"hashed-tfidf-{dim}"

    def fit(self, docs: list[str]) -> None:
        self._inner.fit(docs)

    def encode(self, texts: list[str]) -> np.ndarray:
        return self._inner.encode(texts)

    def encode_query(self, text: str) -> np.ndarray:
        return self._inner.encode([text])[0]


_MODELS: dict[str, object] = {}
_MODEL_LOCK = threading.Lock()


def _load(kind: str, name: str):
    with _MODEL_LOCK:
        key = f"{kind}:{name}"
        if key not in _MODELS:
            from sentence_transformers import CrossEncoder, SentenceTransformer
            _MODELS[key] = SentenceTransformer(name) if kind == "bi" else CrossEncoder(name)
        return _MODELS[key]


class BGEEncoder:
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", batch_size: int = 64):
        self.model = _load("bi", model)
        get_dim = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dim = int(get_dim())
        self.batch_size = batch_size
        self.name = model
        self._cache: dict[str, np.ndarray] = {}

    def fit(self, docs: list[str]) -> None:  # pretrained: nothing to fit
        return None

    def encode(self, texts: list[str]) -> np.ndarray:
        missing = [t for t in dict.fromkeys(texts) if t not in self._cache]
        if missing:
            with span("embed.batch", model=self.name, n=len(missing)):
                vecs = self.model.encode(missing, batch_size=self.batch_size, normalize_embeddings=True,
                                         show_progress_bar=False, convert_to_numpy=True)
            for t, v in zip(missing, vecs):
                self._cache[t] = v.astype(np.float32)
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack([self._cache[t] for t in texts])

    def encode_query(self, text: str) -> np.ndarray:
        return self.encode([BGE_QUERY_PREFIX + text])[0]


def make_encoder(s: Settings) -> Encoder:
    return BGEEncoder(s.embedding_model) if s.embeddings == "bge" else HashedEncoder()


# --------------------------------------------------------------------- indexes
@dataclass
class Hit:
    index: int
    score: float


class VectorIndex(Protocol):
    name: str

    def rebuild(self, vectors: np.ndarray, groups: list[list[str]], owners: list[list[str]]) -> None: ...
    def search(self, query: np.ndarray, k: int, groups: list[str] | None, user_id: str | None) -> list[Hit]: ...


class NumpyIndex:
    name = "numpy"

    def rebuild(self, vectors, groups, owners):
        self.m, self.groups, self.owners = vectors, [set(g) for g in groups], [set(o) for o in owners]

    def search(self, query, k, groups=None, user_id=None):
        if self.m.shape[0] == 0:
            return []
        sims = self.m @ query
        order = np.argsort(-sims)
        out = []
        g = set(groups or [])
        for i in order:
            i = int(i)
            if groups is not None and not (self.groups[i] & g) and user_id not in self.owners[i]:
                continue
            out.append(Hit(i, float(sims[i])))
            if len(out) >= k:
                break
        return out


class QdrantIndex:
    """Qdrant with payload-level access filtering."""

    def __init__(self, s: Settings, collection: str | None = None):
        from qdrant_client import QdrantClient
        self.client = QdrantClient(url=s.qdrant_url) if s.qdrant_url else QdrantClient(location=s.qdrant_path or ":memory:")
        self.collection = collection or f"provenance_{uuid.uuid4().hex[:8]}"
        self.name = f"qdrant:{'server' if s.qdrant_url else s.qdrant_path}"

    def rebuild(self, vectors, groups, owners):
        from qdrant_client import models as qm
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(self.collection, vectors_config=qm.VectorParams(size=int(vectors.shape[1]),
                                                                                       distance=qm.Distance.COSINE))
        self.client.create_payload_index(self.collection, "groups", qm.PayloadSchemaType.KEYWORD)
        self.client.create_payload_index(self.collection, "owners", qm.PayloadSchemaType.KEYWORD)
        points = [qm.PointStruct(id=i, vector=vectors[i].tolist(), payload={"groups": groups[i], "owners": owners[i]})
                  for i in range(vectors.shape[0])]
        for j in range(0, len(points), 512):
            self.client.upsert(self.collection, points[j:j + 512], wait=True)

    def search(self, query, k, groups=None, user_id=None):
        from qdrant_client import models as qm
        flt = None
        if groups is not None:
            should = [qm.FieldCondition(key="groups", match=qm.MatchAny(any=list(groups) or ["__none__"]))]
            if user_id:
                should.append(qm.FieldCondition(key="owners", match=qm.MatchValue(value=user_id)))
            flt = qm.Filter(should=should)
        res = self.client.query_points(self.collection, query=query.tolist(), limit=k, query_filter=flt, with_payload=False)
        return [Hit(int(p.id), float(p.score)) for p in res.points]


def make_index(s: Settings) -> VectorIndex:
    return QdrantIndex(s) if s.vectors == "qdrant" else NumpyIndex()


# --------------------------------------------------------------------- rerankers
class CrossEncoderReranker:
    """Self-hosted cross-encoder with a concurrency cap and a timeout."""

    def __init__(self, model: str, timeout_s: float = 0.4, max_concurrency: int = 2):
        self.model = _load("cross", model)
        self.name = model
        self.timeout_s = timeout_s
        self.sem = threading.BoundedSemaphore(max_concurrency)
        self.pool = ThreadPoolExecutor(max_workers=max_concurrency)
        self.timeouts = 0

    def rerank(self, query: str, texts: list[str]) -> tuple[list[int], bool]:
        """Returns (order, ok). ok=False means timeout/overload: fused order kept."""
        if not texts:
            return [], True
        if not self.sem.acquire(timeout=self.timeout_s):
            self.timeouts += 1
            return list(range(len(texts))), False
        try:
            fut = self.pool.submit(self.model.predict, [(query, t) for t in texts], show_progress_bar=False)
            scores = fut.result(timeout=self.timeout_s)
        except FutureTimeout:
            self.timeouts += 1
            return list(range(len(texts))), False
        finally:
            self.sem.release()
        return [int(i) for i in np.argsort(-np.asarray(scores))], True
