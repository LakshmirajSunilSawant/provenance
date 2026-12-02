"""Layer 1: deterministic unit tests (value normalisation, scope, spans, canonicalisation)."""
import pytest

from provenance.canonical import EntityResolver
from provenance.extract import RuleExtractor, parse_sections, verify_span
from provenance.models import Entity
from provenance.normalize import Scope, find_scope, find_values, values_equal


def v(text):
    vals = find_values(text)
    assert vals, text
    return vals[0].value


@pytest.mark.parametrize("a,b", [
    ("$75 per day", "USD 75 daily"), ("$75 per day", "75 dollars a day"), ("36 months", "3 years"),
    ("2 weeks", "14 days"), ("three years", "3 years"), ("120 minutes", "2 hours"), ("25 days per year", "25 days annually"),
    ("15%", "15 percent"), ("1,000 requests per minute", "1000 requests per minute"), ("$49 per seat per month", "USD 49 per user per month"),
])
def test_paraphrased_values_are_equal(a, b):
    assert values_equal(v(a), v(b))


@pytest.mark.parametrize("a,b", [("$75 per day", "$60 per day"), ("3 years", "4 years"), ("15%", "20%"), ("2 weeks", "10 days")])
def test_different_values_differ(a, b):
    assert not values_equal(v(a), v(b))


def test_rate_basis_and_currency_are_respected():
    assert not values_equal(v("$75 per day"), v("$75 per night"))
    assert not v("$75 per day").comparable(v("EUR 75 per day"))


def test_scope_relation():
    eu, us = find_scope("for employees in the EU")[0], find_scope("for US employees")[0]
    eu_ft = find_scope("for full-time employees in the EU")[0]
    assert eu.relation(us) == "disjoint"
    assert eu.relation(eu_ft) == "overlap"
    assert Scope().relation(eu) == "overlap"
    assert eu.relation(find_scope("EU-based staff")[0]) == "equal"


def test_span_verification():
    content = "Line one.\nThe cap is  $5 per day."
    assert verify_span(content, 10, len(content), "The cap is $5 per day.")
    assert not verify_span(content, 10, len(content), "The cap is $6 per day.")
    assert not verify_span(content, -1, 4, "Line")


def test_extractor_claims_have_verbatim_spans_and_skip_prose():
    doc = ("# P\n\n## A\n\nFor EU employees, the hotel nightly rate cap is $250 per night.\n"
           "The quarterly review meeting lasted 45 minutes.\nManagers communicate these rules.\n"
           "This policy replaces Travel Policy 2025.\n`svc-a` was renamed to `svc-b`.\n")
    r = RuleExtractor().extract(doc, parse_sections(doc))
    subjects = [c.subject for c in r.claims]
    assert "hotel nightly rate cap" in subjects
    assert not any("meeting" in s for s in subjects), "prose with a number is not a claim"
    assert r.supersedes_titles == ["Travel Policy 2025"]
    for c in r.claims:
        assert verify_span(doc, c.start, c.end, doc[c.start:c.end])
    cap = next(c for c in r.claims if c.subject == "hotel nightly rate cap")
    assert cap.scope.as_dict() == {"region": ["EU"]}
    assert any(c.predicate == "status" and c.extra.get("replaced_by") == "svc-b" for c in r.claims)


def test_canonicalisation_alias_similarity_and_discriminators():
    r = EntityResolver([
        Entity("intl", "international travel meal allowance", "attribute", ["international meal per diem"]),
        Entity("dom", "domestic travel meal allowance", "attribute", ["domestic meal per diem"]),
        Entity("atlas", "Atlas refund window", "attribute", []), Entity("beacon", "Beacon refund window", "attribute", []),
    ])
    assert r.resolve("international meal per diem").method == "alias"
    assert r.resolve("meal allowance for international travel").entity_id == "intl"
    assert r.resolve("domestic meal allowance").entity_id == "dom"
    assert r.resolve("Beacon refund period").entity_id == "beacon"
    assert r.resolve("parking garage hours").entity_id == ""  # new entity -> review queue
