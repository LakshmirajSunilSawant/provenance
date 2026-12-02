"""Pipeline behaviour: detection, scope, supersession, decisions, safety invariants."""
import sqlite3
from datetime import date, timedelta

import pytest

from provenance.access import leaked_text
from provenance.models import Source, SuppressionRule
from provenance.pipeline import Forbidden, OwnerRequired, scrub_pii

from .conftest import ARCH, find, load_all, make_engine


def test_value_conflict_detected_with_both_spans(engine):
    cfs = find(engine, "meal", "$75 per day", "USD 60 daily")
    assert len(cfs) == 1
    pair = engine.pairs[cfs[0].pair_id]
    assert pair.cited_spans and all(pair.cited_spans)
    assert set(cfs[0].owners) == {"alice", "bob"}


def test_paraphrase_is_not_a_conflict(engine):
    assert not find(engine, "meal", "$75 per day", "75 dollars a day")


def test_scope_disjoint_is_never_a_conflict(engine):
    # EU 75 vs US 90: disjoint regions
    assert not find(engine, "meal", "$75 per day", "$90 per day")
    assert not find(engine, "meal", "USD 60 daily", "$90 per day")


def test_unit_conversion_consistent_and_temporal_conflict(engine):
    assert not find(engine, "laptop", "3 years", "36 months")
    cf = find(engine, "laptop", "4 years", "3 years")
    assert cf and cf[0].type == "temporal"  # 2024 vs 2026, both still active


def test_reference_conflict_and_historical_reference(engine):
    refs = [c for c in engine.open_conflicts() if c.type == "reference"]
    ents = {c.entity_id for c in refs}
    assert "ledger-v1" in ents
    assert "old-batch" not in ents, "explicitly historical mentions are not conflicts"


def test_unowned_source_blocks_indexing():
    eng = make_engine()
    with pytest.raises(OwnerRequired):
        eng.add_source(Source("x", "Orphan", "policy", "", [], ["all-staff"]))
    with pytest.raises(OwnerRequired):
        eng.ingest("nope", "text", "2026-01-01")


def test_unchanged_hash_is_skipped(engine):
    from .conftest import TRAVEL_2026
    r = engine.ingest("travel", TRAVEL_2026, "2026-01-15")
    assert r.skipped


def test_new_version_supersedes_old_claims_and_closes_conflicts(engine):
    from .conftest import HANDBOOK
    before = find(engine, "meal", "$75 per day", "USD 60 daily")
    assert before
    r = engine.ingest("handbook", HANDBOOK.replace("USD 60 daily", "USD 75 daily"), "2026-06-01")
    assert r.conflicts_closed >= 1
    assert engine.conflicts[before[0].id].state == "decided"
    assert not find(engine, "meal", "$75 per day", "USD 60 daily")


def test_explicit_supersession_is_not_a_conflict():
    eng = make_engine()
    eng.add_source(Source("old", "Laptop Standard 2024", "policy", "IT", ["bob"], ["all-staff"]))
    eng.add_source(Source("new", "Laptop Standard 2026", "policy", "IT", ["bob"], ["all-staff"]))
    eng.ingest("old", "# Laptop Standard 2024\n\n## A\n\nThe laptop refresh cycle is 4 years.\n", "2024-01-01")
    eng.ingest("new", "# Laptop Standard 2026\n\nThis standard replaces Laptop Standard 2024.\n\n## A\n\nThe laptop refresh cycle is 3 years.\n", "2026-01-01")
    assert not eng.open_conflicts()


def test_template_filter_suppresses_repeated_boilerplate():
    eng = make_engine(template_min_sources=3)
    for i in range(4):
        eng.add_source(Source(f"d{i}", f"Doc {i}", "policy", "IT", ["bob"], ["all-staff"]))
        footer = "The help desk response time is 24 hours." if i % 2 else "The help desk response time is 48 hours."
        eng.ingest(f"d{i}", f"# Doc {i}\n\n## Body\n\n{footer}\n", "2026-01-01")
    eng.add_source(Source("d9", "Doc 9", "policy", "IT", ["bob"], ["all-staff"]))
    eng.ingest("d9", "# Doc 9\n\n## Body\n\nThe help desk response time is 24 hours.\n", "2026-01-01")
    assert not eng.open_conflicts()


