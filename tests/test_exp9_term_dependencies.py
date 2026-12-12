from __future__ import annotations

import json

from benchmarks.run_exp9_term_dependencies import BENCH, definition_fingerprint, run


def test_definition_fingerprint_ignores_pdf_line_wrapping():
    assert definition_fingerprint("A defined term.\n A second sentence.") == definition_fingerprint(
        "A defined term. A second sentence."
    )
    assert definition_fingerprint("A defined term.") != definition_fingerprint("A different term.")


def test_term_dependency_experiment_reproduces_control_and_failure_modes():
    recorded = BENCH / "evidence/exp9-term-dependencies-2026-12-12/results.json"
    result = run()
    assert result == json.loads(recorded.read_text())
    cases = {case["id"]: case for case in result["cases"]}

    control = cases["ich-unchanged-risk-acceptance"]
    assert control["counts"]["reusable_mentions"] == 4
    assert control["counts"]["dependency_metadata_refreshes"] == 0

    expected = {
        "ich-controlled-risk-acceptance": (4, 0, 1),
        "ich-controlled-hazard-identification": (2, 0, 1),
        "nist-revised-authenticator": (2, 0, 0),
        "nist-editorial-federation": (0, 5, 0),
    }
    for case_id, tally in expected.items():
        counts = cases[case_id]["counts"]
        assert (
            counts["dependency_true_positive"],
            counts["dependency_false_positive"],
            counts["dependency_missed"],
        ) == tally
        assert counts["additional_body_embedding_inputs"] == 0
    revised = cases["nist-revised-authenticator"]
    assert revised["counts"]["audited_non_reusable_rows"] == 1
    explicit_alias = next(row for row in revised["rows"] if row["order"] == 1607)
    assert explicit_alias["expected_change"] and not explicit_alias["body_reusable"]
