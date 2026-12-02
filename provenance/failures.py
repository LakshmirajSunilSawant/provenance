"""Failure loop and labelling discipline (PRD Phase 3).

Failure loop: capture a bad outcome with its trace, classify the root cause
(extraction, canonicalization, retrieval, reranking, judge, routing,
generation), turn it into an anonymised benchmark case, fix, rerun. Weekly
report: counts by root cause and status.

Labelling discipline for feedback datasets: every "not a conflict" decision
becomes a proposed label; one in five is double-labelled, and the second
review of a double-labelled item must come from a different person.
Agreement between the two reviews is reported as Cohen's kappa.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from .models import ROOT_CAUSES, FailureCase, now
from .platform.guardrails import scrub


def classify(engine, trace: dict) -> tuple[str, str]:
    """Heuristic first guess at the root cause from a captured trace; the triager can override it."""
    kind = trace.get("kind", "answer")
    if kind == "missed_conflict":
        a, b = trace.get("claim_a"), trace.get("claim_b")
        if not a or not b:
            return "extraction", "at least one side never became a claim"
        ca, cb = engine.claims.get(a), engine.claims.get(b)
        if ca and cb and ca.entity_id != cb.entity_id:
            return "canonicalization", "the two claims landed on different entities"
        return "judge", "both claims share an entity but the comparison did not flag them"
    if kind == "false_conflict":
        return "judge", "a flagged pair the owner says is not a conflict"
    if kind == "wrong_owner":
        return "routing", "the conflict reached the wrong people"
    # answers
    if not trace.get("entity_id"):
        return "retrieval", "the question did not resolve to an entity"
    if trace.get("expected_entity") and trace["expected_entity"] != trace.get("entity_id"):
        return "canonicalization", "the question resolved to a different entity than expected"
    if trace.get("verifier_notes"):
        return "generation", "the verifier changed the generated answer"
    if trace.get("low_confidence"):
        return "reranking", "the right passage ranked too low to answer confidently"
    return "retrieval", "default for answer failures with an entity"


def report_failure(engine, reporter_id: str, description: str, trace: dict, root_cause: str = "") -> FailureCase:
    guess, why = classify(engine, trace)
    rc = root_cause or guess
    if rc not in ROOT_CAUSES:
        raise ValueError(f"root_cause must be one of {', '.join(ROOT_CAUSES)}")
    clean = {k: (scrub(v).text if isinstance(v, str) else v) for k, v in trace.items()}
    fid = "fail-" + hashlib.sha1(f"{reporter_id}|{description}|{now()}".encode()).hexdigest()[:10]
    fc = FailureCase(fid, scrub(description).text[:2000], rc, reporter_id, {**clean, "classifier_reason": why})
    engine.failures[fid] = fc
    engine.store.put("failure", fid, asdict(fc))
    return fc


def to_benchmark_case(engine, failure_id: str) -> dict:
    """Reproduce as an anonymised regression case: entity names stay, people and source titles do not."""
    fc = engine.failures[failure_id]
    t = fc.trace
    ent = engine.entities.get(t.get("expected_entity") or t.get("entity_id", ""))
    case = {"id": fc.id, "root_cause": fc.root_cause, "kind": t.get("kind", "answer"),
            "question": scrub(t.get("question", "")).text, "entity": ent.canonical_name if ent else "",
            "expected": t.get("expected", ""), "created_at": fc.created_at}
    if t.get("kind") in ("missed_conflict", "false_conflict"):
        for side in ("claim_a", "claim_b"):
            c = engine.claims.get(t.get(side, ""))
            if c:
                case[side] = {"text": scrub(c.span.text).text, "source_type": engine.sources[c.source_id].type}
    fc.benchmark_case, fc.status = case, "reproduced"
    engine.store.put("failure", fc.id, asdict(fc))
    return case


def set_status(engine, failure_id: str, status: str, actor_id: str) -> FailureCase:
    if status not in ("open", "reproduced", "fixed"):
        raise ValueError("status must be open, reproduced or fixed")
    fc = engine.failures[failure_id]
    fc.status = status
    fc.trace = {**fc.trace, f"{status}_by": actor_id, f"{status}_at": now()}
    engine.store.put("failure", fc.id, asdict(fc))
    return fc


def weekly_report(engine, days: int = 7) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    recent = [f for f in engine.failures.values() if f.created_at >= cutoff]
    return {"days": days, "reported": len(recent), "by_root_cause": dict(Counter(f.root_cause for f in recent)),
            "by_status": dict(Counter(f.status for f in engine.failures.values())),
            "open": [{"id": f.id, "root_cause": f.root_cause, "description": f.description[:160]}
                     for f in engine.failures.values() if f.status == "open"][:20],
            "benchmark_cases": sum(1 for f in engine.failures.values() if f.benchmark_case)}


# ---------------------------------------------------------------------- labelling discipline
def review_feedback(engine, feedback_id: str, reviewer_id: str, accept: bool) -> dict:
    f = next((x for x in engine.feedback if x["id"] == feedback_id), None)
    if f is None:
        raise KeyError(feedback_id)
    reviews = f.setdefault("reviews", [])
    if any(r["by"] == reviewer_id for r in reviews):
        raise ValueError("this reviewer already labelled the item")
    if reviewer_id == f.get("actor") and f.get("double_label") and not reviews:
        raise ValueError("double-labelled items need reviewers other than the person who flagged them")
    reviews.append({"by": reviewer_id, "accept": bool(accept), "at": now()})
    needed = 2 if f.get("double_label") else 1
    if len(reviews) >= needed:
        votes = [r["accept"] for r in reviews[:needed]]
        f["status"] = "accepted" if all(votes) else "rejected" if not any(votes) else "disputed"
        f["reviewed_by"] = reviewer_id
    else:
        f["status"] = "awaiting_second_label"
    engine.store.put("feedback", f["id"], f)
    return f


def labelling_agreement(engine) -> dict:
    from .benchmark.evaluate import cohens_kappa
    pairs = [(f["reviews"][0]["accept"], f["reviews"][1]["accept"]) for f in engine.feedback
             if f.get("double_label") and len(f.get("reviews", [])) >= 2]
    a = [int(x) for x, _ in pairs]
    b = [int(y) for _, y in pairs]
    return {"double_labelled": sum(1 for f in engine.feedback if f.get("double_label")), "completed_pairs": len(pairs),
            "raw_agreement": round(sum(x == y for x, y in pairs) / len(pairs), 3) if pairs else None,
            "cohens_kappa": cohens_kappa(a, b) if pairs else None,
            "status": dict(Counter(f.get("status", "proposed") for f in engine.feedback))}