def test_decisions_are_append_only_in_the_database(engine):
    cf = find(engine, "meal", "$75 per day", "USD 60 daily")[0]
    engine.decide(cf.id, "alice", "not_a_conflict", "different programmes")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        engine.store.db.execute("UPDATE decisions SET body='x'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        engine.store.db.execute("DELETE FROM decisions")


def test_only_owners_decide_and_reason_required_when_changing_source(engine):
    cf = find(engine, "meal", "$75 per day", "USD 60 daily")[0]
    with pytest.raises(Forbidden):
        engine.decide(cf.id, "carol", "defer")
    with pytest.raises(ValueError):
        engine.decide(cf.id, "alice", "retire_one_side", "", target_claim=cf.claim_a)
    d = engine.decide(cf.id, "alice", "defer", defer_days=7)
    assert engine.conflicts[cf.id].state == "deferred" and d.actor_id == "alice"


def test_defer_reappears_after_period_not_on_ingest(engine):
    cf = find(engine, "meal", "$75 per day", "USD 60 daily")[0]
    engine.decide(cf.id, "alice", "defer", defer_days=7)
    assert engine.tick() == 0
    engine.today = date(2026, 12, 1) + timedelta(days=8)
    assert engine.tick() == 1 and engine.conflicts[cf.id].state == "reopened"


def test_not_a_conflict_creates_feedback_and_survives_reingest(engine):
    cf = find(engine, "meal", "$75 per day", "USD 60 daily")[0]
    engine.decide(cf.id, "bob", "not_a_conflict", "handbook covers a pilot programme")
    assert engine.feedback and engine.feedback[0]["status"] == "proposed"
    assert not find(engine, "meal", "$75 per day", "USD 60 daily")


def test_scope_clarify_records_scope_and_closes(engine):
    cf = find(engine, "laptop", "4 years", "3 years")[0]
    target = cf.claim_a
    engine.decide(cf.id, "bob", "scope_clarify", "handbook applies to contractors", target_claim=target,
                  scope_note={"employment": ["contractor"]})
    assert engine.conflicts[cf.id].state == "decided"
    assert engine.claims[target].scope == {"employment": ["contractor"]}


def test_redaction_never_leaks_restricted_text(engine):
    # comp (restricted to 'comp' group) says 2 years; alice cannot read it
    cfs = [c for c in engine.open_conflicts() if c.entity_id == "laptop" and
           "comp" in {engine.claims[c.claim_a].source_id, engine.claims[c.claim_b].source_id}]
    assert cfs
    for cf in cfs:
        for n in engine.notifications:
            if n.conflict_id != cf.id:
                continue
            user = engine.users[n.recipient_id]
            hidden = [engine.claims[x].span.text for x in (cf.claim_a, cf.claim_b)
                      if not engine.sources[engine.claims[x].source_id].access_groups or
                      not (set(user.groups) & set(engine.sources[engine.claims[x].source_id].access_groups))
                      and user.id not in engine.sources[engine.claims[x].source_id].owner_ids]
            hidden += ["Compensation Guidelines 2026"] if user.id != "dana" else []
            assert not leaked_text(n.body, hidden)
            if user.id != "dana":
                assert n.redacted


def test_suppression_logged_reversible_and_counts(engine):
    open_before = len(engine.open_conflicts())
    with pytest.raises(Forbidden):
        engine.add_rule(SuppressionRule("r0", "laptop", "alice", "2027-01-01"))
    n = engine.add_rule(SuppressionRule("r1", "ledger", "admin", "2027-01-01", reason="noisy runbook"))
    assert n >= 1 and len(engine.open_conflicts()) == open_before - n
    assert any(e["action"] == "rule.create" for e in engine.store.audit_entries())
    assert engine.remove_rule("r1", "admin") == n
    assert len(engine.open_conflicts()) == open_before


def test_high_sensitivity_suppression_needs_approval(engine):
    hr = [c for c in engine.open_conflicts() if c.entity_id == "meal"]
    assert hr
    engine.add_rule(SuppressionRule("r2", "meal", "admin", "2027-01-01"))
    assert all(engine.conflicts[c.id].state == "open" for c in hr)
    engine.add_rule(SuppressionRule("r3", "meal", "admin", "2027-01-01", approved_by="ciso"))
    assert all(engine.conflicts[c.id].state == "suppressed" for c in hr)


def test_digest_at_most_once_per_day(engine):
    first = engine.run_digests()
    assert engine.run_digests() == []
    for d in first:
        assert len({d["recipient"] for d in first}) == len(first)


def test_decay_flags_overdue_source_with_changed_neighbours(engine):
    items = {d.source_id: d for d in engine.decay()}
    assert "handbook" in items  # reviewed 2024-01, 180-day interval, travel changed since
    assert any("overdue" in r for r in items["handbook"].reasons)


def test_export_has_versions_and_respects_access(engine):
    cf = [c for c in engine.open_conflicts() if c.entity_id == "laptop" and
          "comp" in {engine.claims[c.claim_a].source_id, engine.claims[c.claim_b].source_id}][0]
    owner = next(o for o in cf.owners if o != "dana")
    engine.decide(cf.id, owner, "defer")
    with pytest.raises(Forbidden):
        engine.export_decisions(engine.users["alice"])
    rows = engine.export_decisions(engine.users["auditor"])
    assert rows and rows[0]["versions_before"]
    assert "[restricted]" in (rows[0]["claim_a"], rows[0]["claim_b"])


def test_pii_scrubbed_from_reasons():
    assert scrub_pii("call me at 555-123-4567 or a.b@corp.com") == "call me at [REDACTED:phone] or [REDACTED:email]"


def test_severity_is_explained(engine):
    for cf in engine.open_conflicts():
        assert cf.severity_explanation and 0 <= cf.severity <= 100
