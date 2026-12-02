"""Code-versus-documentation conflicts (Phase 4).

A repository is read as one more source of claims:

* CODEOWNERS            -> which team owns each service directory;
* deployment manifests  -> which services are live (docker-compose services,
                           Kubernetes Deployments);
* configuration files   -> attribute values (YAML, JSON, TOML, .env), with the
                           environment taken from the file name
                           (config/production.yaml -> environment=production).

Each fact is rendered as one plain sentence in a "repository facts" document
(type `code`), owned by the repository's owners, and goes through the normal
pipeline: span verification, canonicalisation, blocking, deterministic
comparison and the scope check. Conflicts involving a code source get the type
`code_vs_doc`. Every claim keeps a `code_ref` (path:line) to the exact line in
the repository, and the raw files are kept in the snapshot store.

Configuration keys map to entities through `KEY_MAP` (extendable per
repository with a `.provenance-codemap.json` file at the repository root:
{"my_key": ["canonical entity name", "minutes"]}).
"""
from __future__ import annotations

import json
import random
import re
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from .models import Source

UNIT_MINUTES = {"minutes": 1, "hours": 60, "days": 1440, "weeks": 10080, "months": 43800, "years": 525600}

KEY_MAP: dict[str, tuple[str, str]] = {
    "session_timeout_minutes": ("session timeout", "minutes"),
    "idle_timeout_minutes": ("session timeout", "minutes"),
    "api_rate_limit_per_minute": ("public API rate limit", "requests per minute"),
    "rate_limit_per_minute": ("public API rate limit", "requests per minute"),
    "log_retention_days": ("application log retention period", "days"),
    "backup_interval_hours": ("database backup frequency", "hours"),
    "password_rotation_days": ("password rotation interval", "days"),
    "key_rotation_days": ("encryption key rotation period", "days"),
    "data_retention_years": ("customer data retention period", "years"),
    "sev1_response_minutes": ("SEV1 response time", "minutes"),
    "sev2_response_minutes": ("SEV2 response time", "minutes"),
    "oncall_rotation_weeks": ("on-call rotation length", "weeks"),
    "rto_hours": ("recovery time objective", "hours"),
    "deploy_freeze_days": ("holiday deployment freeze", "days"),
}
ENVIRONMENTS = ("production", "staging")


@dataclass
class CodeFact:
    path: str
    line: int
    kind: str           # owner | deployed | attribute
    subject: str
    value: str = ""
    scope: str = ""     # environment name or ""

    @property
    def ref(self) -> str:
        return f"{self.path}:{self.line}"

    def sentence(self) -> str:
        if self.kind == "owner":
            return f"`{self.subject}` is owned by the {self.value} team."
        if self.kind == "deployed":
            return f"The deployment manifest runs `{self.subject}`."
        lead = f"In {self.scope}, the" if self.scope else "The"
        return f"{lead} {self.subject} is {self.value}."


# ---------------------------------------------------------------------- parsing
def _line_of(text: str, needle: str) -> int:
    for i, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return i
    return 1


