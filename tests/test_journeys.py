"""PRD user journeys J1–J5. Each journey is a release test."""
from provenance.models import SuppressionRule
from provenance.qa import Answerer, verify_answer

from .conftest import find


def test_j1_owner_retires_older_side(engine):
    cf = find(engine, "laptop", "4 years", "3 years")[0]
    view = engine.conflict_view(cf.id, engine.users["alice"])
    assert not view["a"]["redacted"] and not view["b"]["redacted"]
    older = cf.claim_a  # sorted by effective date
    assert engine.claims[older].source_id == "handbook"
    engine.decide(cf.id, "bob", "retire_one_side", "superseded by the 2026 travel policy", target_claim=older)
    assert engine.conflicts[cf.id].state == "decided"
    d = engine.decision_log[-1]
    assert d["actor_id"] == "bob" and d["created_at"] and d["versions_after"][0].endswith("#retired")
    # section re-indexed as retired: no active claims left from it
    sec = engine.claims[older].span.section
    assert all(not c.active for c in engine.claims.values() if c.version_id == engine.claims[older].version_id and c.span.section == sec)
    assert any(s.retired for s in engine.versions[engine.claims[older].version_id].sections)


def test_j2_engineer_timeline_and_scope_clarify(engine):
    rows = engine.timeline("laptop", engine.users["bob"])
    dates = [r["effective_date"] for r in rows if not r["redacted"]]
    assert dates == sorted(dates) and len(rows) >= 4
    assert any(r["redacted"] for r in rows), "restricted claim appears as a reference, not text"
    cf = find(engine, "laptop", "4 years", "3 years")[0]
    engine.decide(cf.id, "bob", "scope_clarify", "teams own different regions", target_claim=cf.claim_a,
                  scope_note={"region": ["APAC"]})
    assert engine.conflicts[cf.id].state == "decided"


def test_j3_employee_sees_both_values_never_a_blend(engine):
    a = Answerer(engine).ask("What is the laptop refresh cycle?", engine.users["emp"])
    assert a.conflict and a.verified
    first = a.text.split(". ")[0].lower()
    assert "disagree" in first
    assert "4 years" in a.text and "3 years" in a.text
    assert any(cid in a.text for cid in a.conflict_ids)
    assert "2 years" not in a.text, "restricted value must not leak to an employee"
    # verifier rejects blended drafts
    assert verify_answer("The laptop refresh cycle is 3 years.", ["3 years", "4 years"], a.conflict_ids)


def test_j4_admin_reduces_noise_without_losing_recall(engine):
    before = {c.id for c in engine.open_conflicts()}
    n = engine.add_rule(SuppressionRule("r-footer", "ledger-v1", "admin", "2027-06-01", reason="runbook footer noise"))
    after = {c.id for c in engine.open_conflicts()}
    assert n and len(after) < len(before)
    suppressed = [c for c in engine.conflicts.values() if c.state == "suppressed"]
    assert all(c.suppressed_by == "r-footer" for c in suppressed)  # still counted, attributable, reversible


def test_j5_auditor_filters_and_exports(engine):
    cf = find(engine, "meal", "$75 per day", "USD 60 daily")[0]
    engine.decide(cf.id, "alice", "update_one_side", "handbook to be corrected to 75")
    rows = engine.export_decisions(engine.users["auditor"], source_id="travel")
    assert len(rows) == 1
    r = rows[0]
    for k in ("conflict_id", "claim_a", "claim_b", "action", "owner", "timestamp", "reason", "versions_before"):
        assert r[k]
    assert engine.export_decisions(engine.users["auditor"], source_id="runbook") == []
