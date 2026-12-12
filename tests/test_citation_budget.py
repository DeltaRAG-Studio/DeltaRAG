import json
from pathlib import Path

import pytest

from benchmarks.exp9_citation_budget import SOURCE, analyse


@pytest.fixture(scope="module")
def budget():
    return analyse(json.loads(SOURCE.read_text()))


def test_aggregate_reproduces_the_recorded_exp7a_totals(budget):
    aggregate = budget["aggregate"]
    assert aggregate["reused_chunks"] == 7019
    assert aggregate["reuse_pct"] == pytest.approx(21.323, abs=1e-3)
    assert aggregate["citation_drift_pct"] == pytest.approx(96.438, abs=1e-3)
    assert aggregate["all_arms_parity"] is True


def test_drift_is_concentrated_in_one_family(budget):
    aggregate = budget["aggregate"]
    # The headline is a weighted average: one manual carries most of the reused chunks.
    assert aggregate["largest_family"] == "riscv-isa-unprivileged"
    assert aggregate["largest_family_share_pct"] > 80
    # Unweighted mean is lower, which is why the headline must name its family mix.
    assert aggregate["unweighted_mean_drift_pct"] < aggregate["citation_drift_pct"]
    assert set(aggregate["families_at_full_drift"]) == {
        "nist-sp800-63-digital-identity",
        "nist-sp800-53-controls",
        "riscv-isa-unprivileged",
    }


def test_reuse_and_drift_are_reported_as_a_pair(budget):
    for row in budget["families"]:
        assert row["reused_chunks"] == row["reused_same_location"] + row["reused_shifted_location"]
        assert row["reuse_pct"] > 0
        assert row["citation_drift_pct"] > 0
        assert row["safety_checks"][0] <= row["safety_checks"][1]


def test_page_skipping_never_matched_so_cost_is_chunk_level(budget):
    # Every family recorded 0 skipped pages, so relocation rather than page skip sets the cost.
    for row in budget["families"]:
        assert row["page_skip_pct"] == 0.0


def test_break_even_separates_the_corrigendum_from_the_reflowed_manual(budget):
    rows = {row["family"]: row for row in budget["families"]}
    corrigendum = rows["ich-q9-r1-corrigenda"]
    # Its non-embedding overhead is negative: incremental already wins before pricing embedding.
    assert corrigendum["incremental_cheaper_without_embed_pricing"] is True
    assert corrigendum["break_even_embed_multiplier"] == 0.0

    manual = rows["riscv-isa-unprivileged"]
    assert manual["incremental_cheaper_without_embed_pricing"] is False
    assert manual["break_even_embed_multiplier"] == pytest.approx(10.96, abs=0.05)
    # A full rebuild never reads the previous edition, so the incremental pass pays for it.
    assert manual["timings_ms"]["extra_parse"] > 20000

    low, high = budget["aggregate"]["break_even_multiplier_range"]
    assert low == 0.0 and high == pytest.approx(54.9, abs=0.1)


def test_analysis_reads_committed_evidence_without_ingesting(budget):
    assert budget["status"] == "draft_only"
    assert budget["formal_truth"] is False
    assert budget["embedding"] == "mock"
    assert Path(SOURCE).exists()
