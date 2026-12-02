"""Operations: the signals and alerts in the PRD's Operations section.

Signals: claim extraction failure rate, judge disagreement rate on the
benchmark, backlog of unrouted conflicts, median time to decision, share of
conflicts suppressed.

Alerts:
  * extraction failures above 2% for a source;
  * an unrouted conflict older than 24 hours;
  * the benchmark regressing by more than 2 points on any gate against the
    last release.

The same values are exported as Prometheus gauges; `deploy/alerts.yml` holds
matching Prometheus alert rules so the alerts also fire without this API.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .models import OPEN_STATES
from .platform import telemetry as tm

EXTRACTION_FAILURE_LIMIT = 0.02
UNROUTED_HOURS_LIMIT = 24
REGRESSION_POINTS = 0.02    # "2 points" on 0..1 gate metrics


def signals(engine, benchmark: dict | None = None, baseline: dict | None = None,
            now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    per_source: dict[str, list[int]] = {}
    for row in engine.ingest_log:
        acc = per_source.setdefault(row["source_id"], [0, 0])
        acc[0] += row.get("rejected", 0)
        acc[1] += row.get("rejected", 0) + row.get("claims", 0)
    for f in engine.extraction_failures:          # whole-document extraction errors count as failures
        acc = per_source.setdefault(f["source_id"], [0, 0])
        acc[0] += 1
        acc[1] += 1
    rates = {sid: round(r / t, 4) for sid, (r, t) in per_source.items() if t}
    notified = {n.conflict_id for n in engine.notifications}
    unrouted = []
    for cf in engine.open_conflicts():
        if cf.id in notified or cf.state not in OPEN_STATES:
            continue
        created = datetime.fromisoformat(cf.created_at)
        unrouted.append((cf.id, (now - created).total_seconds() / 3600))
    online = engine.online_metrics()
    judge = (benchmark or {}).get("judge_calibration", {})
    disagreement = (judge.get("position_disagreements", 0) / judge["pairs"]) if judge.get("pairs") else None
    alerts = []
    for sid, rate in sorted(rates.items()):
        if rate > EXTRACTION_FAILURE_LIMIT and per_source[sid][1] >= 10:
            title = engine.sources[sid].title if sid in engine.sources else sid
            alerts.append({"alert": "extraction_failures", "severity": "warning", "source_id": sid,
                           "message": f"{rate:.1%} of claims from '{title}' failed extraction (limit 2%)"})
    old = [u for u in unrouted if u[1] > UNROUTED_HOURS_LIMIT]
    if old:
        alerts.append({"alert": "unrouted_backlog", "severity": "critical", "count": len(old),
                       "message": f"{len(old)} open conflict(s) have reached no owner for more than 24 hours"})
    regressions = regression_points(benchmark, baseline) if benchmark and baseline else []
    for r in regressions:
        alerts.append({"alert": "benchmark_regression", "severity": "critical", **r,
                       "message": f"gate {r['gate']} regressed from {r['baseline']} to {r['current']}"})
    out = {
        "extraction_failure_rate": rates,
        "extraction_failure_rate_overall": round(sum(r for r, _ in per_source.values()) / max(1, sum(t for _, t in per_source.values())), 4),
        "judge_disagreement_rate": round(disagreement, 4) if disagreement is not None else None,
        "unrouted_conflicts": len(unrouted),
        "unrouted_oldest_hours": round(max((u[1] for u in unrouted), default=0.0), 2),
        "median_hours_to_decision": online["median_hours_to_decision"],
        "suppressed_share": online["suppressed_share"],
        "alerts": alerts,
    }
    _export(out, benchmark)
    return out


def regression_points(current: dict, baseline: dict) -> list[dict]:
    """Gates that fail now, or whose value moved the wrong way by more than 2 points."""
    out = []
    cg, bg = current.get("gates", {}), baseline.get("gates", {})
    for gate, g in cg.items():
        b = bg.get(gate)
        if not b:
            continue
        cur, base = g["value"], b["value"]
        higher_better = g["target"].startswith(">=")
        drop = (base - cur) if higher_better else (cur - base)
        lower_is_count = g["target"].startswith("==")
        if (not g["pass"] and b["pass"]) or (not lower_is_count and drop > REGRESSION_POINTS):
            out.append({"gate": gate, "baseline": base, "current": cur, "drop": round(drop, 4)})
    return out


def _export(out: dict, benchmark: dict | None) -> None:
    tm.EXTRACTION_FAILURE_RATE.clear()
    for sid, r in out["extraction_failure_rate"].items():
        tm.EXTRACTION_FAILURE_RATE.labels(sid).set(r)
    tm.UNROUTED.set(out["unrouted_conflicts"])
    tm.UNROUTED_AGE.set(out["unrouted_oldest_hours"])
    if out["median_hours_to_decision"] is not None:
        tm.MEDIAN_DECISION_HOURS.set(out["median_hours_to_decision"])
    tm.SUPPRESSED_SHARE.set(out["suppressed_share"])
    if out["judge_disagreement_rate"] is not None:
        tm.JUDGE_DISAGREEMENT.set(out["judge_disagreement_rate"])
    for gate, g in (benchmark or {}).get("gates", {}).items():
        tm.GATE_VALUE.labels(gate).set(float(g["value"]))
    tm.ALERTS.clear()
    for a in out["alerts"]:
        tm.ALERTS.labels(a["alert"]).inc()
