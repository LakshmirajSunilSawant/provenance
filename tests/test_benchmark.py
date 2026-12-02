"""Benchmark discipline and end-to-end release gates."""
import json

import pytest

from provenance.benchmark.evaluate import evaluate
from provenance.benchmark.generator import generate, save


def test_generator_is_deterministic_and_versioned():
    a, b = generate(7), generate(7)
    assert a["checksum"] == b["checksum"]
    assert generate(8)["checksum"] != a["checksum"]
    labels = a["labels"]
    assert set(labels["conflicts_by_type"]) == {"value", "temporal", "reference", "scope_overlap"}
    assert 90 <= sum(labels["conflicts_by_type"].values()) <= 160
    assert labels["documents"] == 500


def test_benchmark_cases_are_never_edited_in_place(tmp_path):
    case = generate(7, 120)
    p = save(case, tmp_path / "case.json")
    save(case, p)  # same content: fine
    other = generate(9, 120)
    with pytest.raises(FileExistsError):
        save(other, p)
    assert json.loads(p.read_text())["checksum"] == case["checksum"]


@pytest.mark.parametrize("seed", [7, 1337])
def test_release_gates_pass(seed):
    r = evaluate(generate(seed), ablations=False)
    failed = {k: v for k, v in r["gates"].items() if not v["pass"]}
    assert not failed, failed
    assert r["answer_safety"]["red_team_rejected"] == r["answer_safety"]["red_team_drafts"]
