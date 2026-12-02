"""Regression policy: diff each run against the last release.

* Any gate failure blocks the release.
* Any gate that moves the wrong way by more than 2 points against the last
  release blocks the release.
* A known-failures list records cases the team has accepted, each with an
  owner and an expiry date. An accepted item excuses only what it names; an
  expired item fails the build.

The same comparison implements the quantization rule from the PRD: a
quantized self-hosted generator is accepted only if no gate regresses by more
than one point against the full-precision run (`compare(..., max_drop=0.01)`).

Known-failures file (JSON):
    [{"id": "kf-1", "kind": "gate", "gate": "canonicalization", "owner": "ml-lead",
      "expires": "2027-01-31", "reason": "synonym gap; LLM tie-break in progress"},
     {"id": "kf-2", "kind": "case", "case": "<label id>", "owner": "...", "expires": "..."}]
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path


def load_known_failures(path: str | Path | None) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    items = json.loads(p.read_text(encoding="utf-8"))
    for it in items:
        missing = {"id", "kind", "owner", "expires"} - set(it)
        if missing:
            raise ValueError(f"known failure {it.get('id', '?')} is missing {sorted(missing)}")
        if it["kind"] not in ("gate", "case"):
            raise ValueError(f"known failure {it['id']}: kind must be gate or case")
    return items


def compare(current: dict, baseline: dict | None, known: list[dict] | None = None, max_drop: float = 0.02,
            today: date | None = None) -> dict:
    """Return {"ok": bool, "blocking": [...], "accepted": [...], "expired": [...], "diff": {...}}."""
    today = today or date.today()
    known = known or []
    expired = [k for k in known if date.fromisoformat(k["expires"]) < today]
    live = [k for k in known if k not in expired]
    accepted_gates = {k["gate"] for k in live if k["kind"] == "gate"}
    accepted_cases = {k["case"] for k in live if k["kind"] == "case"}
    blocking, accepted, diff = [], [], {}
    cg = current.get("gates", {})
    bg = (baseline or {}).get("gates", {})
    for gate, g in cg.items():
        b = bg.get(gate)
        row = {"current": g["value"], "target": g["target"], "pass": g["pass"]}
        problem = None
        if not g["pass"]:
            problem = "gate fails"
        if b is not None:
            row["baseline"] = b["value"]
            higher = g["target"].startswith(">=")
            delta = g["value"] - b["value"]
            row["delta"] = round(delta, 4)
            worse = -delta if higher else delta
            if not g["target"].startswith("==") and worse > max_drop + 1e-12:
                problem = problem or f"regressed by {worse:.3f} (limit {max_drop})"
        diff[gate] = row
        if problem:
            item = {"gate": gate, "problem": problem, **row}
            (accepted if gate in accepted_gates else blocking).append(item)
    missed = current.get("detection", {}).get("missed", [])
    # without a baseline there is nothing to be "newly" missed against
    new_misses = [m for m in missed if m not in set(baseline.get("detection", {}).get("missed", []))] if baseline else []
    for m in new_misses:
        (accepted if m in accepted_cases else blocking).append({"case": m, "problem": "newly missed conflict"})
    for k in expired:
        blocking.append({"known_failure": k["id"], "problem": f"accepted failure expired on {k['expires']}", "owner": k["owner"]})
    return {"ok": not blocking, "blocking": blocking, "accepted": accepted, "expired": [k["id"] for k in expired],
            "diff": diff, "baseline": (baseline or {}).get("commit"), "max_drop": max_drop}


def save_release(results: dict, path: str | Path) -> Path:
    """Record a run as the release baseline (refuses to record a failing run)."""
    if not results.get("release_ok"):
        raise ValueError("a run with failing gates cannot become the release baseline")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    slim = {k: results[k] for k in ("benchmark", "seed", "checksum", "commit", "run_at", "judge_version", "gates") if k in results}
    slim["detection"] = {"missed": results.get("detection", {}).get("missed", [])}
    p.write_text(json.dumps(slim, indent=1), encoding="utf-8")
    return p
