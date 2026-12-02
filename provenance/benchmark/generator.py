"""Benchmark v1 generator.

Builds a seeded corpus of enterprise documents (policies, runbooks, pricing
sheets, architecture notes, meeting decisions) and plants:

* conflicts of every type: value, temporal, reference, scope overlap;
* hard negatives: scope-disjoint rules, paraphrases and unit conversions,
  benign version bumps, explicit supersession, precedence statements,
  historical references and repeated boilerplate.

Ground truth is computed from the generator's own structured statements (an
oracle over numbers, scopes and dates), never from parsing the text, so the
pipeline cannot pass by sharing a bug with the labeller.

Output is a BenchmarkCase dict: versioned, never edited in place.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path

from .catalog import (DOMAIN_DOC_TYPES, DOMAIN_SENSITIVITY, DOMAIN_TEAM, FILLER, FOOTER, LEGACY_FOOTER, SCOPE_VALUES,
                      SECOND_DIM, SECTIONS, TEAMS, EntitySpec, ServiceSpec, build_catalog, build_services,
                      render_statement, render_value)

CORPUS_VERSION = "benchmark-v1"
START, END = date(2023, 6, 1), date(2026, 10, 31)
TEMPORAL_GAP_DAYS = 180


@dataclass
class Statement:
    id: str
    entity: str
    family: str              # attribute predicate or "service-state" / "owner"
    value: object            # oracle value (number, team string, or status)
    scope: dict
    text: str = ""
    source: str = ""
    version: int = 1
    kind: str = "attr"       # attr | owner | status | reference
    precedence: bool = False
    historical: bool = False
    episode: str = ""
    start: int = -1
    end: int = -1


@dataclass
class Doc:
    source_id: str
    title: str
    type: str
    domain: str
    owner_team: str
    effective_date: str
    version: int = 1
    access_groups: list = field(default_factory=lambda: ["all-staff"])
    sensitivity: str = "general"
    review_interval_days: int = 365
    supersedes: str = ""
    statements: list = field(default_factory=list)
    legacy_footer: bool = False
    content: str = ""
    dedicated: bool = False


class Generator:
    def __init__(self, seed: int = 7, n_docs: int = 500):
        self.seed = seed
        self.rng = random.Random(seed)
        self.n_docs = n_docs
        self.catalog = build_catalog()
        self.by_id = {e.id: e for e in self.catalog}
        self.services = build_services(self.rng)
        self.svc = {s.name: s for s in self.services}
        self.docs: dict[str, Doc] = {}
        self.statements: list[Statement] = []
        self._n = 0

    # ------------------------------------------------------------------ helpers
    def _sid(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}-{self.seed}-{self._n:04d}"

    def _date(self, lo: date, hi: date) -> date:
        return lo + timedelta(days=self.rng.randint(0, max(0, (hi - lo).days)))

    def _new_doc(self, domain: str, when: date, dtype: str | None = None, title: str | None = None, dedicated=False) -> Doc:
        dtype = dtype or self.rng.choice(DOMAIN_DOC_TYPES[domain])
        sid = self._sid("src")
        owner = DOMAIN_TEAM[domain] if dtype != "meeting" or self.rng.random() < .6 else self.rng.choice(list(DOMAIN_TEAM.values()))
        if domain == "services" and self.rng.random() < .5:
            owner = self.rng.choice(TEAMS)
        label = {"policy": "Policy", "runbook": "Runbook", "pricing": "Pricing Sheet", "architecture": "Architecture Note",
                 "meeting": "Meeting Notes"}[dtype]
        title = title or f"{owner} {label} {sid.split('-')[-1]}"
        d = Doc(sid, title, dtype, domain, owner, when.isoformat(), dedicated=dedicated,
                sensitivity=DOMAIN_SENSITIVITY[domain], review_interval_days=self.rng.choice([180, 365, 365, 730]))
        if domain in ("hr", "finance", "security") and self.rng.random() < 0.12:
            d.access_groups = [owner.lower().replace(" ", "-")]
        self.docs[sid] = d
        return d

    def _pool_doc(self, domain: str, lo: date, hi: date, avoid: set[str], entity: str) -> Doc:
        cands = [d for d in self.docs.values() if d.domain == domain and not d.dedicated and d.source_id not in avoid
                 and lo.isoformat() <= d.effective_date <= hi.isoformat() and len(d.statements) < 7
                 and all(s.entity != entity for s in d.statements)]
        if cands and self.rng.random() < 0.85:
            return self.rng.choice(cands)
        return self._new_doc(domain, self._date(lo, hi))

    def _say(self, doc: Doc, st: Statement) -> Statement:
        st.source, st.version = doc.source_id, doc.version
        doc.statements.append(st)
        self.statements.append(st)
        return st

    def _attr(self, spec: EntitySpec, value: float, scope: dict, episode: str, precedence=False) -> Statement:
        alias = self.rng.choice([spec.canonical, *spec.aliases])
        text = render_statement(spec, alias, render_value(spec, value, self.rng), scope, self.rng, precedence)
        return Statement(self._sid("st"), spec.id, spec.predicate, value, dict(scope), text, kind="attr",
                         precedence=precedence, episode=episode)

    def _two_values(self, spec: EntitySpec) -> tuple[float, float]:
        a, b = self.rng.sample(spec.values, 2)
        return a, b

    # ------------------------------------------------------------------ episodes
    def build(self) -> dict:
        # seed a pool of ordinary documents across the timeline
        for _ in range(int(self.n_docs * 0.55)):
            dom = self.rng.choice(["hr", "hr", "finance", "security", "ops", "ops", "pricing", "pricing", "services"])
            self._new_doc(dom, self._date(START, END))
        slots = self._plan_slots()
        for spec, scope, kind in slots:
            getattr(self, f"_ep_{kind}")(spec, scope)
        self._service_episodes()
        self._fill_to_size()
        for d in self.docs.values():
            d.legacy_footer = self.rng.random() < 0.15
        versions = self._render_all()
        return self._package(versions)

    def _plan_slots(self) -> list[tuple[EntitySpec, dict, str]]:
        quotas = {"value": 30, "temporal": 26, "overlap": 24, "clean": 80, "superseded": 14, "bump": 14, "precedence": 14}
        plan: list[str] = [k for k, n in quotas.items() for _ in range(n)]
        self.rng.shuffle(plan)
        used: dict[str, list[str]] = {e.id: [] for e in self.catalog}
        universal: set[str] = set()
        slots = []
        for kind in plan:
            for _ in range(200):
                spec = self.rng.choice(self.catalog)
                if spec.id in universal:
                    continue
                if not used[spec.id] and kind in ("value", "temporal", "clean", "superseded", "bump") and self.rng.random() < .2:
                    universal.add(spec.id)
                    used[spec.id].append("*")
                    slots.append((spec, {}, kind))
                    break
                free = [v for v in SCOPE_VALUES[spec.scope_dim] if v not in used[spec.id]]
                if not free:
                    continue
                v = self.rng.choice(free)
                used[spec.id].append(v)
                slots.append((spec, {spec.scope_dim: v}, kind))
                break
        return slots

    def _ep_clean(self, spec, scope):
        v = self.rng.choice(spec.values)
        used: set[str] = set()
        for _ in range(self.rng.choice([2, 2, 3, 4])):
            d = self._pool_doc(spec.domain, START, END, used, spec.id)
            used.add(d.source_id)
            self._say(d, self._attr(spec, v, scope, "clean"))

    def _ep_value(self, spec, scope):
        x, y = self._two_values(spec)
        center = self._date(START + timedelta(days=90), END - timedelta(days=90))
        lo, hi = center - timedelta(days=60), center + timedelta(days=60)
        used: set[str] = set()
        for val, n in ((x, self.rng.choice([1, 1, 2])), (y, 1)):
            for _ in range(n):
                d = self._pool_doc(spec.domain, lo, hi, used, spec.id)
                used.add(d.source_id)
                self._say(d, self._attr(spec, val, scope, "value"))

    def _ep_temporal(self, spec, scope):
        x, y = self._two_values(spec)
        old = self._pool_doc(spec.domain, date(2023, 6, 1), date(2024, 9, 30), set(), spec.id)
        new = self._pool_doc(spec.domain, date(2025, 9, 1), END, {old.source_id}, spec.id)
        self._say(old, self._attr(spec, x, scope, "temporal"))
        self._say(new, self._attr(spec, y, scope, "temporal"))

    def _ep_overlap(self, spec, scope):
        x, y = self._two_values(spec)
        dim2, val2 = SECOND_DIM[spec.scope_dim]
        base = scope or {spec.scope_dim: self.rng.choice(SCOPE_VALUES[spec.scope_dim])}
        narrower = dict(base, **{dim2: val2})
        center = self._date(START + timedelta(days=90), END - timedelta(days=90))
        a = self._pool_doc(spec.domain, center - timedelta(days=60), center + timedelta(days=60), set(), spec.id)
        b = self._pool_doc(spec.domain, center - timedelta(days=60), center + timedelta(days=60), {a.source_id}, spec.id)
        self._say(a, self._attr(spec, x, base, "overlap"))
        self._say(b, self._attr(spec, y, narrower, "overlap"))

    def _ep_precedence(self, spec, scope):
        x, y = self._two_values(spec)
        dim2, val2 = SECOND_DIM[spec.scope_dim]
        base = scope or {spec.scope_dim: self.rng.choice(SCOPE_VALUES[spec.scope_dim])}
        narrower = dict(base, **{dim2: val2})
        a = self._pool_doc(spec.domain, START, END, set(), spec.id)
        b = self._pool_doc(spec.domain, START, END, {a.source_id}, spec.id)
        self._say(a, self._attr(spec, x, base, "precedence"))
        self._say(b, self._attr(spec, y, narrower, "precedence", precedence=True))

    def _ep_superseded(self, spec, scope):
        x, y = self._two_values(spec)
        tag = (_tag(next(iter(scope.values()))) + " ") if scope else ""
        topic = spec.canonical.title()
        old_t, new_t = f"{tag}{topic} Standard 2024", f"{tag}{topic} Standard 2026"
        old = self._new_doc(spec.domain, self._date(date(2024, 1, 1), date(2024, 12, 31)), "policy", old_t, dedicated=True)
        new = self._new_doc(spec.domain, self._date(date(2026, 1, 1), END), "policy", new_t, dedicated=True)
        new.supersedes = old.source_id
        self._say(old, self._attr(spec, x, scope, "superseded"))
        self._say(new, self._attr(spec, y, scope, "superseded"))

    def _ep_bump(self, spec, scope):
        x, y = self._two_values(spec)
        d = self._new_doc(spec.domain, self._date(START, date(2025, 6, 1)), "policy", dedicated=True)
        st = self._attr(spec, x, scope, "bump")
        self._say(d, st)
        d.statements[-1].version = 1
        d2 = self._attr(spec, y, scope, "bump")
        d2.source, d2.version = d.source_id, 2
        self.statements.append(d2)
        d.__dict__.setdefault("v2", []).append(d2)

    def _service_episodes(self):
        for s in self.services:
            used: set[str] = set()
            if s.fate in ("retired", "renamed"):
                arch = self._pool_doc("services", date(2025, 10, 1), END, used, s.name)
                used.add(arch.source_id)
                verb = "was renamed to" if s.fate == "renamed" else "was retired on " + s.retired_on + " and replaced by"
                self._say(arch, Statement(self._sid("st"), s.name, "service-state", s.fate, {},
                                          f"`{s.name}` {verb} `{s.replacement}`.", kind="status", episode="service"))
                for _ in range(self.rng.choice([1, 2, 2, 3])):
                    rb = self._pool_doc("services", START, END, used, s.name)
                    used.add(rb.source_id)
                    hist = self.rng.random() < 0.25
                    text = (self.rng.choice(["Previously, jobs ran on `{n}` before the migration.",
                                             "Historically, alerts were routed through `{n}`."]) if hist else
                            self.rng.choice(["If the job fails, restart `{n}` from the ops console.",
                                             "Requests are forwarded to `{n}` for processing.",
                                             "Check the health dashboard for `{n}` before escalating."])).format(n=s.name)
                    self._say(rb, Statement(self._sid("st"), s.name, "service-state", "reference", {}, text,
                                            kind="reference", historical=hist, episode="service"))
            else:
                if self.rng.random() < 0.5:
                    rb = self._pool_doc("services", START, END, used, s.name)
                    used.add(rb.source_id)
                    self._say(rb, Statement(self._sid("st"), s.name, "service-state", "reference", {},
                                            f"Route traffic through `{s.name}` during failover.", kind="reference", episode="service"))
            # ownership
            roll = self.rng.random()
            if roll < 0.3:   # conflict
                other = self.rng.choice([t for t in TEAMS if t != s.owner])
                for team in (s.owner, other):
                    d = self._pool_doc("services", START, END, used, s.name + "-own")
                    used.add(d.source_id)
                    self._say(d, self._owner(s.name, team, {}))
            elif roll < 0.5:  # scope-disjoint
                other = self.rng.choice([t for t in TEAMS if t != s.owner])
                for team, reg in ((s.owner, "EU"), (other, "APAC")):
                    d = self._pool_doc("services", START, END, used, s.name + "-own")
                    used.add(d.source_id)
                    self._say(d, self._owner(s.name, team, {"region": reg}))
            else:            # consistent paraphrase
                for _ in range(2):
                    d = self._pool_doc("services", START, END, used, s.name + "-own")
                    used.add(d.source_id)
                    self._say(d, self._owner(s.name, s.owner, {}))

    def _owner(self, svc: str, team: str, scope: dict) -> Statement:
        lead = {"EU": "In the EU, ", "APAC": "In APAC, "}.get(scope.get("region", ""), "")
        tail = self.rng.choice([" team", ""])
        verb = self.rng.choice(["owned", "maintained"])
        text = f"{lead}`{svc}` is {verb} by the {team}{tail}."
        return Statement(self._sid("st"), svc, "owner", team, scope, text, kind="owner", episode="owner")

    def _fill_to_size(self):
        while sum(1 + bool(d.__dict__.get("v2")) for d in self.docs.values()) < self.n_docs:
            dom = self.rng.choice(list(DOMAIN_TEAM))
            self._new_doc(dom, self._date(START, END))

    # ------------------------------------------------------------------ render
    def _render(self, d: Doc, statements: list[Statement], version: int) -> str:
        sections = SECTIONS[d.type]
        lines = [f"# {d.title}", "", f"Owner: {d.owner_team}. Effective {d.effective_date}."]
        if d.supersedes and version == 1:
            lines.append(f"This document replaces {self.docs[d.supersedes].title}.")
        buckets: dict[str, list[Statement]] = {s: [] for s in sections}
        for st in statements:
            buckets[self.rng.choice(sections)].append(st)
        content = "\n".join(lines) + "\n"
        for sec in sections:
            content += f"\n## {sec}\n\n"
            items: list[object] = list(buckets[sec])
            items += self.rng.sample(FILLER[d.type], k=min(len(FILLER[d.type]), self.rng.randint(1, 2)))
            self.rng.shuffle(items)
            for it in items:
                text = it.text if isinstance(it, Statement) else it
                if isinstance(it, Statement):
                    it.start = len(content)
                    it.end = it.start + len(text)
                content += text + "\n"
        content += "\n## Document control\n\n" + (LEGACY_FOOTER if d.legacy_footer else FOOTER) + "\n"
        return content

    def _render_all(self) -> list[dict]:
        out = []
        for d in self.docs.values():
            d.content = self._render(d, d.statements, 1)
            out.append({"source_id": d.source_id, "version": 1, "effective_date": d.effective_date, "content": d.content})
            if d.__dict__.get("v2"):
                eff = (date.fromisoformat(d.effective_date) + timedelta(days=self.rng.randint(120, 400))).isoformat()
                c2 = self._render(d, d.__dict__["v2"], 2)
                out.append({"source_id": d.source_id, "version": 2, "effective_date": eff, "content": c2})
                for st in d.__dict__["v2"]:
                    st.__dict__["effective_date"] = eff
        return out

    # ------------------------------------------------------------------ oracle
    def _oracle(self, versions: list[dict]) -> tuple[list[dict], list[dict]]:
        eff = {(v["source_id"], v["version"]): v["effective_date"] for v in versions}
        latest = {}
        for v in versions:
            latest[v["source_id"]] = max(latest.get(v["source_id"], 0), v["version"])
        conflicts, negatives = [], []
        groups: dict[tuple, list[Statement]] = {}
        for st in self.statements:
            groups.setdefault((st.entity, st.family if st.kind != "owner" else "owner"), []).append(st)
        for (_ent, fam), sts in groups.items():
            for a, b in combinations(sts, 2):
                if a.source == b.source:
                    if a.version != b.version:
                        negatives.append(self._label(a, b, "version_bump"))
                    continue
                a_live = a.version == latest[a.source]
                b_live = b.version == latest[b.source]
                if not (a_live and b_live):
                    continue
                da, db = eff[(a.source, a.version)], eff[(b.source, b.version)]
                rel = _scope_rel(a.scope, b.scope)
                if fam == "service-state":
                    if {a.kind, b.kind} == {"reference", "status"}:
                        ref = a if a.kind == "reference" else b
                        if ref.historical:
                            negatives.append(self._label(a, b, "historical_reference"))
                        else:
                            conflicts.append(self._label(a, b, "reference", da, db))
                    continue
                if a.value == b.value:
                    if a.text != b.text:
                        negatives.append(self._label(a, b, "paraphrase"))
                    continue
                if self.docs[b.source].supersedes == a.source or self.docs[a.source].supersedes == b.source:
                    negatives.append(self._label(a, b, "superseded"))
                    continue
                if rel == "disjoint":
                    negatives.append(self._label(a, b, "scope_disjoint"))
                    continue
                if rel == "overlap" and (a.precedence or b.precedence):
                    negatives.append(self._label(a, b, "precedence"))
                    continue
                if rel == "overlap":
                    t = "scope_overlap"
                elif abs((date.fromisoformat(da) - date.fromisoformat(db)).days) >= TEMPORAL_GAP_DAYS:
                    t = "temporal"
                else:
                    t = "value"
                conflicts.append(self._label(a, b, t, da, db))
        return conflicts, negatives

    def _label(self, a: Statement, b: Statement, kind: str, da: str = "", db: str = "") -> dict:
        lab = {"type": kind, "entity": a.entity,
               "a": {"source": a.source, "version": a.version, "start": a.start, "end": a.end, "text": a.text},
               "b": {"source": b.source, "version": b.version, "start": b.start, "end": b.end, "text": b.text}}
        if da:
            lab["owners"] = sorted({self.docs[a.source].owner_team, self.docs[b.source].owner_team})
            lab["impact"] = self._impact(a, b, da, db)
        return lab

    def _impact(self, a: Statement, b: Statement, da: str, db: str) -> int:
        sens = {"security": 1.0, "finance": 0.9, "hr": 0.7, "general": 0.3}
        s = max(sens.get(self.docs[a.source].sensitivity, .3), sens.get(self.docs[b.source].sensitivity, .3))
        pop = self.popularity.get(a.entity, 0.0)
        gap = min(1.0, abs((date.fromisoformat(da) - date.fromisoformat(db)).days) / 1095)
        z = 0.45 * pop + 0.35 * s + 0.2 * gap + self.rng.gauss(0, 0.06)
        return 3 if z > .62 else 2 if z > .48 else 1 if z > .34 else 0

    # ------------------------------------------------------------------ package
    def _package(self, versions: list[dict]) -> dict:
        ents = [e.id for e in self.catalog] + [s.name for s in self.services]
        self.rng.shuffle(ents)
        # Zipf-like popularity: drives the query log (reach) and labelled impact
        self.popularity = {e: 1 / (1 + i) ** 0.7 for i, e in enumerate(ents)}
        conflicts, negatives = self._oracle(versions)
        users, groups = self._people()
        queries = []
        for e in self.catalog:
            alias = self.rng.choice([e.canonical, *e.aliases])
            count = int(200 * self.popularity[e.id])
            gold = sorted({s.source for s in self.statements if s.entity == e.id})
            queries.append({"question": f"What is the {alias}?", "entity": e.id, "count": count, "gold_sources": gold})
        for s in self.services:
            gold = sorted({st.source for st in self.statements if st.entity == s.name and st.kind == "owner"})
            if gold:
                queries.append({"question": f"Which team owns {s.name}?", "entity": s.name,
                                "count": int(200 * self.popularity[s.name]), "gold_sources": gold})
        extraction_labels = [{"source": s.source, "version": s.version, "start": s.start, "end": s.end,
                              "entity": s.entity, "kind": s.kind, "text": s.text} for s in self.statements]
        sources = [{"id": d.source_id, "title": d.title, "type": d.type, "owner_team": d.owner_team,
                    "owner_ids": groups[d.owner_team], "access_groups": d.access_groups, "sensitivity": d.sensitivity,
                    "review_interval_days": d.review_interval_days, "last_reviewed": d.effective_date}
                   for d in self.docs.values()]
        versions.sort(key=lambda v: (v["effective_date"], v["source_id"], v["version"]))
        entities = [{"id": e.id, "canonical_name": e.canonical, "type": "attribute", "aliases": e.aliases[:e.seen_aliases - 1],
                     "predicate": e.predicate} for e in self.catalog]
        entities += [{"id": s.name, "canonical_name": s.name, "type": "service", "aliases": [], "predicate": "service"}
                     for s in self.services]
        case = {
            "id": f"{CORPUS_VERSION}-seed{self.seed}",
            "corpus_version": CORPUS_VERSION,
            "seed": self.seed,
            "documents": versions,
            "sources": sources,
            "users": users,
            "entities": entities,
            "all_aliases": {e.id: [e.canonical, *e.aliases] for e in self.catalog},
            "expected_conflicts": conflicts,
            "hard_negatives": negatives,
            "extraction_labels": extraction_labels,
            "queries": queries,
            "labels": {
                "conflicts_by_type": _count(conflicts), "negatives_by_type": _count(negatives),
                "documents": len(versions), "sources": len(sources), "statements": len(self.statements),
            },
        }
        case["checksum"] = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:16]
        return case

    def _people(self) -> tuple[list[dict], dict[str, list[str]]]:
        first = ["Ava", "Noah", "Mia", "Liam", "Zoe", "Arjun", "Sakura", "Omar", "Lena", "Diego", "Priya", "Kenji",
                 "Fatima", "Lucas", "Ines", "Tomas", "Hana", "Ravi", "Elif", "Jonas", "Amara", "Mateo", "Yara", "Felix"]
        last = ["Chen", "Okafor", "Silva", "Novak", "Haddad", "Kim", "Rossi", "Patel", "Berg", "Nakamura", "Mensah", "Garcia"]
        teams = sorted({d.owner_team for d in self.docs.values()})
        users, groups = [], {}
        i = 0
        for t in teams:
            slug = t.lower().replace(" ", "-")
            ids = []
            for _ in range(2):
                uid = f"u{i:03d}"
                users.append({"id": uid, "name": f"{first[i % len(first)]} {last[(i * 7) % len(last)]}", "groups": ["all-staff", slug],
                              "roles": ["owner"], "team": t})
                ids.append(uid)
                i += 1
            groups[t] = ids
        users += [
            {"id": "admin", "name": "Morgan Admin", "groups": ["all-staff"], "roles": ["admin", "ml"], "team": "Knowledge Platform"},
            {"id": "auditor", "name": "Riley Auditor", "groups": ["all-staff"], "roles": ["auditor"], "team": "Internal Audit"},
            {"id": "employee", "name": "Sam Employee", "groups": ["all-staff"], "roles": ["employee"], "team": "Sales"},
        ]
        return users, groups


def _tag(v: str) -> str:
    return v.upper() if len(v) <= 5 else v.capitalize()


def _scope_rel(a: dict, b: dict) -> str:
    if a == b:
        return "equal"
    for k in set(a) & set(b):
        if a[k] != b[k]:
            return "disjoint"
    return "overlap"


def _count(items: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in items:
        out[x["type"]] = out.get(x["type"], 0) + 1
    return dict(sorted(out.items()))


def generate(seed: int = 7, n_docs: int = 500) -> dict:
    return Generator(seed, n_docs).build()


def save(case: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        old = json.loads(p.read_text(encoding="utf-8"))
        if old.get("checksum") != case["checksum"]:
            raise FileExistsError(f"{p} exists with different content; benchmark cases are never edited in place")
        return p
    p.write_text(json.dumps(case, indent=1), encoding="utf-8")
    return p
