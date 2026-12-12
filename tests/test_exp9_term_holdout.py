from __future__ import annotations

import json

from benchmarks.exp9_corpus import BENCH, load
from benchmarks.run_exp9_term_holdout import FIXTURE, acronym_declarations, evaluate_case, run


def test_published_term_holdout_reproduces_gate_and_editorial_false_positives():
    recorded = BENCH / "evidence/exp9-term-holdout-2026-12-12/results.json"
    result = run()
    assert result == json.loads(recorded.read_text())
    assert result["gate"] == {
        "additional_true_positives": 1,
        "additional_false_positives": 0,
        "lost_true_positives": 0,
        "unlabeled_refreshes": 0,
        "passed": True,
    }
    pki = result["cases"][0]
    trust_store = next(row for row in pki["rows"] if row["order"] == 3787)
    assert not trust_store["literal_refresh"] and trust_store["refresh_dependency_metadata"]
    assert trust_store["prior_dependency_fingerprint"] != trust_store["current_dependency_fingerprint"]
    editorial = result["cases"][-1]
    assert editorial["literal"]["dependency_false_positive"] == 2
    assert editorial["expanded"]["dependency_false_positive"] == 2


def test_alias_requires_a_declaration_in_both_editions_and_retains_unlabelled_predictions():
    data = json.loads(FIXTURE.read_text())
    case = data["cases"][0]
    old, new = [load(data["family"], edition) for edition in range(2)]
    old_declaration_orders = {
        row["order"] for row in acronym_declarations(case["term"], old)
    }
    without_declaration = evaluate_case(
        case, [row for row in old if row["order"] not in old_declaration_orders], new
    )
    assert without_declaration["aliases"] == []
    assert without_declaration["expanded"] == without_declaration["literal"]

    incomplete = {**case, "labels": {"11042": case["labels"]["11042"]}}
    result = evaluate_case(incomplete, old, new)
    assert result["expanded"]["unlabeled_refreshes"] == 1
    assert next(row for row in result["rows"] if row["order"] == 3787)["expected_change"] is None


def test_declared_acronyms_preserve_results_on_the_development_cases():
    development = BENCH / "fixtures/exp9-term-dependencies-2026-12-12.json"
    cases = json.loads(development.read_text())["cases"]
    corpora = {
        family: (load(family, 0), load(family, 1))
        for family in {case["family"] for case in cases}
    }
    for case in cases:
        result = evaluate_case(case, *corpora[case["family"]])
        assert result["expanded"] == result["literal"]
