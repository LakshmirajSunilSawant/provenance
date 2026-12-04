"""Conflict-aware question answering (CF-09) on top of hybrid retrieval.

Retrieval: BM25 + dense vectors, fused with Reciprocal Rank Fusion, then
reranked. The dense encoder is a hashed TF-IDF stand-in for BGE so the system
runs offline; `DenseEncoder` is the seam where BGE + Qdrant plug in.

Answering: before composing, the layer checks whether the retrieved claims
have open conflicts. If one does, the answer states that sources disagree in
its first sentence, shows every value the user may see with citations and
owners, and links the conflict. The verifier rejects any answer that asserts
one value while an open conflict exists; that is the answer-safety gate.
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

from .access import access_key, can_read
from .canonical import stem, tokens
from .models import Claim, User
from .platform import telemetry as tm



def _tok(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1]


@dataclass
class Passage:
    id: str
    source_id: str
    version_id: str
    section: str
    text: str
    start: int
    end: int


class DenseEncoder:
    """Hashed unigram+bigram+char-trigram TF-IDF, L2-normalised (BGE stand-in)."""

    def __init__(self, dim: int = 4096):
        self.dim = dim
        self.idf: dict[int, float] = {}

    def _feats(self, text: str) -> Counter:
        toks = _tok(text)
        feats = Counter(toks)
        feats.update(f"{a}_{b}" for a, b in zip(toks, toks[1:]))
        t = re.sub(r"\s+", " ", text.lower())
        feats.update(f"#{t[i:i + 3]}" for i in range(len(t) - 2))
        return feats

    def _h(self, f: str) -> int:
        return int(hashlib.md5(f.encode()).hexdigest()[:8], 16) % self.dim

    def fit(self, docs: list[str]) -> None:
        df: Counter = Counter()
        for d in docs:
            df.update({self._h(f) for f in self._feats(d)})
        n = max(1, len(docs))
        self.idf = {k: math.log((1 + n) / (1 + v)) + 1 for k, v in df.items()}

    def encode(self, texts: list[str]) -> np.ndarray:
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for f, c in self._feats(t).items():
                h = self._h(f)
                m[i, h] += (1 + math.log(c)) * self.idf.get(h, 1.0)
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        return m / np.maximum(norms, 1e-9)


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [_tok(d) for d in docs]
        self.tf = [Counter(d) for d in self.docs]
        self.avg = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        df: Counter = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.postings: dict[str, list[int]] = defaultdict(list)
        for i, d in enumerate(self.tf):
            for t in d:
                self.postings[t].append(i)

    def scores(self, query: str) -> dict[int, float]:
        out: dict[int, float] = defaultdict(float)
        for t in set(_tok(query)):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i in self.postings[t]:
                f = self.tf[i][t]
                dl = len(self.docs[i])
                out[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avg))
        return out


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    score: dict[int, float] = defaultdict(float)
    for r in rankings:
        for rank, i in enumerate(r):
            score[i] += 1.0 / (k + rank + 1)
    return sorted(score, key=lambda i: -score[i])


class Retriever:
    """Hybrid retrieval: dense (encoder + vector index) and BM25, fused with RRF, then reranked.

    Components come from settings: BGE + Qdrant + cross-encoder in production,
    hashed TF-IDF + numpy + lexical reranker offline. Retrieval results are
    cached by normalised query and access-group hash, so users with identical
    permissions share work and nobody sees another group's entries.
    """

    def __init__(self, engine, dense_dim: int = 4096, settings=None, encoder=None, index=None, reranker=None):
        from .platform.config import settings as load_settings
        from .platform.retrieval import CrossEncoderReranker, HashedEncoder, make_encoder, make_index
        self.engine = engine
        self.settings = settings or load_settings()
        self.encoder = encoder or (make_encoder(self.settings) if self.settings.embeddings == "bge" else HashedEncoder(dense_dim))
        self.index = index or make_index(self.settings)
        self.cross = reranker
        if self.cross is None and self.settings.reranker == "cross-encoder":
            self.cross = CrossEncoderReranker(self.settings.reranker_model, self.settings.rerank_timeout_s)
        self.passages: list[Passage] = []
        self.cache: dict[str, list[int]] = {}
        self.last_rerank_ok = True
        self.build()

    @property
    def description(self) -> dict:
        return {"encoder": self.encoder.name, "index": self.index.name,
                "reranker": self.cross.name if self.cross else "lexical"}

    def build(self) -> None:
        from .platform.telemetry import span
        self.passages = []
        for v in self.engine.versions.values():
            if v.status != "active":
                continue
            title = self.engine.sources[v.source_id].title
            for s in v.sections:
                if s.retired or s.heading in ("Document control", "Preamble"):
                    continue
                body = v.content[s.start:s.end].strip()
                if len(body) < 20:
                    continue
                self.passages.append(Passage(f"{v.id}#{s.start}", v.source_id, v.id, s.heading, f"{title}. {body}", s.start, s.end))
        texts = [p.text for p in self.passages]
        with span("retrieval.build", passages=len(texts), encoder=self.encoder.name, index=self.index.name):
            self.bm25 = BM25(texts)
            self.encoder.fit(texts)
            dim = getattr(self.encoder, "dim", 4096)
            matrix = self.encoder.encode(texts) if texts else np.zeros((0, dim), dtype=np.float32)
            srcs = [self.engine.sources[p.source_id] for p in self.passages]
            if texts:
                self.index.rebuild(matrix, [s.access_groups for s in srcs], [s.owner_ids for s in srcs])
            self.matrix = matrix
        self.cache.clear()

    def search(self, query: str, user: User | None = None, k: int = 10, mode: str = "hybrid_rerank") -> list[Passage]:
        from .platform.telemetry import span
        akey = access_key(user, self.engine.sources.values()) if user else "*"
        ckey = hashlib.sha1(f"{mode}|{k}|{' '.join(_tok(query))}|{akey}".encode()).hexdigest()
        if ckey in self.cache:
            return [self.passages[i] for i in self.cache[ckey]]
        if not self.passages:
            return []
        with span("retrieval.search", mode=mode, k=k):
            allowed = None
            if user:
                allowed = {i for i, p in enumerate(self.passages) if can_read(user, self.engine.sources[p.source_id])}
            depth = 50
            dense_rank: list[int] = []
            bm_rank: list[int] = []
            if mode in ("dense", "hybrid", "hybrid_rerank"):
                q = self.encoder.encode_query(query)
                hits = self.index.search(q, depth, list(user.groups) if user else None, user.id if user else None)
                dense_rank = [h.index for h in hits if allowed is None or h.index in allowed]
            if mode in ("bm25", "hybrid", "hybrid_rerank"):
                sc = self.bm25.scores(query)
                bm_rank = [i for i in sorted(sc, key=lambda i: -sc[i]) if allowed is None or i in allowed][:depth]
            if mode == "dense":
                ranked = dense_rank
            elif mode == "bm25":
                ranked = bm_rank
            else:
                ranked = rrf([dense_rank, bm_rank])
            self.last_rerank_ok = True
            if mode == "hybrid_rerank":
                head = ranked[:30]
                if self.cross is not None:
                    with span("retrieval.rerank", model=self.cross.name, n=len(head)):
                        order, ok = self.cross.rerank(query, [self.passages[i].text for i in head])
                    self.last_rerank_ok = ok  # on timeout: fused order, flagged lower confidence
                    head = [head[j] for j in order]
                else:
                    head = self.rerank(query, head)
                ranked = head + ranked[30:]
            out = ranked[:k]
        self.cache[ckey] = out
        return [self.passages[i] for i in out]

    def rerank(self, query: str, cand: list[int]) -> list[int]:
        """Cross-encoder stand-in: joint scoring of query/passage pairs.

        Scores exact phrase containment of the question's subject and the share of
        query terms found within a single sentence, which a bi-encoder cannot see.
        """
        subj = subject_of(query).lower()
        qt = set(tokens(subj)) or set(_tok(query))
        scored = []
        for rank, i in enumerate(cand):
            p = self.passages[i]
            best = 0.0
            for sent in re.split(r"(?<=[.!?])\s+|\n", p.text):
                st = set(tokens(sent))
                if qt:
                    best = max(best, len(qt & st) / len(qt))
            phrase = 1.0 if subj and subj in p.text.lower() else 0.0
            scored.append((best + 0.5 * phrase + 0.3 / (1 + rank), i))
        return [i for _, i in sorted(scored, key=lambda x: -x[0])]


def scope_label(scope: dict) -> str:
    return "; ".join(f"{k}={'/'.join(v)}" for k, v in sorted(scope.items())) or "everyone"


def subject_of(question: str) -> str:
    q = question.strip().rstrip("?").strip()
    q = re.sub(r"^(what|which|how long|how much|how many|who|when)\s+(is|are|was|does|do)\s+(the\s+)?", "", q, flags=re.I)
    q = re.sub(r"^which team owns\s+", "", q, flags=re.I)
    q = re.sub(r"^who owns\s+", "", q, flags=re.I)
    q = re.sub(r"^(tell me|what's|whats)\s+(about\s+)?(the\s+)?", "", q, flags=re.I)
    return q.strip()


@dataclass
class Answer:
    question: str
    text: str
    entity_id: str = ""
    entity: str = ""
    related_entities: list[str] = field(default_factory=list)
    conflict: bool = False
    conflict_ids: list[str] = field(default_factory=list)
    values: list[dict] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    passages: list[str] = field(default_factory=list)
    verified: bool = True
    degraded: bool = False
    low_confidence: bool = False
    verifier_notes: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    conflict_check_ms: float = 0.0
    answer_id: str = ""


def verify_answer(text: str, conflict_values: list[str], conflict_ids: list[str]) -> list[str]:
    """Return problems; empty list means the answer is safe to show.

    When an open conflict exists, the first sentence must say the sources
    disagree, every visible conflicting value must appear, and the conflict
    must be linked. Asserting a single value is a blend and is rejected.
    """
    problems = []
    if not conflict_ids:
        return problems
    first = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0].lower()
    if not re.search(r"\b(disagree|conflict|contradict|inconsistent)", first):
        problems.append("first sentence does not state that sources disagree")
    norm = lambda s: re.sub(r"\s+", " ", s.lower())
    for v in conflict_values:
        if v and norm(v) not in norm(text):
            problems.append(f"conflicting value '{v}' missing")
    if not any(cid in text for cid in conflict_ids):
        problems.append("open conflict is not linked")
    return problems


class Answerer:
    def __init__(self, engine, retriever: Retriever | None = None, generator=None, log_answers: bool = True):
        self.engine = engine
        self.retriever = retriever or Retriever(engine)
        self.generator = generator   # optional LLM: callable(question, facts) -> str
        self.log_answers = log_answers

    def ask(self, question: str, user: User, k: int = 10) -> Answer:
        t0 = time.perf_counter()
        eng = self.engine
        passages = self.retriever.search(question, user, k)
        subj = subject_of(question)
        res = eng.resolver.resolve(subj) if subj else None
        entity_id = res.entity_id if res and res.entity_id else ""
        p_versions = {(p.version_id, p.start, p.end) for p in passages}
        in_passages = [c for c in eng.claims.values() if c.active and not c.boilerplate and any(
            c.version_id == v and s <= c.span.start < e for v, s, e in p_versions)]
        if not entity_id and in_passages:
            entity_id = Counter(c.entity_id for c in in_passages).most_common(1)[0][0]
        ans = Answer(question, "", entity_id, eng.entities[entity_id].canonical_name if entity_id in eng.entities else subj,
                     passages=[p.id for p in passages])
        if not entity_id:
            ans.text = "I could not find a documented answer to that question."
            ans.latency_ms = (time.perf_counter() - t0) * 1000
            return ans
        # Entities this question may refer to: the resolved one plus any close
        # candidate of the same kind (e.g. a split entity pending review).
        entity_ids = {entity_id}
        if subj:
            main = eng.entities.get(entity_id)
            kind = main.type if main else ""
            # an unreviewed entity is the likeliest split: widen the net
            floor = 0.3 if main and main.review_state != "approved" else 0.5
            for eid, score in eng.resolver.candidates(subj, floor):
                e = eng.entities.get(eid)
                if e and e.type == kind and (e.review_state != "approved" or score >= 0.75 or floor < 0.5):
                    entity_ids.add(eid)
        ans.related_entities = sorted(entity_ids - {entity_id})
        # access filter happens before the conflict check
        claims = [c for c in eng.claims.values() if c.entity_id in entity_ids and c.active and not c.boilerplate
                  and can_read(user, eng.sources[c.source_id])]
        # Mentions of a service ("references") are not answers about it; keep them only for the conflict check.
        answer_claims = [c for c in claims if c.predicate != "reference"] or claims
        t1 = time.perf_counter()
        ids = {c.id for c in claims}
        conflicts = eng.conflicts_for_claims(ids)
        ans.conflict_check_ms = (time.perf_counter() - t1) * 1000
        ans.text, ans.values, ans.citations, visible_values = self._compose(ans.entity, answer_claims, conflicts, user)
        if not self.retriever.last_rerank_ok:
            ans.verifier_notes.append("reranker timed out: fused retrieval order used (lower confidence)")
            ans.low_confidence = True
        ans.conflict = bool(conflicts)
        ans.conflict_ids = [c.id for c in conflicts]
        if self.generator is not None:
            try:
                draft = self.generator(question, {"entity": ans.entity, "values": ans.values, "conflicts": ans.conflict_ids})
                if not verify_answer(draft, visible_values, ans.conflict_ids):
                    ans.text = draft
                else:
                    ans.verifier_notes.append("generated answer rejected by verifier; using grounded template")
            except Exception:  # generation unavailable: retrieval-only answer, labelled degraded
                ans.degraded = True
                ans.verifier_notes.append("generation unavailable; showing grounded retrieval answer")
        problems = verify_answer(ans.text, visible_values, ans.conflict_ids)
        ans.verified = not problems
        ans.verifier_notes += problems
        with eng.answer_lock:   # answers run concurrently under the shared lock; these two writes need their own
            for c in claims:
                eng.reach[c.id] += 1
        tm.ANSWERS.labels("documents").inc()
        if self.log_answers:
            ans.answer_id = eng.record_answer(question, user.id, sorted(entity_ids), ans.conflict_ids).id
        ans.latency_ms = (time.perf_counter() - t0) * 1000
        return ans

    def _compose(self, entity: str, claims: list[Claim], conflicts, user: User):
        eng = self.engine
        names = {u.id: u.name for u in eng.users.values()}
        cite = lambda c: {"claim_id": c.id, "source_id": c.source_id, "source_title": eng.sources[c.source_id].title,
                          "span": c.span.text, "owner_team": eng.sources[c.source_id].owner_team,
                          "owners": [names.get(o, o) for o in eng.sources[c.source_id].owner_ids]}
        if not claims and not conflicts:
            return f"No documented value for the {entity} is visible to you.", [], [], []
        if conflicts:
            lines, values, cites, visible = [], [], [], []
            seen = set()
            for cf in conflicts:
                for cid in (cf.claim_a, cf.claim_b):
                    if cid in seen:
                        continue
                    seen.add(cid)
                    c = eng.claims[cid]
                    src = eng.sources[c.source_id]
                    if can_read(user, src):
                        raw = c.value.get("raw", "")
                        scope = c.scp.label()
                        lines.append(f"{src.title} ({src.owner_team}) says {raw}" + (f" for {scope}" if scope != "everyone" else ""))
                        values.append({"value": raw, "scope": c.scope, "source_title": src.title, "claim_id": c.id,
                                       "owner_team": src.owner_team})
                        visible.append(raw)
                        cites.append(cite(c))
                    else:
                        lines.append(f"a restricted {src.type} owned by {src.owner_team} states a different value")
            owners = sorted({o for cf in conflicts for o in cf.owners})
            text = (f"Sources disagree about the {entity}, so no single value can be given. " + "; ".join(lines) + ". "
                    f"Open conflict: {', '.join(cf.id for cf in conflicts)}. Owners deciding: "
                    f"{', '.join(names.get(o, o) for o in owners)}.")
            others = [c for c in claims if c.id not in seen]
            if others:
                _t, ov, oc, _v = self._compose(entity, others, [], user)
                scoped = [f"{v['value']} for {scope_label(v['scope'])}" for v in ov]
                text += " Not in dispute: " + "; ".join(scoped) + "."
                values += [dict(v, disputed=False) for v in ov]
                cites += oc
            return text, values, cites, visible
        groups: dict[tuple, list[Claim]] = defaultdict(list)
        for c in claims:
            groups[(c.val.key(), tuple(sorted((k, tuple(v)) for k, v in c.scope.items())))].append(c)
        parts, values, cites = [], [], []
        for (_vk, _sk), cs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            c = cs[0]
            scope = c.scp.label()
            parts.append(f"{c.value.get('raw', '')}" + (f" for {scope}" if scope != "everyone" else "")
                         + f" [{eng.sources[c.source_id].title}]")
            values.append({"value": c.value.get("raw", ""), "scope": c.scope, "sources": len(cs), "claim_id": c.id})
            cites += [cite(x) for x in cs[:3]]
        if len(parts) == 1:
            text = f"The {entity} is {parts[0]}."
        else:
            text = f"The {entity} depends on scope: " + "; ".join(parts) + "."
        return text, values, cites, []
