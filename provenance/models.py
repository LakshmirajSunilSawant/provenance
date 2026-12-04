"""Domain objects. Field names follow the PRD data model."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from .normalize import Scope, Value, scope_from_dict


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Relation(str, Enum):
    CONSISTENT = "consistent"
    COMPATIBLE = "compatible"
    CONFLICT = "conflict"
    SUPERSEDED_BY_FIRST = "superseded-by-first"
    SUPERSEDED_BY_SECOND = "superseded-by-second"


class ConflictType(str, Enum):
    VALUE = "value"
    TEMPORAL = "temporal"
    REFERENCE = "reference"
    SCOPE_OVERLAP = "scope_overlap"
    CODE_VS_DOC = "code_vs_doc"        # Phase 4: repository configuration disagrees with documentation


class ConflictState(str, Enum):
    OPEN = "open"
    DECIDED = "decided"
    SUPPRESSED = "suppressed"
    DEFERRED = "deferred"
    REOPENED = "reopened"


class Action(str, Enum):
    RETIRE = "retire_one_side"
    UPDATE = "update_one_side"
    SCOPE_CLARIFY = "scope_clarify"
    NOT_CONFLICT = "not_a_conflict"
    DEFER = "defer"


OPEN_STATES = {ConflictState.OPEN.value, ConflictState.REOPENED.value}


@dataclass
class User:
    id: str
    name: str
    groups: list[str]
    roles: list[str] = field(default_factory=lambda: ["owner"])  # owner | admin | auditor | ml | steward
    team: str = ""
    digest: str = "daily"          # CF-13: daily | weekly digests for non-urgent conflicts
    email: str = ""                # matched against the sign-in proxy's header in proxy auth mode


@dataclass
class Source:
    id: str
    title: str
    type: str                      # policy | runbook | pricing | architecture | meeting
    owner_team: str
    owner_ids: list[str]
    access_groups: list[str]
    sensitivity: str = "general"   # general | finance | security | hr | legal
    review_interval_days: int = 365
    last_reviewed: str = ""
    status: str = "active"
    severity_threshold: float = 0.0  # CF-12: conflicts below this severity are suppressed (still counted)
    language: str = ""               # detected at ingest (en, es, fr, de)


@dataclass
class Section:
    heading: str
    start: int
    end: int
    retired: bool = False


@dataclass
class DocumentVersion:
    id: str
    source_id: str
    version: int
    content: str
    content_hash: str
    effective_date: str
    status: str = "active"         # active | superseded
    sections: list[Section] = field(default_factory=list)
    ingested_at: str = field(default_factory=now)
    snapshot: str = ""              # content address of the raw source bytes in the snapshot store
    language: str = "en"


@dataclass
class SpanRef:
    version_id: str
    start: int
    end: int
    text: str
    section: str = ""


@dataclass
class Claim:
    id: str
    version_id: str
    source_id: str
    subject: str                   # surface form as written
    entity_id: str
    predicate: str                 # amount | duration | rate | quantity | owner | status | reference
    value: dict                    # serialised Value
    scope: dict                    # dimension -> values
    effective_date: str
    span: SpanRef
    active: bool = True
    boilerplate: bool = False
    extra: dict = field(default_factory=dict)  # supersedes, replaced_by, historical, precedence

    @property
    def val(self) -> Value:
        return Value(**self.value)

    @property
    def scp(self) -> Scope:
        return scope_from_dict(self.scope)


@dataclass
class Entity:
    id: str
    canonical_name: str
    type: str
    aliases: list[str]
    review_state: str = "approved"  # approved | pending_review


@dataclass
class Pair:
    id: str
    claim_a: str
    claim_b: str
    relation: str
    confidence: float
    reasons: list[str]
    cited_spans: list[str]
    judge_version: str
    method: str                     # deterministic | judge | scope


@dataclass
class Conflict:
    id: str
    pair_id: str
    claim_a: str
    claim_b: str
    entity_id: str
    type: str
    severity: float
    severity_explanation: list[str]
    state: str = ConflictState.OPEN.value
    created_at: str = field(default_factory=now)
    resolved_at: str = ""
    defer_until: str = ""
    suppressed_by: str = ""
    owners: list[str] = field(default_factory=list)


@dataclass
class Decision:
    id: str
    conflict_id: str
    actor_id: str
    action: str
    reason: str
    created_at: str
    target_claim: str = ""
    scope_note: str = ""
    versions_before: list[str] = field(default_factory=list)
    versions_after: list[str] = field(default_factory=list)
    suggestion_id: str = ""         # CF-18: the suggestion the owner consulted, if any (never applied automatically)


@dataclass
class Notification:
    id: str
    conflict_id: str
    recipient_id: str
    channel: str
    redacted: bool
    body: dict
    sent_at: str
    digest_id: str = ""


@dataclass
class SuppressionRule:
    id: str
    pattern: str                    # regex on span text or section heading
    created_by: str
    expires_at: str
    source_id: str = ""             # empty = all sources
    reason: str = ""
    active: bool = True
    approved_by: str = ""


@dataclass
class DecayItem:
    id: str
    source_id: str
    reasons: list[str]
    overdue_days: int
    changed_related: list[str]
    claims: list[str]


@dataclass
class Suggestion:
    """CF-18: a drafted resolution. Always labelled as a suggestion; it cannot be applied without an owner decision."""
    id: str
    conflict_id: str
    proposed_action: str
    target_claim: str
    rationale: list[str]
    draft_text: str
    scope_note: dict
    confidence: float
    generated_by: str
    created_at: str = field(default_factory=now)
    label: str = "suggestion"


@dataclass
class AnswerRecord:
    """Answer log: drives reach, change impact and online evaluation (thumbs feedback)."""
    id: str
    question: str
    user_id: str
    entity_ids: list[str]
    conflict_ids: list[str]
    created_at: str = field(default_factory=now)
    helpful: bool | None = None
    comment: str = ""


@dataclass
class FailureCase:
    """Failure loop: capture, classify root cause, reproduce as a benchmark case, fix, rerun."""
    id: str
    description: str
    root_cause: str                 # extraction | canonicalization | retrieval | reranking | judge | routing | generation
    reported_by: str
    trace: dict
    created_at: str = field(default_factory=now)
    status: str = "open"            # open | reproduced | fixed
    benchmark_case: dict = field(default_factory=dict)


ROOT_CAUSES = ("extraction", "canonicalization", "retrieval", "reranking", "judge", "routing", "generation")


def to_dict(obj: Any) -> dict:
    return asdict(obj)


def parse_date(s: str) -> date:
    return date.fromisoformat(s[:10])