def _flatten(d, prefix=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from _flatten(v, f"{prefix}.{k}" if prefix else str(k))
    else:
        yield prefix, d


def _team_name(slug: str, teams: list[str]) -> str:
    s = slug.split("/")[-1].lstrip("@").lower()
    for t in teams:
        if t.lower().replace(" ", "-") == s:
            return t
    return s.replace("-", " ").title()


def _attr_value(n: float, unit: str) -> str:
    num = int(n) if float(n).is_integer() else n
    if unit == "requests per minute":
        return f"{num} requests per minute"
    word = unit[:-1] if num == 1 else unit
    return f"{num} {word}"


def parse_repo(root: str | Path, teams: list[str] | None = None) -> list[CodeFact]:
    root = Path(root)
    teams = teams or []
    keymap = dict(KEY_MAP)
    custom = root / ".provenance-codemap.json"
    if custom.exists():
        keymap.update({k: tuple(v) for k, v in json.loads(custom.read_text(encoding="utf-8")).items()})
    facts: list[CodeFact] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or ".git" in p.parts:
            continue
        rel = p.relative_to(root).as_posix()
        name = p.name.lower()
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if name == "codeowners":
            for i, line in enumerate(text.splitlines(), 1):
                m = re.match(r"\s*/?services/([a-z0-9\-]+)/?\S*\s+(@\S+)", line)
                if m:
                    facts.append(CodeFact(rel, i, "owner", m.group(1), _team_name(m.group(2), teams)))
            continue
        data = None
        try:
            if name.endswith((".yaml", ".yml")):
                docs = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
                if any(d.get("kind") == "Deployment" for d in docs):
                    for d in docs:
                        if d.get("kind") == "Deployment":
                            svc = d.get("metadata", {}).get("name", "")
                            facts.append(CodeFact(rel, _line_of(text, f"name: {svc}"), "deployed", svc))
                    continue
                if name.startswith(("docker-compose", "compose")):
                    for svc in (docs[0].get("services") or {}) if docs else {}:
                        facts.append(CodeFact(rel, _line_of(text, f"{svc}:"), "deployed", svc))
                    continue
                data = docs[0] if docs else None
            elif name.endswith(".json"):
                data = json.loads(text)
            elif name.endswith(".toml"):
                data = tomllib.loads(text)
            elif name.endswith(".env") or name.startswith(".env"):
                data = {k.strip().lower(): v.strip() for k, v in (ln.split("=", 1) for ln in text.splitlines()
                                                                  if "=" in ln and not ln.lstrip().startswith("#"))}
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        env = next((e for e in ENVIRONMENTS if e in name), "")
        for key, val in _flatten(data):
            leaf = key.split(".")[-1].lower()
            if leaf not in keymap:
                continue
            try:
                n = float(val)
            except (TypeError, ValueError):
                continue
            subject, unit = keymap[leaf]
            facts.append(CodeFact(rel, _line_of(text, key.split(".")[-1]), "attribute", subject, _attr_value(n, unit), env))
    return facts


def render(facts: list[CodeFact], repo_name: str) -> tuple[str, dict[str, str]]:
    """Render facts as a markdown document; returns (content, sentence -> path:line)."""
    by_file: dict[str, list[CodeFact]] = {}
    for f in facts:
        by_file.setdefault(f.path, []).append(f)
    lines = [f"# Repository facts: {repo_name}", ""]
    refs: dict[str, str] = {}
    for path in sorted(by_file):
        lines += [f"## {path}", ""]
        for f in by_file[path]:
            s = f.sentence()
            lines.append(s)
            refs.setdefault(s, f.ref)
        lines.append("")
    return "\n".join(lines), refs


class CodeConnector:
    """Registers a repository as a `code` source and ingests its facts."""

    def __init__(self, engine, snapshots=None):
        self.engine = engine
        self.snapshots = snapshots

    def sync(self, root: str | Path, repo_name: str, owner_team: str, owner_ids: list[str],
             access_groups: list[str] | None = None, effective_date: str | None = None) -> dict:
        from datetime import date
        eng = self.engine
        sid = "repo-" + re.sub(r"[^a-z0-9]+", "-", repo_name.lower()).strip("-")
        if sid not in eng.sources:
            eng.add_source(Source(sid, f"Repository {repo_name}", "code", owner_team, owner_ids,
                                  access_groups or ["all-staff"], "general", 90))
        teams = sorted({u.team for u in eng.users.values() if u.team})
        facts = parse_repo(root, teams)
        content, refs = render(facts, repo_name)
        snap = ""
        if self.snapshots is not None:
            snap = self.snapshots.put_tree(root)
        rep = eng.ingest(sid, content, effective_date or date.today().isoformat(), snapshot=snap)
        n = 0
        for c in eng.claims.values():
            if c.version_id == rep.version_id and c.span.text in refs:
                c.extra["code_ref"] = refs[c.span.text]
                eng.store.put("claim", c.id, asdict(c))
                n += 1
        return {"source_id": sid, "facts": len(facts), "claims": rep.claims, "conflicts_created": rep.conflicts_created,
                "version_id": rep.version_id, "skipped": rep.skipped, "annotated": n}


# ---------------------------------------------------------------------- benchmark
def build_demo_repo(engine, out_dir: str | Path, seed: int = 7) -> dict:
    """Write a repository that partly agrees with the corpus; return the answer key.

    Planted mismatches use values outside every value the corpus generator
    ever writes for that entity, so each one must conflict with the
    documentation. Matches copy the single value that the documentation
    states (only entities whose active claims agree are used).
    """
    from .benchmark.catalog import build_catalog
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    specs = {s.canonical: s for s in build_catalog()}
    by_name = {e.canonical_name: e.id for e in engine.entities.values()}
    key = {"mismatch": [], "match": []}
    config = {}
    for k, (subject, unit) in KEY_MAP.items():
        if subject not in by_name or subject in [x[0] for x in config.values()]:
            continue
        eid = by_name[subject]
        claims = [c for c in engine.claims.values() if c.entity_id == eid and c.active and not c.boilerplate]
        vals = {c.val.key() for c in claims}
        # only claims a production setting can contradict: no environment, or production among them
        claims = [c for c in claims if "production" in c.scope.get("environment", ["production"])]
        if not claims:
            continue            # nothing documented for production: no conflict is possible, so nothing to plant
        if rng.random() < 0.5:
            spec = specs[subject]
            n = max(spec.values) * 2 + 1
            config[k] = (subject, n)
            key["mismatch"].append(subject)
        elif len(vals) == 1 and claims and not claims[0].scope and claims[0].val.magnitude is not None:
            mag = claims[0].val.magnitude
            factor = UNIT_MINUTES.get(unit, 1)
            n = mag / factor
            if not float(n).is_integer():
                continue
            config[k] = (subject, int(n))
            key["match"].append(subject)
    (out / "config").mkdir(exist_ok=True)
    (out / "config" / "production.yaml").write_text(
        yaml.safe_dump({"service": {k: v for k, (_s, v) in config.items()}}, sort_keys=True), encoding="utf-8")
    services = [e for e in engine.entities.values() if e.type == "service"]
    owners_lines, owner_key = [], {"mismatch": [], "match": []}
    teams = sorted({u.team for u in engine.users.values() if u.team and "owner" in u.roles})
    for e in services:
        own = [c for c in engine.claims.values() if c.entity_id == e.id and c.predicate == "owner" and c.active and not c.scope]
        teams_doc = {c.value.get("raw", "").replace(" team", "") for c in own}
        if len(teams_doc) != 1:
            continue
        doc_team = next(iter(teams_doc))
        if rng.random() < 0.4:
            other = rng.choice([t for t in ["Payments Platform", "Checkout", "Identity", "Data Platform", "Core Infra",
                                            "Risk", "Growth", "Billing"] if t != doc_team])
            owners_lines.append(f"/services/{e.canonical_name}/ @acme/{other.lower().replace(' ', '-')}")
            owner_key["mismatch"].append(e.canonical_name)
        else:
            owners_lines.append(f"/services/{e.canonical_name}/ @acme/{doc_team.lower().replace(' ', '-')}")
            owner_key["match"].append(e.canonical_name)
    (out / "CODEOWNERS").write_text("\n".join(owners_lines) + "\n", encoding="utf-8")
    retired = [e.canonical_name for e in services if any(
        c.predicate == "status" and c.active for c in engine.claims.values() if c.entity_id == e.id)]
    live = [e.canonical_name for e in services if e.canonical_name not in retired]
    deployed_retired = rng.sample(retired, min(3, len(retired)))
    deployed_live = rng.sample(live, min(6, len(live)))
    compose = {"services": {s: {"image": f"acme/{s}:latest"} for s in sorted(deployed_live + deployed_retired)}}
    (out / "docker-compose.yml").write_text(yaml.safe_dump(compose, sort_keys=True), encoding="utf-8")
    return {"attributes": key, "owners": owner_key,
            "deployments": {"mismatch": sorted(deployed_retired), "match": sorted(deployed_live)}}


def evaluate_code_vs_doc(case: dict) -> dict:
    """Entity-level precision and recall of code-versus-documentation conflicts on a planted repository."""
    from .benchmark.loader import build_engine
    from .pipeline import PipelineOptions
    eng, _ = build_engine(case, options=PipelineOptions(emit_metrics=False, route=False))
    with tempfile.TemporaryDirectory() as d:
        key = build_demo_repo(eng, d, seed=case["seed"])
        admin = next(u for u in eng.users.values() if "admin" in u.roles)
        res = CodeConnector(eng).sync(d, "acme-platform", "Platform Architecture", [admin.id], effective_date="2026-12-01")
    flagged = set()
    for cf in eng.conflicts.values():
        if cf.type == "code_vs_doc" and cf.state != "suppressed":
            ent = eng.entities.get(cf.entity_id)
            preds = {eng.claims[cf.claim_a].predicate, eng.claims[cf.claim_b].predicate}
            kind = "owners" if "owner" in preds else "deployments" if preds & {"reference", "status"} else "attributes"
            if ent:
                flagged.add((kind, ent.canonical_name))
    expected = {(k, n) for k in key for n in key[k]["mismatch"]}
    negatives = {(k, n) for k in key for n in key[k]["match"]}
    tp = len(flagged & expected)
    fp = len(flagged - expected)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / len(expected) if expected else 0.0
    return {"planted_mismatches": len(expected), "planted_matches": len(negatives), "flagged_entities": len(flagged),
            "precision": round(p, 3), "recall": round(r, 3),
            "false_positive_rate_on_matches": round(len(flagged & negatives) / max(1, len(negatives)), 3),
            "facts": res["facts"], "claims": res["claims"],
            "missed": [f"{k}:{n}" for k, n in sorted(expected - flagged)],
            "unexpected": [f"{k}:{n}" for k, n in sorted(flagged - expected)],
            "note": "(kind, entity)-level scoring on a generated repository; matches are chosen from entities whose "
                    "documentation agrees with itself"}
