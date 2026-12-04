"""The Provenance engine: ingest -> extract -> canonicalize -> block -> compare
-> scope check -> score and route -> serve.

Detection is incremental. Claims are grouped into blocks by (entity, predicate)
and, inside a block, into *value groups* of claims that share a normalised
value, scope and flags. Comparisons run between value groups, not between raw
claims, so 400 copies of the same footer cost one comparison instead of 80,000.
Verdicts are then expanded to claim pairs, where per-instance rules
(supersession, same-source, dismissal) apply.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone

from .access import can_read, claim_view
from .canonical import EntityResolver
from .extract import Extractor, RuleExtractor, parse_sections, verify_span
from .judge import Comparator, CompareOptions, HeuristicJudge, Judge, Verdict, conflict_type, pair_hash
from .models import (OPEN_STATES, Action, AnswerRecord, Claim, Conflict, ConflictState, DecayItem, Decision,
                     DocumentVersion, Entity, Notification, Pair, Relation, Section, Source, SpanRef, SuppressionRule,
                     User, now, parse_date)
from .multilingual import MultilingualExtractor
from .normalize import Scope, scope_from_dict
from .platform import telemetry as tm
from .platform.guardrails import contains_mask, injection_findings, scrub
from .store import open_store

SENSITIVITY_WEIGHT = {"security": 1.0, "finance": 0.9, "legal": 0.9, "hr": 0.7, "general": 0.3}
CONFLICT_RELATIONS = {Relation.CONFLICT.value}


class OwnerRequired(ValueError):
    """CF-07: unowned sources block indexing."""


class Forbidden(PermissionError):
    pass


@dataclass
class PipelineOptions:
    blocking: bool = True
    scope_analysis: bool = True
    deterministic: bool = True
    template_filter: bool = True
    template_min_sources: int = 8          # a sentence in >= N sources is boilerplate
    severity_weights: dict = field(default_factory=lambda: {"reach": 0.45, "sensitivity": 0.35, "age": 0.20})
    immediate_threshold: float = 70.0
    judge_budget_per_doc: int = 25
    route: bool = True                     # build notifications (off for fast ablation runs)
    emit_metrics: bool = True              # off for offline benchmark runs, so dashboards show live traffic only


@dataclass
class IngestReport:
    source_id: str
    version_id: str
    skipped: bool
    claims: int = 0
    rejected: int = 0
    new_entities: int = 0
    conflicts_created: int = 0
    conflicts_closed: int = 0
    judge_calls: int = 0
    injection_rejected: int = 0
    language: str = "en"
    changed_entities: list[str] = field(default_factory=list)


def _id(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _norm_sentence(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


class Engine:
    def __init__(self, db_path: str = ":memory:", judge: Judge | None = None, extractor: Extractor | None = None,
                 options: PipelineOptions | None = None, today: date | None = None):
        self.store = open_store(db_path)
        self.options = options or PipelineOptions()
        self.extractor = extractor or MultilingualExtractor(RuleExtractor())
        self.judge = judge or HeuristicJudge(normalize=self.options.deterministic)
        self.comparator = Comparator(self.judge, CompareOptions(self.options.deterministic, self.options.scope_analysis))
        self.today = today
        self.users: dict[str, User] = {}
        self.sources: dict[str, Source] = {}
        self.versions: dict[str, DocumentVersion] = {}
        self.claims: dict[str, Claim] = {}
        self.entities: dict[str, Entity] = {}
        self.pairs: dict[str, Pair] = {}
        self.conflicts: dict[str, Conflict] = {}
        self.notifications: list[Notification] = []
        self.rules: dict[str, SuppressionRule] = {}
        self.feedback: list[dict] = []
        self.canon_embedder = None       # optional: embeddings in the ambiguous band (configure_canonicalization)
        self.canon_tie_breaker = None    # optional: LLM tie-break for the ambiguous band
        self.resolver = EntityResolver([])
        self.title_index: dict[str, str] = {}
        self.supersedes: dict[str, set[str]] = defaultdict(set)
        self.sentence_sources: dict[str, set[str]] = defaultdict(set)
        self.boilerplate: set[str] = set()
        # block key -> group key -> [claim ids]
        self.blocks: dict[tuple, dict[tuple, list[str]]] = defaultdict(lambda: defaultdict(list))
        self.group_verdicts: dict[tuple, Verdict] = {}
        self.conflict_by_pair: dict[frozenset, str] = {}
        self.dismissed: set[str] = set()
        self.scope_overrides: dict[str, dict] = {}
        self.reach: Counter[str] = Counter()
        self.entity_reach: Counter[str] = Counter()
        self.stats: Counter[str] = Counter()
        self.ingest_log: list[dict] = []
        self.digest_log: dict[str, str] = {}
        self.decision_log: list[dict] = []
        self.answers: dict[str, AnswerRecord] = {}
        # Questions are answered concurrently (under the API's shared lock), and each one logs an
        # answer and bumps reach counters; this mutex covers those writes and reads of the same data.
        self.answer_lock = threading.Lock()
        self.severity_feedback: dict[str, int] = {}   # conflict id -> owner-rated impact 0..3 (Phase 3 tuning)
        self.extraction_failures: list[dict] = []
        self.failures: dict = {}                       # failure loop cases (see failures.py)

    # ------------------------------------------------------------------ setup
    def clock(self) -> date:
        return self.today or datetime.now(timezone.utc).date()

    def add_user(self, user: User) -> None:
        self.users[user.id] = user
        self.store.put("user", user.id, asdict(user))

    def add_source(self, source: Source) -> None:
        if not source.owner_team or not source.owner_ids:
            raise OwnerRequired(f"source '{source.title}' has no owner; it cannot be indexed")
        self.sources[source.id] = source
        self.title_index[source.title.lower()] = source.id
        self.store.put("source", source.id, asdict(source))

    def configure_canonicalization(self, embedder=None, tie_breaker=None) -> None:
        """Enable embedding similarity and/or an LLM tie-break for ambiguous entity mentions."""
        self.canon_embedder, self.canon_tie_breaker = embedder, tie_breaker
        self.resolver.embedder, self.resolver.tie_breaker = embedder, tie_breaker

    def seed_entities(self, entities: list[Entity], dims: dict[str, str] | None = None) -> None:
        for e in entities:
            self.entities[e.id] = e
        self.resolver = EntityResolver(list(self.entities.values()), dims or {}, self.canon_embedder, self.canon_tie_breaker)
        self.store.put_many("entity", ((e.id, asdict(e)) for e in entities))
        self.store.put("meta", "resolver_dims", dict(self.resolver.dims))

    # ------------------------------------------------------------------ ingest
    def ingest(self, source_id: str, content: str, effective_date: str, snapshot: str = "") -> IngestReport:
        if source_id not in self.sources:
            raise OwnerRequired(f"unknown source {source_id}; register it with an owner first")
        src = self.sources[source_id]
        h = hashlib.sha256(content.encode()).hexdigest()
        with tm.span("ingest", source_id=source_id, sensitivity=src.sensitivity) as sp:
            report = self._ingest(src, source_id, content, effective_date, h, snapshot)
            sp.set_attribute("claims", report.claims)
            sp.set_attribute("conflicts_created", report.conflicts_created)
            sp.set_attribute("judge_calls", report.judge_calls)
        return report

    def _ingest(self, src: Source, source_id: str, content: str, effective_date: str, h: str, snapshot: str = "") -> IngestReport:
        # PII guardrail: personal data is masked before anything is extracted or stored
        scrubbed = scrub(content)
        if scrubbed.masked:
            self.stats["pii_masked_documents"] += 1
            content = scrubbed.text
        prev = [v for v in self.versions.values() if v.source_id == source_id]
        latest = max(prev, key=lambda v: v.version, default=None)
        if latest and latest.content_hash == h:
            return IngestReport(source_id, latest.id, True)
        calls_before = self.comparator.judge_calls
        version = DocumentVersion(_id("ver", source_id, h), source_id, (latest.version + 1) if latest else 1, content, h,
                                  effective_date, sections=parse_sections(content), snapshot=snapshot)
        report = IngestReport(source_id, version.id, False)
        before_entities = {c.entity_id for c in self.claims.values() if c.source_id == source_id and c.active} if latest else set()
        self.store.begin_batch()
        try:
            # older versions of the same source stop being active
            for v in prev:
                if v.status == "active":
                    v.status = "superseded"
                    self.store.put("version", v.id, asdict(v))
                    report.conflicts_closed += self._deactivate_claims(
                        [c.id for c in self.claims.values() if c.version_id == v.id and c.active],
                        reason=f"superseded by version {version.version} of {src.title}")
            self.versions[version.id] = version
            self.store.put("version", version.id, asdict(version))
            with tm.span("extract", extractor=getattr(self.extractor, "name", "?")):
                try:
                    result = self.extractor.extract(content, version.sections)
                except Exception as e:  # extraction failure is logged per source, never silently dropped
                    self.extraction_failures.append({"source_id": source_id, "version_id": version.id,
                                                     "error": f"{type(e).__name__}: {e}", "at": now()})
                    self.store.put("extraction_failure", version.id, self.extraction_failures[-1])
                    from .extract import ExtractionResult
                    result = ExtractionResult([], [], 0)
            version.language = getattr(self.extractor, "last_language", "en")
            report.language = version.language
            if src.language != version.language:
                src.language = version.language
                self.store.put("source", src.id, asdict(src))
            self.store.put("version", version.id, asdict(version))
            report.rejected = result.rejected
            for err in getattr(result, "failures", []) or []:
                self.extraction_failures.append({"source_id": source_id, "version_id": version.id, **err, "at": now()})
                self.store.put("extraction_failure", f"{version.id}:{len(self.extraction_failures)}", self.extraction_failures[-1])
            for title in result.supersedes_titles:
                sid = self.title_index.get(title.lower())
                if sid and sid != source_id:
                    self.supersedes[version.id].add(sid)
            if self.supersedes.get(version.id):
                self.store.put("supersedes", version.id, sorted(self.supersedes[version.id]))
            new_claims: list[Claim] = []
            for rc in result.claims:
                text = content[rc.start:rc.end]
                if not verify_span(content, rc.start, rc.end, text):
                    report.rejected += 1
                    continue
                if injection_findings(text):
                    # a sentence carrying instructions is untrusted: it never becomes a claim
                    report.rejected += 1
                    report.injection_rejected += 1
                    continue
                res = self.resolver.resolve(rc.subject, rc.predicate)
                eid = res.entity_id
                if not eid:
                    eid = self._new_entity(rc.subject, rc.predicate)
                    report.new_entities += 1
                section = rc.section
                retired_section = any(s.retired and s.heading == section for s in version.sections)
                span = SpanRef(version.id, rc.start, rc.end, text, section)
                cid = _id("clm", version.id, str(rc.start), rc.subject, rc.predicate)
                scope = rc.scope.as_dict()
                override = self.scope_overrides.get(self._span_key(source_id, text, rc.subject))
                if override is not None:
                    scope = override
                extra = dict(rc.extra, resolution=res.method)
                if contains_mask(text):
                    extra["masked"] = True  # masked values never enter numeric comparison
                claim = Claim(cid, version.id, source_id, rc.subject, eid, rc.predicate, asdict(rc.value), scope,
                              effective_date, span, active=not retired_section, extra=extra)
                self.claims[cid] = claim
                new_claims.append(claim)
                self.sentence_sources[_norm_sentence(text)].add(source_id)
            report.claims = len(new_claims)
            if self.options.template_filter:
                report.conflicts_closed += self._refresh_boilerplate(new_claims)
            self.store.put_many("claim", ((c.id, asdict(c)) for c in new_claims))
            before = len(self.conflicts)
            with tm.span("detect", claims=len(new_claims)):
                for c in new_claims:
                    if c.active and not c.boilerplate and not c.extra.get("masked"):
                        self._detect(c)
            report.conflicts_created = len(self.conflicts) - before
        finally:
            self.store.end_batch()
        report.judge_calls = self.comparator.judge_calls - calls_before
        self.stats["documents"] += 1
        if self.options.emit_metrics:
            tm.DOCS.inc()
            tm.CLAIMS.inc(report.claims)
            tm.REJECTED.inc(report.rejected)
            tm.JUDGE.labels(self.judge.version).inc(report.judge_calls)
        self.stats["claims"] += report.claims
        self.stats["rejected_claims"] += report.rejected
        self.stats["judge_calls"] += report.judge_calls
        if report.judge_calls > self.options.judge_budget_per_doc:
            self.stats["judge_budget_exceeded"] += 1
        if latest:  # change event: which entities this new version touches differently (drives change impact)
            mine = [c for c in self.claims.values() if c.source_id == source_id]
            after_entities = {c.entity_id for c in mine if c.active}
            old_vals = {(c.entity_id, json.dumps(c.value, sort_keys=True)) for c in mine if c.version_id == latest.id}
            new_vals = {(c.entity_id, json.dumps(c.value, sort_keys=True)) for c in mine if c.version_id == version.id}
            report.changed_entities = sorted((before_entities ^ after_entities) | {e for e, _ in (new_vals ^ old_vals)})
        row = {"source_id": source_id, "version_id": version.id, "at": now(), **asdict(report)}
        self.ingest_log.append(row)
        self.store.put("ingest", version.id, row)
        return report

    def _span_key(self, source_id: str, text: str, subject: str) -> str:
        return hashlib.sha1(f"{source_id}|{_norm_sentence(text)}|{subject.lower()}".encode()).hexdigest()

    def _new_entity(self, subject: str, predicate: str) -> str:
        etype = "service" if predicate in ("owner", "status", "reference") else "attribute"
        e = Entity(_id("ent", subject.lower(), etype), subject, etype, [subject], review_state="pending_review")
        self.entities[e.id] = e
        self.resolver.add_entity(e)
        if etype == "service":
            self.resolver.dims[e.id] = "service"
        else:
            self.resolver.dims[e.id] = predicate
        self.store.put("entity", e.id, asdict(e))
        return e.id

    # ------------------------------------------------------------------ boilerplate
    def _refresh_boilerplate(self, new_claims: list[Claim]) -> int:
        closed = 0
        for c in new_claims:
            key = _norm_sentence(c.span.text)
            if key in self.boilerplate:
                c.boilerplate = True
                continue
            if len(self.sentence_sources[key]) >= self.options.template_min_sources:
                self.boilerplate.add(key)
                affected = [x for x in self.claims.values() if _norm_sentence(x.span.text) == key]
                for x in affected:
                    if not x.boilerplate:
                        x.boilerplate = True
                        self._remove_from_blocks(x)
                        self.store.put("claim", x.id, asdict(x))
                        closed += self._close_conflicts_for(x.id, ConflictState.SUPPRESSED, "template-filter",
                                                            "repeated boilerplate sentence")
        return closed

    # ------------------------------------------------------------------ detection
    @staticmethod
    def _family(predicate: str) -> str:
        return "service-state" if predicate in ("reference", "status") else predicate

    def _block_key(self, c: Claim) -> tuple:
        if self.options.blocking:
            return (c.entity_id, self._family(c.predicate))
        return ("*", self._family(c.predicate))

    @staticmethod
    def _group_key(c: Claim) -> tuple:
        v = c.val
        scope = tuple(sorted((k, tuple(sorted(vs))) for k, vs in c.scope.items()))
        flags = (bool(c.extra.get("precedence")), bool(c.extra.get("historical")), c.predicate)
        return (v.key(), scope, flags)

    def _detect(self, c: Claim) -> None:
        bk = self._block_key(c)
        block = self.blocks[bk]
        gk = self._group_key(c)
        for ok, members in list(block.items()):
            if ok == gk or not members:
                continue
            rep = self.claims[members[0]]
            vkey = (bk, min(gk, ok), max(gk, ok))
            verdict = self.group_verdicts.get(vkey)
            if verdict is None:
                verdict = self.comparator.compare(c, rep, {})
                self.group_verdicts[vkey] = verdict
                self.stats["group_comparisons"] += 1
            if verdict.relation not in CONFLICT_RELATIONS:
                continue
            for mid in members:
                self._maybe_conflict(c, self.claims[mid], verdict)
        block[gk].append(c.id)

    def _maybe_conflict(self, a: Claim, b: Claim, verdict: Verdict) -> None:
        if not (a.active and b.active) or a.source_id == b.source_id:
            return
        key = frozenset((a.id, b.id))
        if key in self.conflict_by_pair:
            return
        if a.source_id in self.supersedes.get(b.version_id, set()) or b.source_id in self.supersedes.get(a.version_id, set()):
            self.stats["superseded_pairs"] += 1
            return
        ph = pair_hash(a, b)
        if ph in self.dismissed:
            return
        first, second = sorted((a, b), key=lambda x: (x.effective_date, x.id))
        pair = Pair(_id("pair", first.id, second.id), first.id, second.id, verdict.relation, verdict.confidence,
                    verdict.reasons, verdict.cited, verdict.judge_version or "rules-v1", verdict.method)
        self.pairs[pair.id] = pair
        ctype = conflict_type(first, second)
        if "code" in (self.sources[first.source_id].type, self.sources[second.source_id].type):
            ctype = "code_vs_doc"
        sev, why = self.severity(first, second, ctype)
        owners = sorted(set(self.sources[first.source_id].owner_ids) | set(self.sources[second.source_id].owner_ids))
        conflict = Conflict(_id("cf", pair.id), pair.id, first.id, second.id, first.entity_id, ctype, sev, why, owners=owners)
        if self._was_previously_updated(conflict):
            conflict.state = ConflictState.REOPENED.value
        rule = self._matching_rule(first, second)
        if rule:
            conflict.state = ConflictState.SUPPRESSED.value
            conflict.suppressed_by = rule.id
        elif sev < self._threshold(conflict):
            conflict.state = ConflictState.SUPPRESSED.value
            conflict.suppressed_by = "threshold"
        self.conflicts[conflict.id] = conflict
        self.conflict_by_pair[key] = conflict.id
        self.store.put("pair", pair.id, asdict(pair))
        self.store.put("conflict", conflict.id, asdict(conflict))
        self._emit("conflict.created", conflict)
        if self.options.emit_metrics:
            tm.CONFLICTS.labels(ctype).inc()
        if conflict.state in OPEN_STATES and self.options.route:
            self._route(conflict)

    def _was_previously_updated(self, c: Conflict) -> bool:
        srcs = {self.claims[c.claim_a].source_id, self.claims[c.claim_b].source_id}
        for d in self.decision_log:
            if d["action"] != Action.UPDATE.value:
                continue
            old = self.conflicts.get(d["conflict_id"])
            if old and old.entity_id == c.entity_id and \
                    {self.claims[old.claim_a].source_id, self.claims[old.claim_b].source_id} == srcs:
                return True
        return False

    def _remove_from_blocks(self, c: Claim) -> None:
        block = self.blocks.get(self._block_key(c))
        if not block:
            return
        members = block.get(self._group_key(c))
        if members and c.id in members:
            members.remove(c.id)

    def _deactivate_claims(self, claim_ids: list[str], reason: str, actor: str = "system") -> int:
        closed = 0
        for cid in claim_ids:
            c = self.claims[cid]
            c.active = False
            self._remove_from_blocks(c)
            self.store.put("claim", c.id, asdict(c))
            closed += self._close_conflicts_for(cid, ConflictState.DECIDED, actor, reason)
        return closed

    def _close_conflicts_for(self, claim_id: str, state: ConflictState, actor: str, reason: str) -> int:
        n = 0
        for cf in self.conflicts.values():
            if claim_id in (cf.claim_a, cf.claim_b) and cf.state in OPEN_STATES | {ConflictState.DEFERRED.value}:
                if state == ConflictState.DECIDED:
                    self._append_decision(cf, actor, Action.UPDATE.value, reason, auto=True)
                cf.state = state.value
                cf.suppressed_by = actor if state == ConflictState.SUPPRESSED else cf.suppressed_by
                cf.resolved_at = now() if state == ConflictState.DECIDED else cf.resolved_at
                self.store.put("conflict", cf.id, asdict(cf))
                self._emit("conflict.resolved" if state == ConflictState.DECIDED else "conflict.updated", cf)
                n += 1
        return n

    # ------------------------------------------------------------------ severity (CF-06)
    def severity(self, a: Claim, b: Claim, ctype: str) -> tuple[float, list[str]]:
        w = self.options.severity_weights
        reach = self.reach[a.id] + self.reach[b.id] + self.entity_reach[a.entity_id]
        top = max(self.entity_reach.values(), default=0) or 1
        r = min(1.0, reach / top)
        sens_tags = [self.sources[a.source_id].sensitivity, self.sources[b.source_id].sensitivity]
        s = max(SENSITIVITY_WEIGHT.get(t, 0.3) for t in sens_tags)
        gap = abs((parse_date(a.effective_date) - parse_date(b.effective_date)).days)
        g = min(1.0, gap / 1095)
        score = 100 * (w["reach"] * r + w["sensitivity"] * s + w["age"] * g)
        why = []
        if reach:
            why.append(f"appears in {reach} answers in 30 days")
        else:
            why.append("not yet seen in answers")
        top = max(sens_tags, key=lambda t: SENSITIVITY_WEIGHT.get(t, 0.3))
        why.append(f"{top} source" + (f" with a {gap // 365}-year age gap" if gap >= 365 else f", {gap} days apart"))
        if ctype == "reference":
            why.append("live document points at a retired or renamed service")
        if ctype == "code_vs_doc":
            why.append("the repository's configuration disagrees with the documentation")
        return round(score, 1), why

    # ------------------------------------------------------------------ thresholds and weights (CF-12, CF-06)
    def _threshold(self, cf: Conflict) -> float:
        """The more permissive side's threshold applies, so neither owner misses a conflict they asked to see."""
        a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
        return min(self.sources[a.source_id].severity_threshold, self.sources[b.source_id].severity_threshold)

    def set_source_threshold(self, source_id: str, threshold: float, actor_id: str) -> dict:
        """Logged and reversible: lowering the threshold reopens what it suppressed."""
        actor = self.users.get(actor_id)
        src = self.sources[source_id]
        if not actor or not ("admin" in actor.roles or actor_id in src.owner_ids):
            raise Forbidden("only admins or the source owner set severity thresholds")
        if not 0 <= threshold <= 100:
            raise ValueError("threshold must be between 0 and 100")
        old = src.severity_threshold
        src.severity_threshold = float(threshold)
        self.store.put("source", src.id, asdict(src))
        self.store.audit(actor_id, "threshold.set", {"source_id": source_id, "from": old, "to": threshold}, now())
        suppressed = reopened = 0
        for cf in self.conflicts.values():
            a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
            if source_id not in (a.source_id, b.source_id):
                continue
            t = self._threshold(cf)
            if cf.state in OPEN_STATES and cf.severity < t:
                cf.state, cf.suppressed_by = ConflictState.SUPPRESSED.value, "threshold"
                suppressed += 1
            elif cf.state == ConflictState.SUPPRESSED.value and cf.suppressed_by == "threshold" and cf.severity >= t:
                cf.state, cf.suppressed_by = ConflictState.OPEN.value, ""
                reopened += 1
                if self.options.route and not any(n.conflict_id == cf.id for n in self.notifications):
                    self._route(cf)
            else:
                continue
            self.store.put("conflict", cf.id, asdict(cf))
            self._emit("conflict.updated", cf)
        return {"source_id": source_id, "threshold": threshold, "suppressed": suppressed, "reopened": reopened}

    def set_severity_weights(self, weights: dict, actor_id: str) -> dict:
        actor = self.users.get(actor_id)
        if not actor or "admin" not in actor.roles:
            raise Forbidden("only admins change severity weights")
        keys = {"reach", "sensitivity", "age"}
        if set(weights) != keys or any(float(v) < 0 for v in weights.values()) or abs(sum(map(float, weights.values())) - 1) > 1e-6:
            raise ValueError("weights need reach, sensitivity and age, non-negative, summing to 1")
        old = dict(self.options.severity_weights)
        self.options.severity_weights = {k: float(v) for k, v in weights.items()}
        self.store.put("meta", "severity_weights", self.options.severity_weights)
        self.store.audit(actor_id, "severity.weights", {"from": old, "to": self.options.severity_weights}, now())
        self.rescore()
        return self.options.severity_weights

    def rate_impact(self, conflict_id: str, actor_id: str, impact: int) -> None:
        """Owner feedback on how much a conflict matters (0 none .. 3 critical); used to tune severity weights."""
        cf = self.conflicts[conflict_id]
        if actor_id not in cf.owners:
            raise Forbidden("only an owner of either side rates impact")
        if impact not in (0, 1, 2, 3):
            raise ValueError("impact is 0, 1, 2 or 3")
        self.severity_feedback[conflict_id] = impact
        self.store.put("impact_rating", conflict_id, {"conflict_id": conflict_id, "impact": impact, "by": actor_id, "at": now()})

    def tune_severity_weights(self, labels: dict[str, int] | None = None, step: float = 0.05, k: int = 10) -> dict:
        """Grid search over the weight simplex that maximises NDCG@k against impact labels.

        Labels default to owner impact ratings. Returns the best weights and the
        NDCG before and after; it does not apply them (an admin does, explicitly).
        """
        labels = labels if labels is not None else dict(self.severity_feedback)
        ids = [c for c in labels if c in self.conflicts]
        if len(ids) < 5:
            raise ValueError("need at least 5 impact ratings to tune severity weights")
        parts = [self._severity_parts(self.conflicts[c]) for c in ids]

        def ndcg(w) -> float:
            scores = [w["reach"] * r + w["sensitivity"] * s + w["age"] * g for r, s, g in parts]
            order = sorted(range(len(ids)), key=lambda i: -scores[i])[:k]
            dcg = sum((2 ** labels[ids[i]] - 1) / math.log2(n + 2) for n, i in enumerate(order))
            ideal = sorted((2 ** labels[c] - 1 for c in ids), reverse=True)[:k]
            idcg = sum(g / math.log2(n + 2) for n, g in enumerate(ideal))
            return dcg / idcg if idcg else 0.0

        n = int(round(1 / step))
        best, best_score = None, -1.0
        for i in range(n + 1):
            for j in range(n + 1 - i):
                w = {"reach": i * step, "sensitivity": j * step, "age": round(1 - (i + j) * step, 10)}
                s = ndcg(w)
                if s > best_score + 1e-12:
                    best, best_score = w, s
        return {"current": dict(self.options.severity_weights), "current_ndcg": round(ndcg(self.options.severity_weights), 3),
                "best": {k2: round(v, 3) for k2, v in best.items()}, "best_ndcg": round(best_score, 3), "labels": len(ids)}

    def _severity_parts(self, cf: Conflict) -> tuple[float, float, float]:
        a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
        reach = self.reach[a.id] + self.reach[b.id] + self.entity_reach[a.entity_id]
        top = max(self.entity_reach.values(), default=0) or 1
        s = max(SENSITIVITY_WEIGHT.get(self.sources[c.source_id].sensitivity, 0.3) for c in (a, b))
        gap = abs((parse_date(a.effective_date) - parse_date(b.effective_date)).days)
        return min(1.0, reach / top), s, min(1.0, gap / 1095)

    def record_query_log(self, entity_counts: dict[str, int]) -> None:
        """Reach signal: how often each entity's claims surface in answers."""
        self.entity_reach.update(entity_counts)

    def rescore(self) -> None:
        for cf in self.conflicts.values():
            a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
            cf.severity, cf.severity_explanation = self.severity(a, b, cf.type)
        self.store.put_many("conflict", ((c.id, asdict(c)) for c in self.conflicts.values()))
        self.store.put("meta", "reach", {"claims": dict(self.reach), "entities": dict(self.entity_reach)})

    # ------------------------------------------------------------------ routing (CF-07, CF-10, CF-13)
    def conflict_view(self, conflict_id: str, user: User) -> dict:
        cf = self.conflicts[conflict_id]
        a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
        names = {u.id: u.name for u in self.users.values()}
        va = claim_view(user, a, self.sources[a.source_id], names)
        vb = claim_view(user, b, self.sources[b.source_id], names)
        pair = self.pairs[cf.pair_id]
        reasons = pair.reasons if not (va["redacted"] or vb["redacted"]) else ["values differ (details hidden: you cannot read one side)"]
        ent = self.entities.get(cf.entity_id)
        return {
            "id": cf.id, "type": cf.type, "state": cf.state, "severity": cf.severity,
            "severity_explanation": cf.severity_explanation, "entity": ent.canonical_name if ent else cf.entity_id,
            "entity_id": cf.entity_id, "created_at": cf.created_at, "resolved_at": cf.resolved_at,
            "defer_until": cf.defer_until, "a": va, "b": vb, "relation": pair.relation, "confidence": pair.confidence,
            "reasons": reasons, "method": pair.method, "judge_version": pair.judge_version, "owners": cf.owners,
            "redacted": va["redacted"] or vb["redacted"],
            "decisions": [d for d in self.decision_log if d["conflict_id"] == cf.id],
        }

    def _route(self, cf: Conflict) -> None:
        immediate = cf.severity >= self.options.immediate_threshold
        for uid in cf.owners:
            user = self.users.get(uid)
            if not user:
                continue
            body = self.conflict_view(cf.id, user)
            body.pop("decisions", None)
            n = Notification(_id("ntf", cf.id, uid), cf.id, uid, "immediate" if immediate else "digest",
                             body["redacted"], body, now() if immediate else "")
            self.notifications.append(n)
            self.store.put("notification", n.id, asdict(n))

    def run_digests(self, on: date | None = None) -> list[dict]:
        """CF-13: at most one digest per user per day; users who chose weekly get one every 7 days."""
        today = on or self.clock()
        day = today.isoformat()
        out = []
        by_user: dict[str, list[Notification]] = defaultdict(list)
        for n in self.notifications:
            if n.channel == "digest" and not n.sent_at and self.conflicts[n.conflict_id].state in OPEN_STATES:
                by_user[n.recipient_id].append(n)
        for uid, items in by_user.items():
            last = self.digest_log.get(uid)
            if last == day:
                continue
            u = self.users.get(uid)
            if u and u.digest == "weekly" and last and (today - parse_date(last)).days < 7:
                continue
            did = _id("dig", uid, day)
            for n in items:
                n.sent_at, n.digest_id = now(), did
            self.digest_log[uid] = day
            self.store.put("meta", "digest_log", self.digest_log)
            self.store.put_many("notification", ((n.id, asdict(n)) for n in items))
            items.sort(key=lambda n: -self.conflicts[n.conflict_id].severity)
            out.append({"id": did, "recipient": uid, "day": day, "conflicts": [n.body for n in items]})
        return out

    # ------------------------------------------------------------------ decisions (CF-08)
    def set_digest(self, user_id: str, frequency: str) -> None:
        if frequency not in ("daily", "weekly"):
            raise ValueError("digest frequency is daily or weekly")
        u = self.users[user_id]
        u.digest = frequency
        self.store.put("user", u.id, asdict(u))

    def decide(self, conflict_id: str, actor_id: str, action: str, reason: str = "", target_claim: str = "",
               scope_note: dict | None = None, defer_days: int = 14, suggestion_id: str = "") -> Decision:
        cf = self.conflicts[conflict_id]
        actor = self.users.get(actor_id)
        if not actor or actor_id not in cf.owners:
            raise Forbidden("only an owner of either side may decide")
        action = Action(action).value
        changes_source = action in (Action.RETIRE.value, Action.UPDATE.value, Action.SCOPE_CLARIFY.value)
        if changes_source and not reason.strip():
            raise ValueError("a reason is required when the decision changes a source")
        reason = scrub_pii(reason)
        tm.DECISIONS.labels(action).inc()
        before = sorted({self.claims[cf.claim_a].version_id, self.claims[cf.claim_b].version_id})
        if action == Action.RETIRE.value:
            if target_claim not in (cf.claim_a, cf.claim_b):
                raise ValueError("target_claim must be one side of the conflict")
            self._retire_section(target_claim)
        elif action == Action.SCOPE_CLARIFY.value:
            if target_claim not in (cf.claim_a, cf.claim_b) or not scope_note:
                raise ValueError("scope clarify needs target_claim and scope_note")
            self._apply_scope(target_claim, scope_note)
        elif action == Action.NOT_CONFLICT.value:
            a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
            self.dismissed.add(pair_hash(a, b))
            fid = _id("fb", cf.id)
            # dataset discipline: one in five feedback examples is double-labelled (deterministic by id)
            double = int(hashlib.sha1(fid.encode()).hexdigest(), 16) % 5 == 0
            self.feedback.append({"id": fid, "conflict_id": cf.id, "label": "not_a_conflict",
                                  "actor": actor_id, "reason": reason, "status": "proposed", "created_at": now(),
                                  "spans": [a.span.text, b.span.text], "double_label": double, "reviews": []})
            self.store.put("feedback", fid, self.feedback[-1])
        if suggestion_id and suggestion_id not in {s for s in self.suggestion_ids(cf.id)}:
            raise ValueError("suggestion_id does not belong to this conflict")
        d = self._append_decision(cf, actor_id, action, reason, target_claim=target_claim,
                                  scope_note=json.dumps(scope_note, sort_keys=True) if scope_note else "",
                                  versions_before=before, suggestion_id=suggestion_id)
        if action == Action.DEFER.value:
            cf.state = ConflictState.DEFERRED.value
            cf.defer_until = (self.clock() + timedelta(days=defer_days)).isoformat()
        else:
            cf.state = ConflictState.DECIDED.value
            cf.resolved_at = now()
        self.store.put("conflict", cf.id, asdict(cf))
        self._emit("conflict.resolved" if cf.state == ConflictState.DECIDED.value else "conflict.updated", cf)
        return d

    def suggestion_ids(self, conflict_id: str) -> list[str]:
        return [r["id"] for r in self.store.all("suggestion") if r["conflict_id"] == conflict_id]

    def _append_decision(self, cf: Conflict, actor: str, action: str, reason: str, auto: bool = False,
                         target_claim: str = "", scope_note: str = "", versions_before: list[str] | None = None,
                         suggestion_id: str = "") -> Decision:
        n = len(self.decision_log)
        d = Decision(_id("dec", cf.id, str(n), action), cf.id, actor, action, reason, now(), target_claim, scope_note,
                     versions_before or sorted({self.claims[cf.claim_a].version_id, self.claims[cf.claim_b].version_id}),
                     [], suggestion_id)
        if target_claim:
            d.versions_after = [self.claims[target_claim].version_id + "#retired" if action == Action.RETIRE.value
                                else self.claims[target_claim].version_id]
        self.store.append_decision(asdict(d))
        self.decision_log.append(asdict(d))
        return d

    def _retire_section(self, claim_id: str) -> None:
        """J1: the section is marked retired and the version re-indexed."""
        c = self.claims[claim_id]
        v = self.versions[c.version_id]
        for s in v.sections:
            if s.heading == c.span.section:
                s.retired = True
        self.store.put("version", v.id, asdict(v))
        ids = [x.id for x in self.claims.values() if x.version_id == v.id and x.span.section == c.span.section and x.active]
        self._deactivate_claims(ids, reason=f"section '{c.span.section}' retired by owner", actor="system")

    def _apply_scope(self, claim_id: str, scope_note: dict) -> None:
        c = self.claims[claim_id]
        self._remove_from_blocks(c)
        c.scope = {k: list(v) if isinstance(v, (list, tuple, set)) else [v] for k, v in scope_note.items()}
        key = self._span_key(c.source_id, c.span.text, c.subject)
        self.scope_overrides[key] = c.scope
        self.store.put("scope_override", key, c.scope)
        self.store.put("claim", c.id, asdict(c))
        self.blocks[self._block_key(c)][self._group_key(c)].append(c.id)

    def tick(self) -> int:
        """Deferred conflicts reappear after their period, not on every ingest."""
        n = 0
        for cf in self.conflicts.values():
            if cf.state == ConflictState.DEFERRED.value and cf.defer_until and cf.defer_until <= self.clock().isoformat():
                cf.state = ConflictState.REOPENED.value
                self.store.put("conflict", cf.id, asdict(cf))
                self._emit("conflict.updated", cf)
                n += 1
        return n

    # ------------------------------------------------------------------ suppression (CF-12)
    def add_rule(self, rule: SuppressionRule) -> int:
        actor = self.users.get(rule.created_by)
        if not actor or "admin" not in actor.roles:
            raise Forbidden("only admins create suppression rules")
        re.compile(rule.pattern)
        self.rules[rule.id] = rule
        self.store.put("rule", rule.id, asdict(rule))
        self.store.audit(rule.created_by, "rule.create", asdict(rule), now())
        n = 0
        for cf in self.conflicts.values():
            if cf.state in OPEN_STATES and self._rule_applies(rule, self.claims[cf.claim_a], self.claims[cf.claim_b]):
                cf.state, cf.suppressed_by = ConflictState.SUPPRESSED.value, rule.id
                self.store.put("conflict", cf.id, asdict(cf))
                n += 1
        return n

    def remove_rule(self, rule_id: str, actor_id: str) -> int:
        rule = self.rules[rule_id]
        rule.active = False
        self.store.put("rule", rule.id, asdict(rule))
        self.store.audit(actor_id, "rule.remove", {"id": rule_id}, now())
        n = 0
        for cf in self.conflicts.values():
            if cf.state == ConflictState.SUPPRESSED.value and cf.suppressed_by == rule_id:
                cf.state, cf.suppressed_by = ConflictState.OPEN.value, ""
                self.store.put("conflict", cf.id, asdict(cf))
                n += 1
        return n

    def _matching_rule(self, a: Claim, b: Claim) -> SuppressionRule | None:
        return next((r for r in self.rules.values() if self._rule_applies(r, a, b)), None)

    def _rule_applies(self, r: SuppressionRule, a: Claim, b: Claim) -> bool:
        if not r.active or (r.expires_at and r.expires_at < self.clock().isoformat()):
            return False
        rx = re.compile(r.pattern, re.I)
        hit = any((not r.source_id or c.source_id == r.source_id) and (rx.search(c.span.text) or rx.search(c.span.section or ""))
                  for c in (a, b))
        if not hit:
            return False
        high = any(self.sources[c.source_id].sensitivity in ("security", "finance", "legal", "hr") for c in (a, b))
        return not high or bool(r.approved_by)  # high-sensitivity suppression needs approval

    # ------------------------------------------------------------------ decay (CF-11)
    def decay(self) -> list[DecayItem]:
        today = self.clock()
        latest: dict[str, DocumentVersion] = {}
        for v in self.versions.values():
            if v.status == "active":
                latest[v.source_id] = v
        entities_by_source: dict[str, set[str]] = defaultdict(set)
        sources_by_entity: dict[str, set[str]] = defaultdict(set)
        for c in self.claims.values():
            if c.active and not c.boilerplate:
                entities_by_source[c.source_id].add(c.entity_id)
                sources_by_entity[c.entity_id].add(c.source_id)
        items = []
        for sid, src in self.sources.items():
            if sid not in latest:
                continue
            reviewed = parse_date(src.last_reviewed or latest[sid].effective_date)
            due = reviewed + timedelta(days=src.review_interval_days)
            if due >= today:
                continue
            related = {o for e in entities_by_source[sid] for o in sources_by_entity[e]} - {sid}
            changed = sorted(o for o in related if o in latest and parse_date(latest[o].effective_date) > reviewed)
            if not changed:
                continue
            overdue = (today - due).days
            reasons = [f"review overdue by {overdue} days (interval {src.review_interval_days} days)",
                       f"{len(changed)} related source(s) changed since last review"]
            claims = [c.id for c in self.claims.values() if c.source_id == sid and c.active and not c.boilerplate]
            items.append(DecayItem(_id("dcy", sid), sid, reasons, overdue, changed, claims))
        items.sort(key=lambda d: -d.overdue_days)
        return items

    # ------------------------------------------------------------------ queries
    def open_conflicts(self) -> list[Conflict]:
        return [c for c in self.conflicts.values() if c.state in OPEN_STATES]

    def conflicts_for_claims(self, claim_ids: set[str]) -> list[Conflict]:
        return [c for c in self.open_conflicts() if c.claim_a in claim_ids or c.claim_b in claim_ids]

    def timeline(self, entity_id: str, user: User) -> list[dict]:
        names = {u.id: u.name for u in self.users.values()}
        rows = []
        for c in sorted((c for c in self.claims.values() if c.entity_id == entity_id and not c.boilerplate),
                        key=lambda c: (c.effective_date, c.id)):
            v = claim_view(user, c, self.sources[c.source_id], names)
            v["active"] = c.active
            v["predicate"] = c.predicate
            v["open_conflicts"] = [x.id for x in self.conflicts_for_claims({c.id})]
            rows.append(v)
        return rows

    def export_decisions(self, user: User, source_id: str = "", since: str = "", until: str = "") -> list[dict]:
        if not {"auditor", "admin"} & set(user.roles):
            raise Forbidden("auditor role required")
        rows = []
        for d in self.decision_log:
            cf = self.conflicts.get(d["conflict_id"])
            if not cf:
                continue
            a, b = self.claims[cf.claim_a], self.claims[cf.claim_b]
            if source_id and source_id not in (a.source_id, b.source_id):
                continue
            if since and d["created_at"] < since or until and d["created_at"] > until:
                continue
            sa, sb = self.sources[a.source_id], self.sources[b.source_id]
            rows.append({
                "decision_id": d["id"], "conflict_id": cf.id, "conflict_type": cf.type,
                "entity": self.entities[cf.entity_id].canonical_name if cf.entity_id in self.entities else cf.entity_id,
                "claim_a": a.span.text if can_read(user, sa) else "[restricted]",
                "claim_b": b.span.text if can_read(user, sb) else "[restricted]",
                "source_a": sa.id, "source_b": sb.id, "action": d["action"],
                "owner": d["actor_id"], "timestamp": d["created_at"], "reason": d["reason"],
                "versions_before": ";".join(d["versions_before"]), "versions_after": ";".join(d["versions_after"]),
            })
        return rows

    # ------------------------------------------------------------------ answer log and online evaluation
    def record_answer(self, question: str, user_id: str, entity_ids: list[str], conflict_ids: list[str]) -> AnswerRecord:
        with self.answer_lock:
            rec = AnswerRecord(_id("ans", question, user_id, now(), str(len(self.answers))), question, user_id,
                               sorted(entity_ids), list(conflict_ids))
            self.answers[rec.id] = rec
            self.store.put("answer", rec.id, asdict(rec))
        return rec

    def answers_snapshot(self) -> list[AnswerRecord]:
        with self.answer_lock:
            return list(self.answers.values())

    def answer_feedback(self, answer_id: str, user_id: str, helpful: bool, comment: str = "") -> AnswerRecord:
        rec = self.answers[answer_id]
        if rec.user_id != user_id:
            raise Forbidden("only the person who asked can rate an answer")
        rec.helpful, rec.comment = bool(helpful), scrub_pii(comment)[:1000]
        self.store.put("answer", rec.id, asdict(rec))
        return rec

    def online_metrics(self, days: int = 30) -> dict:
        """Pilot metrics: resolution within 30 days, time to decision, correction rate, thumbs feedback."""
        def ts(s: str) -> datetime:
            return datetime.fromisoformat(s)
        conflicts = [c for c in self.conflicts.values() if c.suppressed_by != "template-filter"]
        decided = [c for c in conflicts if c.state == ConflictState.DECIDED.value and c.resolved_at]
        hours = sorted((ts(c.resolved_at) - ts(c.created_at)).total_seconds() / 3600 for c in decided)
        within = [h for h in hours if h <= 24 * 30]
        flagged = [c for c in conflicts if c.state != ConflictState.SUPPRESSED.value]
        owner_decisions = [d for d in self.decision_log if d["actor_id"] != "system"]
        outcomes = Counter(d["action"] for d in owner_decisions)
        rated = [a for a in self.answers_snapshot() if a.helpful is not None]
        return {
            "flagged": len(flagged), "resolved": len(decided),
            "resolved_within_30_days_share": round(len(within) / max(1, len(flagged)), 3),
            "median_hours_to_decision": round(hours[len(hours) // 2], 2) if hours else None,
            "decision_outcomes": dict(outcomes),
            # owners saying "not a conflict" is the online false-positive signal
            "correction_rate": round(outcomes.get(Action.NOT_CONFLICT.value, 0) / max(1, len(owner_decisions)), 3),
            "answers": len(self.answers), "answers_rated": len(rated),
            "thumbs_up_rate": round(sum(a.helpful for a in rated) / len(rated), 3) if rated else None,
            "suppressed_share": round(sum(c.state == ConflictState.SUPPRESSED.value for c in conflicts) / max(1, len(conflicts)), 3),
        }

    # ------------------------------------------------------------------ change impact (roadmap)
    def impact(self, user: User, source_id: str = "", entity_id: str = "", days: int = 30) -> dict:
        """When a policy changes: which downstream documents and recent answers depend on it."""
        if source_id:
            entities = {c.entity_id for c in self.claims.values() if c.source_id == source_id and c.active and not c.boilerplate}
        elif entity_id:
            entities = {entity_id}
        else:
            raise ValueError("give source_id or entity_id")
        src = self.sources.get(source_id)
        title = src.title.lower() if src else ""
        deps: dict[str, dict] = {}
        for c in self.claims.values():
            if c.active and not c.boilerplate and c.entity_id in entities and c.source_id != source_id:
                d = deps.setdefault(c.source_id, {"entities": set(), "mentions_title": False})
                d["entities"].add(c.entity_id)
        if title:
            for v in self.versions.values():
                if v.status == "active" and v.source_id != source_id and title in v.content.lower():
                    deps.setdefault(v.source_id, {"entities": set(), "mentions_title": False})["mentions_title"] = True
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        answers = [a for a in self.answers_snapshot() if a.created_at >= cutoff and set(a.entity_ids) & entities]
        docs = []
        for sid, d in deps.items():
            s = self.sources[sid]
            readable = can_read(user, s)
            docs.append({"source_id": sid if readable else "", "title": s.title if readable else f"[restricted {s.type}]",
                         "owner_team": s.owner_team, "type": s.type, "redacted": not readable,
                         "shared_entities": sorted(self.entities[e].canonical_name for e in d["entities"] if e in self.entities),
                         "mentions_title": d["mentions_title"],
                         "open_conflicts": sum(1 for cf in self.open_conflicts() if cf.entity_id in d["entities"] and sid in
                                               (self.claims[cf.claim_a].source_id, self.claims[cf.claim_b].source_id))})
        docs.sort(key=lambda r: (-r["open_conflicts"], -len(r["shared_entities"])))
        return {"entities": sorted(self.entities[e].canonical_name for e in entities if e in self.entities),
                "downstream_documents": docs, "answers_last_days": len(answers), "days": days,
                "sample_questions": [a.question for a in answers[-5:]] if not src or can_read(user, src) else []}

    # ------------------------------------------------------------------ restore (hot start from the store)
    @classmethod
    def restore(cls, db_path: str, judge: Judge | None = None, extractor: Extractor | None = None,
                options: PipelineOptions | None = None, today: date | None = None) -> "Engine":
        """Rebuild working state from the database instead of re-ingesting documents.

        Reads every persisted object (users, sources, versions, claims, entities,
        pairs, conflicts, notifications, rules, decisions, feedback, overrides)
        and rebuilds the in-memory indices (blocks, value groups, dismissals,
        boilerplate). New documents ingested afterwards are compared against the
        restored claims exactly as if the engine had never stopped.
        """
        from .models import FailureCase
        eng = cls(db_path, judge=judge, extractor=extractor, options=options, today=today)
        st = eng.store
        for r in st.all("user"):
            eng.users[r["id"]] = User(**r)
        for r in st.all("source"):
            s = Source(**r)
            eng.sources[s.id] = s
            eng.title_index[s.title.lower()] = s.id
        for r in st.all("version"):
            r["sections"] = [Section(**x) for x in r.get("sections", [])]
            v = DocumentVersion(**r)
            eng.versions[v.id] = v
        meta = {r_id: body for r_id, body in _meta(st)}
        ents = [Entity(**r) for r in st.all("entity")]
        eng.entities = {e.id: e for e in ents}
        eng.resolver = EntityResolver(ents, meta.get("resolver_dims", {}))
        for r in st.all("claim"):
            r["span"] = SpanRef(**r["span"])
            c = Claim(**r)
            eng.claims[c.id] = c
            eng.sentence_sources[_norm_sentence(c.span.text)].add(c.source_id)
            if c.boilerplate:
                eng.boilerplate.add(_norm_sentence(c.span.text))
        for r in st.all("pair"):
            p = Pair(**r)
            eng.pairs[p.id] = p
        for r in st.all("conflict"):
            cf = Conflict(**r)
            eng.conflicts[cf.id] = cf
            eng.conflict_by_pair[frozenset((cf.claim_a, cf.claim_b))] = cf.id
        eng.notifications = sorted((Notification(**r) for r in st.all("notification")), key=lambda n: n.id)
        for r in st.all("rule"):
            eng.rules[r["id"]] = SuppressionRule(**r)
        for vid, sids in ((r_id, body) for r_id, body in _kind_with_ids(st, "supersedes")):
            eng.supersedes[vid] = set(sids)
        for key, scope in _kind_with_ids(st, "scope_override"):
            eng.scope_overrides[key] = scope
        eng.feedback = sorted(st.all("feedback"), key=lambda f: f["created_at"])
        eng.decision_log = st.decisions()
        for d in eng.decision_log:
            if d["action"] == Action.NOT_CONFLICT.value and d["conflict_id"] in eng.conflicts:
                cf = eng.conflicts[d["conflict_id"]]
                eng.dismissed.add(pair_hash(eng.claims[cf.claim_a], eng.claims[cf.claim_b]))
        eng.ingest_log = sorted(st.all("ingest"), key=lambda r: r["at"])
        eng.extraction_failures = st.all("extraction_failure")
        eng.answers = {r["id"]: AnswerRecord(**r) for r in st.all("answer")}
        eng.failures = {r["id"]: FailureCase(**r) for r in st.all("failure")}
        eng.severity_feedback = {r["conflict_id"]: r["impact"] for r in st.all("impact_rating")}
        if "severity_weights" in meta:
            eng.options.severity_weights = meta["severity_weights"]
        reach = meta.get("reach", {})
        eng.reach.update(reach.get("claims", {}))
        eng.entity_reach.update(reach.get("entities", {}))
        eng.digest_log = meta.get("digest_log", {})
        # blocks: active, non-boilerplate, unmasked claims, in ingestion order
        order = {v.id: (v.ingested_at, v.id) for v in eng.versions.values()}
        for c in sorted(eng.claims.values(), key=lambda c: (order.get(c.version_id, ("", "")), c.span.start)):
            if c.active and not c.boilerplate and not c.extra.get("masked"):
                eng.blocks[eng._block_key(c)][eng._group_key(c)].append(c.id)
        eng.stats.update({"documents": len(eng.ingest_log), "claims": len(eng.claims),
                          "rejected_claims": sum(r.get("rejected", 0) for r in eng.ingest_log),
                          "judge_calls": sum(r.get("judge_calls", 0) for r in eng.ingest_log), "restored": 1})
        return eng

    def _emit(self, kind: str, cf: Conflict) -> None:
        self.store.append_event(kind, {"conflict_id": cf.id, "state": cf.state, "type": cf.type,
                                       "severity": cf.severity, "entity_id": cf.entity_id}, now())


def _kind_with_ids(store, kind: str) -> list[tuple[str, object]]:
    return store.items(kind)


def _meta(store) -> list[tuple[str, object]]:
    return store.items("meta")


def scrub_pii(text: str) -> str:
    """Decision reasons are scanned for PII before storage."""
    return scrub(text).text
