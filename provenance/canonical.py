"""Entity canonicalisation (CF-02).

Resolution order, as in the PRD: alias table, then similarity above a
threshold, then a tie-break judge for the ambiguous band. Unresolved subjects
become new entities in a review queue. Similarity is IDF-weighted over stemmed
tokens so that discriminating words ("international" vs "domestic") dominate
shared filler ("travel", "allowance").

Two optional upgrades (EKIP canonicalisation with embeddings and an LLM
tie-break):
  * `embedder`: a callable that maps texts to unit vectors (the BGE encoder).
    In the ambiguous band the lexical score is blended with the cosine
    similarity of mention and alias (0.7 lexical, 0.3 semantic), so synonyms
    the table does not list can still clear the bar.
  * `tie_breaker`: an LLM (ResilientLLM). When the ambiguous band is still
    undecided (small margin or containment fails), the model picks one of the
    top three candidates or "none". Its answer must name a listed candidate;
    anything else is treated as "none", and so is any provider error.
Both are off by default; offline the rule-based containment judge decides.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from .models import Entity

_STOP = {
    "the", "a", "an", "for", "of", "in", "on", "to", "and", "is", "are", "all", "our", "per",
    "by", "with", "at", "be", "from",
}
_SUFFIXES = ("ations", "ation", "ments", "ment", "ated", "ating", "ing", "ies", "ed", "es", "s")
_SYNONYMS = {
    "per diem": "allowance", "diem": "allowance", "cap": "limit", "maximum": "limit", "max": "limit",
    "ceiling": "limit", "vacation": "pto", "leave": "leave", "replacement": "refresh", "replac": "refresh",
    "interval": "cycle", "period": "cycle", "frequency": "cycle", "window": "cycle", "overseas": "international",
    "lodging": "hotel", "accommodation": "hotel", "entitlement": "allowance", "budget": "budget",
    "rotat": "rotation", "plan": "tier", "cost": "price", "fee": "price", "pricing": "price",
}


def stem(tok: str) -> str:
    t = tok.lower()
    if t in _SYNONYMS:
        return _SYNONYMS[t]
    for suf in _SUFFIXES:
        if len(t) > len(suf) + 3 and t.endswith(suf):
            t = t[: -len(suf)]
            break
    return _SYNONYMS.get(t, t)


def tokens(text: str) -> list[str]:
    t = text.lower().replace("per diem", "allowance")
    words = re.findall(r"[a-z0-9]+", t)
    return [stem(w) for w in words if w not in _STOP]


def trigrams(text: str) -> set[str]:
    t = f"  {re.sub(r'[^a-z0-9]+', ' ', text.lower()).strip()}  "
    return {t[i:i + 3] for i in range(len(t) - 2)}


@dataclass
class Resolution:
    entity_id: str
    score: float
    method: str       # alias | similarity | judge | new


class EntityResolver:
    ACCEPT = 0.62
    AMBIGUOUS = 0.42
    MARGIN = 0.12

    def __init__(self, entities: list[Entity], dims: dict[str, str] | None = None, embedder=None, tie_breaker=None):
        self.entities: dict[str, Entity] = {e.id: e for e in entities}
        self.dims = dims or {}   # entity_id -> expected predicate (optional constraint)
        self.embedder = embedder
        self.tie_breaker = tie_breaker
        self._vec_cache: dict[str, object] = {}
        self.tie_break_calls = 0
        self._rebuild()

    def _rebuild(self) -> None:
        self.alias_index: dict[str, str] = {}
        df: Counter[str] = Counter()
        self._alias_tokens: list[tuple[str, str, set[str], set[str]]] = []
        for e in self.entities.values():
            for a in {e.canonical_name, *e.aliases}:
                self.alias_index[self._key(a)] = e.id
                toks = set(tokens(a))
                self._alias_tokens.append((e.id, a, toks, trigrams(a)))
                df.update(toks)
        n = max(1, len(self._alias_tokens))
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self._default_idf = math.log(1 + n)
        vals = sorted(self.idf.values())
        self._unseen_idf = vals[len(vals) // 2] if vals else 1.0
        # tokens of approved entities only: pending ones carry no evidence yet
        self._known = {t for e in self.entities.values() if e.review_state == "approved"
                       for a in {e.canonical_name, *e.aliases} for t in tokens(a)}

    @staticmethod
    def _key(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

    def add_entity(self, e: Entity) -> None:
        self.entities[e.id] = e
        self._rebuild()

    def add_alias(self, entity_id: str, alias: str) -> None:
        e = self.entities[entity_id]
        if alias not in e.aliases:
            e.aliases.append(alias)
            self._rebuild()

    def similarity(self, mention: str, alias_toks: set[str], alias_tri: set[str]) -> float:
        mt = set(tokens(mention))
        if not mt or not alias_toks:
            return 0.0
        w = lambda ts: sum(self.idf.get(t, self._unseen_idf) for t in ts)
        inter = w(mt & alias_toks)
        jac = inter / w(mt | alias_toks)
        cover = inter / w(mt)          # how much of the mention the alias explains
        mtri = trigrams(mention)
        tri = len(mtri & alias_tri) / max(1, len(mtri | alias_tri))
        score = 0.4 * jac + 0.4 * cover + 0.2 * tri
        # Substitution penalty: the mention and the alias each carry a known,
        # discriminating token the other lacks ("Beacon" vs "Cobalt",
        # "domestic" vs "international"). That is a different entity.
        only_m = {t for t in mt - alias_toks if t in self._known}
        only_a = {t for t in alias_toks - mt if t in self._known}
        if only_m and only_a:
            score *= 0.6
        return score

    def resolve(self, mention: str, predicate: str | None = None) -> Resolution:
        key = self._key(mention)
        if key in self.alias_index:
            eid = self.alias_index[key]
            if not predicate or self._dim_ok(eid, predicate):
                return Resolution(eid, 1.0, "alias")
        best: dict[str, float] = {}
        for eid, _alias, toks, tri in self._alias_tokens:
            if predicate and not self._dim_ok(eid, predicate):
                continue
            s = self.similarity(mention, toks, tri)
            if s > best.get(eid, 0.0):
                best[eid] = s
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        if ranked and ranked[0][1] >= self.ACCEPT:
            return Resolution(ranked[0][0], ranked[0][1], "similarity")
        if self.embedder is not None and ranked and ranked[0][1] >= self.AMBIGUOUS - 0.1:
            ranked = self._blend(mention, ranked[:5]) + ranked[5:]
            if ranked[0][1] >= self.ACCEPT:
                return Resolution(ranked[0][0], ranked[0][1], "embedding")
        if ranked and ranked[0][1] >= self.AMBIGUOUS:
            second = ranked[1][1] if len(ranked) > 1 else 0.0
            if ranked[0][1] - second >= self.MARGIN and self._containment(mention, ranked[0][0]):
                return Resolution(ranked[0][0], ranked[0][1], "judge")
            if self.tie_breaker is not None:
                eid = self._llm_tie_break(mention, [e for e, sc in ranked[:3] if sc >= self.AMBIGUOUS])
                if eid:
                    return Resolution(eid, ranked[0][1], "llm")
        return Resolution("", ranked[0][1] if ranked else 0.0, "new")

    def _vec(self, text: str):
        if text not in self._vec_cache:
            self._vec_cache[text] = self.embedder([text])[0]
        return self._vec_cache[text]

    def _blend(self, mention: str, ranked: list[tuple[str, float]]) -> list[tuple[str, float]]:
        import numpy as np
        m = self._vec(mention)
        out = []
        for eid, lex in ranked:
            e = self.entities[eid]
            cos = max(float(np.dot(m, self._vec(a))) for a in {e.canonical_name, *e.aliases})
            out.append((eid, 0.7 * lex + 0.3 * max(0.0, cos)))
        return sorted(out, key=lambda kv: -kv[1])

    def _llm_tie_break(self, mention: str, cands: list[str]) -> str:
        if not cands:
            return ""
        from pydantic import BaseModel

        class Pick(BaseModel):
            choice: str
            reason: str = ""

        names = {self.entities[c].canonical_name: c for c in cands}
        self.tie_break_calls += 1
        try:
            out = self.tie_breaker.structured(Pick, [
                ("system", "Decide whether a phrase from a company document refers to one of the listed entities. "
                           "Answer with the exact entity name, or none if it refers to something else. Different scope "
                           "words (domestic vs international, one product vs another) mean different entities."),
                ("human", f"Phrase: {mention}\nEntities: " + "; ".join(names))])
        except Exception:     # provider errors leave the mention unresolved (review queue), never guessed
            return ""
        return names.get(out.choice.strip(), "")

    def candidates(self, mention: str, min_score: float | None = None) -> list[tuple[str, float]]:
        """All entities a mention may refer to (used by Q&A so that a split
        entity awaiting review can never hide an open conflict)."""
        floor = self.AMBIGUOUS if min_score is None else min_score
        best: dict[str, float] = {}
        key = self._key(mention)
        if key in self.alias_index:
            best[self.alias_index[key]] = 1.0
        for eid, _a, toks, tri in self._alias_tokens:
            s = self.similarity(mention, toks, tri)
            if s >= floor and s > best.get(eid, 0.0):
                best[eid] = s
        return sorted(best.items(), key=lambda kv: -kv[1])

    def _containment(self, mention: str, eid: str) -> bool:
        """Tie-break judge for the ambiguous band.

        Accept when every *known* discriminating token of the mention appears in
        one of the entity's aliases. Tokens the alias table has never seen carry
        no evidence either way, so they do not block the match; a known rare
        token that belongs to another entity (e.g. 'domestic') does.
        """
        e = self.entities[eid]
        alias_toks = set().union(*(set(tokens(a)) for a in {e.canonical_name, *e.aliases}))
        known_rare = [t for t in tokens(mention) if t in self.idf and self.idf[t] > self._unseen_idf]
        return all(t in alias_toks for t in known_rare)

    def _dim_ok(self, eid: str, predicate: str) -> bool:
        want = self.dims.get(eid)
        if not want:
            return True
        if predicate in ("owner", "status", "reference"):
            return want == "service"
        return want == predicate
