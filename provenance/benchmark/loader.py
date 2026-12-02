"""Load a BenchmarkCase into an Engine (used by eval, demo and the API)."""
from __future__ import annotations

import time
from datetime import date

from ..models import Entity, Source, User
from ..pipeline import Engine, PipelineOptions
from ..qa import subject_of


def build_engine(case: dict, options: PipelineOptions | None = None, judge=None, db_path: str = ":memory:",
                 today: date = date(2026, 12, 1), exact_alias_only: bool = False, extractor=None) -> tuple[Engine, dict]:
    if judge is None:
        from ..platform.config import settings
        if settings().llm_enabled and (options is None or options.deterministic):
            from ..judge import LLMJudge
            judge = LLMJudge()
    eng = Engine(db_path, judge=judge, options=options, today=today, extractor=extractor)
    for u in case["users"]:
        eng.add_user(User(**u))
    for s in case["sources"]:
        eng.add_source(Source(**s))
    ents = [Entity(e["id"], e["canonical_name"], e["type"], list(e["aliases"])) for e in case["entities"]]
    eng.seed_entities(ents, {e["id"]: e["predicate"] for e in case["entities"]})
    if exact_alias_only:
        eng.resolver.ACCEPT = eng.resolver.AMBIGUOUS = 9.0
    t0 = time.perf_counter()
    judge_calls = []
    for d in case["documents"]:
        r = eng.ingest(d["source_id"], d["content"], d["effective_date"])
        judge_calls.append(r.judge_calls)
    elapsed = time.perf_counter() - t0
    # reach: replay the query log through the resolver, as answer logs would
    counts: dict[str, int] = {}
    for q in case["queries"]:
        res = eng.resolver.resolve(subject_of(q["question"]))
        if res.entity_id:
            counts[res.entity_id] = counts.get(res.entity_id, 0) + q["count"]
    eng.record_query_log(counts)
    eng.rescore()
    return eng, {"ingest_seconds": elapsed, "judge_calls": judge_calls}
