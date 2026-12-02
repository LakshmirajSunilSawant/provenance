"""Benchmark v2: synthetic labels plus anonymised pilot labels (PRD Phase 3).

Sources of real labels collected during a pilot:
  * owner decisions other than "not a conflict" -> positive pairs;
  * accepted "not a conflict" feedback            -> hard negatives;
  * failure-loop benchmark cases                   -> regression cases.

Anonymisation: PII is masked, people and team names are replaced by stable
placeholders (person-1, team-1), source titles by their type and a number.
Entity names and values are kept: they are what the labels are about.
Disputed and unreviewed feedback is excluded.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..models import Action
from ..platform.guardrails import scrub


class _Anon:
    def __init__(self, engine):
        self.map: dict[str, str] = {}
        users = sorted(engine.users.values(), key=lambda u: u.id)
        teams = sorted({u.team for u in users if u.team} | {s.owner_team for s in engine.sources.values()})
        for i, u in enumerate(users, 1):
            self.map[u.name] = f"person-{i}"
            self.map[u.id] = f"person-{i}"
        for i, t in enumerate(teams, 1):
            self.map[t] = f"team-{i}"
        for i, s in enumerate(sorted(engine.sources.values(), key=lambda s: s.id), 1):
            self.map[s.title] = f"{s.type}-{i}"
        keys = sorted(self.map, key=len, reverse=True)
        self.rx = re.compile("|".join(re.escape(k) for k in keys if k)) if keys else None

    def __call__(self, text: str) -> str:
        t = scrub(text or "").text
        return self.rx.sub(lambda m: self.map[m.group(0)], t) if self.rx else t


def build(engine, synthetic: dict | None = None) -> dict:
    anon = _Anon(engine)

    def side(cid: str) -> dict:
        c = engine.claims[cid]
        return {"text": anon(c.span.text), "source": anon(engine.sources[c.source_id].title),
                "predicate": c.predicate, "scope": c.scope}

    positives, negatives = [], []
    by_conflict = {}
    for d in engine.decision_log:
        if d["actor_id"] != "system":
            by_conflict[d["conflict_id"]] = d["action"]
    for cid, action in by_conflict.items():
        cf = engine.conflicts.get(cid)
        if not cf or action == Action.NOT_CONFLICT.value:
            continue
        ent = engine.entities.get(cf.entity_id)
        positives.append({"type": cf.type, "entity": ent.canonical_name if ent else "", "a": side(cf.claim_a),
                          "b": side(cf.claim_b), "decision": action})
    for f in engine.feedback:
        if f.get("status") != "accepted":
            continue
        cf = engine.conflicts.get(f["conflict_id"])
        if cf:
            negatives.append({"entity": engine.entities[cf.entity_id].canonical_name if cf.entity_id in engine.entities else "",
                              "a": side(cf.claim_a), "b": side(cf.claim_b), "reason": anon(f.get("reason", ""))})
    regressions = [f.benchmark_case for f in engine.failures.values() if f.benchmark_case]
    out = {"version": 2, "pilot": {"positives": positives, "hard_negatives": negatives, "regression_cases": regressions},
           "counts": {"pilot_positives": len(positives), "pilot_hard_negatives": len(negatives),
                      "regression_cases": len(regressions),
                      "excluded_unreviewed_or_disputed": sum(1 for f in engine.feedback if f.get("status") != "accepted")}}
    if synthetic is not None:
        out["synthetic"] = {"seed": synthetic["seed"], "expected_conflicts": len(synthetic["expected_conflicts"]),
                            "hard_negatives": len(synthetic["hard_negatives"])}
    return out


def save(dataset: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dataset, indent=2, default=str), encoding="utf-8")
    return p
