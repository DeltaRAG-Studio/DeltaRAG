"""Unit tests for the Exp 9 decoupling harness, mutations and cost model.

These are deliberately model-free: the arms are exercised with synthetic vectors and the
mutations on synthetic chunks, so the suite runs in a normal checkout without the 4.6 GB
embedding weights. The recorded run is validated separately by reading its evidence file.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from benchmarks import exp9_mutations
from benchmarks.exp9_cost_model import analyse as cost_analyse
from benchmarks.run_exp9_decoupling import (
    FUSION_WEIGHT,
    NON_INFERIORITY_MARGIN,
    ArmIndex,
    component_keys,
    evaluate,
    page_recall,
    paired_bootstrap,
    rank_pages,
    reuse,
    section_texts,
)

ROOT = Path(__file__).resolve().parents[1]


def _chunks(count: int, prefix: str = "sec", page: int = 1) -> list[dict]:
    rows = []
    for index in range(count):
        rows.append({
            "order": index,
            "section_path": f"{prefix} > part {index // 3}",
            "text": f"The control AC-{index} requires quarterly review of records {index}.",
            "page": page + index // 3,
            "modality": "text",
            "exact_hash": f"{index:064d}",
            "chars": 64,
            "key": f"{index:06d}:{index:012d}",
        })
    return rows


def test_page_recall_counts_unique_pages_not_slots():
    ranked = [3, 3, 5, 7, 9]
    assert page_recall(ranked, {5}) == 1.0
    assert page_recall(ranked, {9}) == 0.0  # ninth page is outside the top 4 unique pages
    assert page_recall(ranked, {11, 12}) == 0.0
    assert page_recall([], {1}) == 0.0


def test_rank_pages_deduplicates_and_preserves_order():
    chunks = [{"page": 4}, {"page": 4}, {"page": 2}, {"page": None}, {"page": 7}]
    scores = np.array([0.9, 0.8, 0.7, 0.95, 0.1])
    assert rank_pages(scores, chunks) == [4, 2, 7]


def test_non_inferiority_needs_an_interval_not_a_mean():
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 0.02, size=400)
    good = list(noise - 0.01)  # D slightly worse than B but inside the margin
    bad = list(noise - 0.20)
    good_test = paired_bootstrap(good, draws=500, seed=1)
    bad_test = paired_bootstrap(bad, draws=500, seed=1)
    assert good_test["non_inferior"] is True
    assert bad_test["non_inferior"] is False
    assert bad_test["ci95"][1] < -NON_INFERIORITY_MARGIN


def test_component_keys_are_arm_specific():
    chunks = _chunks(3)
    sections = section_texts(chunks)
    assert set(component_keys(chunks, "A", sections)) == {"text"}
    assert set(component_keys(chunks, "B", sections)) == {"path_text"}
    assert set(component_keys(chunks, "C", sections)) == {"section_text"}
    assert set(component_keys(chunks, "D", sections)) == {"text", "section_path"}


def _index(arm: str, chunks: list[dict], seed: int = 0) -> ArmIndex:
    rng = np.random.default_rng(seed)
    content = rng.normal(size=(len(chunks), 8)).astype(np.float32)
    context = rng.normal(size=(len(chunks), 8)).astype(np.float32) if arm in {"D", "E"} else None
    return ArmIndex(arm, content, context, component_keys(chunks, arm, section_texts(chunks)),
                    chunks, vectors=len(chunks))


def test_a_content_key_survives_a_path_edit_that_b_does_not():
    chunks = _chunks(6)
    base = _index("A", chunks)
    edited = [dict(row) for row in chunks]
    for row in edited:
        row["section_path"] = row["section_path"].replace("part 0", "part 9")
    target = _index("A", edited, seed=1)
    reused, stats = reuse(base, target)
    assert stats["content_recomputed"] == 0
    assert np.allclose(reused.content, base.content)

    base_b = _index("B", chunks)
    target_b = _index("B", edited, seed=1)
    _, stats_b = reuse(base_b, target_b)
    assert stats_b["content_recomputed"] == 3  # only the renamed section is redrawn

    base_d = _index("D", chunks)
    target_d = _index("D", edited, seed=1)
    _, stats_d = reuse(base_d, target_d)
    assert stats_d["content_recomputed"] == 0
    assert stats_d["context_recomputed"] == 3


def test_late_chunking_invalidates_whole_sections():
    chunks = _chunks(6)
    base = _index("C", chunks)
    edited = [dict(row) for row in chunks]
    edited[0]["text"] = edited[0]["text"].replace("quarterly", "annual")
    target = _index("C", edited, seed=1)
    _, stats = reuse(base, target)
    # One edited chunk forces its section's pooled vector to be recomputed for all its members.
    assert stats["section_recomputed"] == 1
    assert stats["content_recomputed"] == 3


def test_heading_rename_is_a_semantic_change_without_a_content_change():
    chunks = _chunks(9)
    arms = {"A": ("text",), "B": ("path_text",), "C": ("section_text",), "D": ("text", "section_path")}
    mutation = exp9_mutations.heading_rename(chunks, arms, np.random.default_rng(0))
    assert mutation.gold_semantic
    assert mutation.gold_representation["A"] == set()
    assert mutation.gold_representation["B"]
    assert mutation.gold_representation["C"]
    assert mutation.gold_semantic == mutation.targets


def test_unit_change_moves_the_content_vector_but_not_the_citation():
    chunks = _chunks(9)
    for index, chunk in enumerate(chunks):
        chunk["text"] = (chunk["text"] + " Costs are reported in thousand dollars, or millions "
                         "of euros, or 12 percent of the total.")
        chunk["key"] = f"{index:06d}:{index:012d}"
    arms = {"A": ("text",), "B": ("path_text",), "C": ("section_text",), "D": ("text", "section_path")}
    mutation = exp9_mutations.unit_change(chunks, arms, np.random.default_rng(3))
    assert mutation.gold_semantic
    assert mutation.gold_citation == set()
    assert mutation.gold_representation["A"]


def test_exception_add_narrows_scope_without_editing_the_narrowed_rules():
    chunks = _chunks(9)
    arms = {"A": ("text",), "B": ("path_text",), "C": ("section_text",), "D": ("text", "section_path")}
    mutation = exp9_mutations.exception_add(chunks, arms, np.random.default_rng(1))
    assert len(mutation.chunks) == len(chunks) + 1
    assert mutation.gold_semantic
    assert all(not rows for rows in mutation.gold_representation.values())


def test_evidence_retract_removes_exactly_one_chunk():
    chunks = _chunks(9)
    for chunk in chunks:
        chunk["chars"] = 320
    arms = {"A": ("text",), "B": ("path_text",), "C": ("section_text",), "D": ("text", "section_path")}
    mutation = exp9_mutations.evidence_retract(chunks, arms, np.random.default_rng(2))
    assert len(mutation.chunks) == len(chunks) - 1
    assert mutation.gold_semantic


def test_evaluate_reports_recall_per_query_and_fuses_context():
    chunks = _chunks(9, page=1)
    index = _index("D", chunks)
    query_vector = np.ones(8, dtype=np.float32)
    queries = [{"id": "q0", "query": "x", "relevant": [1], "vectors": {"D": query_vector}}]
    result = evaluate(index, queries)
    assert result["n"] == 1
    assert 0.0 <= result["recall_at_4"] <= 1.0
    base = index.content @ query_vector
    fused = base + FUSION_WEIGHT * (index.context @ query_vector)
    assert not np.allclose(base, fused)


def test_cost_model_reports_a_price_not_a_multiplier():
    budget = {
        "families": [{
            "family": "f", "embedded_items": {"saved": 1000},
            "timings_ms": {"relocation": 500.0, "non_embedding_overhead": 1000.0},
        }],
    }
    repeats = {"f": {"overhead_ms": 500.0, "median_delta": 200.0, "ci95": [100.0, 300.0],
                     "rebuild_wall_ms": 1000.0, "incremental_wall_ms": 800.0,
                     "incremental_non_embed_ms": 300.0, "rebuild_non_embed_ms": -200.0,
                     "parse": {"rebuild": 100.0, "incremental": 120.0}}}
    prices = [{"id": "cheap", "usd_per_million_tokens": 0.01, "source": "x"},
              {"id": "dear", "usd_per_million_tokens": 0.13, "source": "y"}]
    rates = [{"id": "cpu", "usd_per_hour": 0.05}, {"id": "gpu", "usd_per_hour": 0.50}]
    payload = cost_analyse(budget, repeats, {"f": 200.0}, prices, rates, t_embed_s=0.001)
    row = payload["families"][0]
    assert row["saved_tokens"] == 200000
    assert row["overhead_s"] == pytest.approx(0.5)
    # Time is decided by measured per-item cost, money by price and rate: they may disagree.
    assert row["delta_time_s"] < 0
    cpu = row["break_even"]["cpu"]["break_even_usd_per_million_tokens"]
    gpu = row["break_even"]["gpu"]["break_even_usd_per_million_tokens"]
    assert gpu == pytest.approx(cpu * 10)
    cheap_net = row["price_verdicts"][0]["net_usd_by_rate"]["cpu"]
    dear_net = row["price_verdicts"][1]["net_usd_by_rate"]["cpu"]
    assert dear_net > cheap_net
    assert payload["aggregate"]["saved_tokens"] == 200000


def test_recorded_decoupling_evidence_is_self_consistent():
    path = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12/decoupling.json"
    if not path.exists():
        pytest.skip("the measured run has not been recorded in this checkout")
    payload = json.loads(path.read_text())
    summary = payload["summary"]
    assert summary["embedding"]["model"] == "BAAI/bge-m3"
    assert summary["embedding"]["dtype"] == "float32"
    for arm in ("A", "B", "C", "D", "E"):
        assert summary["retrieval"][arm]["recall_at_4"] is not None
    for family in payload["families"]:
        assert family["h1_non_inferiority"]["n"] == family["quality"]["D"]["n"]
        for record in family["mutations"]:
            if "per_arm" not in record:
                continue
            for arm, row in record["per_arm"].items():
                assert row["stale_reuse"] >= 0
                if row["semantic_gold"]:
                    assert row["semantic_recall"] is not None


def test_repeat_metrics_report_spread_not_just_a_mean():
    from benchmarks.exp9_timing_repeats import _boot_delta, _metrics

    stats = _metrics([1.0, 2.0, 3.0, 4.0])
    assert stats["n"] == 4
    assert stats["median"] == pytest.approx(2.5)
    assert stats["iqr"] == pytest.approx(2.5)  # statistics.quantiles, exclusive method
    assert stats["cv"] is not None
    # A single sample must not crash statistics.quantiles.
    assert _metrics([2.0])["iqr"] == 0.0

    growing = _boot_delta([10.0, 11.0, 12.0, 13.0], [20.0, 21.0, 22.0, 23.0], draws=500, seed=1)
    assert growing["median_delta"] > 0
    assert growing["excludes_zero"] is True
    flat = _boot_delta([10.0, 10.0, 10.0], [10.0, 10.0, 10.0], draws=200, seed=1)
    assert flat["excludes_zero"] is False


def test_expansion_resolves_a_numeric_cross_reference():
    from benchmarks.run_exp9_decoupling import expand, section_lookup

    lookup = section_lookup({"5.2 Limits": [0], "6 Reporting": [1]})
    assert lookup["5.2"] == "5.2 Limits"
    assert lookup["5.2 Limits"] == "5.2 Limits"

    chunks = [{"section_path": "1 Intro", "text": "Limits are set in accordance with section 5.2 of this part."},
              {"section_path": "5.2 Limits", "text": "The limits are quarterly."}]
    scores = np.array([3.0, -1.0])
    boosted = expand(scores, chunks)
    # The dependent section inherits support from the passage that points at it, which is the only
    # way a dependency query can surface it. Keying titles on the full leaf never resolved "5.2".
    assert boosted[1] > scores[1]
    assert boosted[0] == scores[0]


def test_fusion_sweep_varies_only_the_weight():
    from benchmarks.run_exp9_decoupling import fusion_sweep

    chunks = _chunks(9, page=1)
    index = _index("D", chunks)
    queries = [{"id": "s0", "kind": "structural", "query": "x", "relevant": [1],
                "vectors": {"D": np.ones(8, dtype=np.float32)}}]
    baseline = {"per_query": [1.0]}
    rows = fusion_sweep(index, queries, baseline, weights=(0.0, 0.5, 2.0))
    assert [row["weight"] for row in rows] == [0.0, 0.5, 2.0]
    for row in rows:
        assert row["recall_at_4"] is not None
        assert row["structural"] is not None
        assert row["content"] is None  # there is no content query in this fixture


def test_recorded_sweep_is_a_trade_off_not_a_tuning_knob():
    path = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12/decoupling.json"
    if not path.exists():
        pytest.skip("the measured run has not been recorded in this checkout")
    summary = json.loads(path.read_text())["summary"]
    sweep = summary["fusion_sweep"]
    assert [row["weight"] for row in sweep] == [0.25, 0.5, 0.75, 1.0, 1.5]
    registered = next(row for row in sweep if row["weight"] == summary["fusion_weight"])
    assert registered["queries"] == summary["retrieval"]["D"]["queries"]
    # Heavier context weight buys structural recall and pays for it in content recall: if this ever
    # stops holding, the "no weight passes" claim behind H1 needs to be re-derived, not edited.
    assert sweep[-1]["structural"] > sweep[0]["structural"]
    assert sweep[-1]["content"] < sweep[0]["content"]
    assert all(row["families_non_inferior"] == 0 for row in sweep)


def test_expansion_gives_structural_neighbours_positive_support():
    from benchmarks.run_exp9_decoupling import expand

    chunks = [{"section_path": "a", "text": "first"}, {"section_path": "a", "text": "second"},
              {"section_path": "b", "text": "see section 1"}]
    scores = np.array([2.0, -1.0, -0.5])
    boosted = expand(scores, chunks)
    assert boosted[1] > scores[1]  # same-section neighbour inherits part of the seed
    assert boosted[0] == scores[0]  # the seed itself is unchanged
    quiet = expand(np.array([-2.0, -1.0, -0.5]), chunks)
    assert np.allclose(quiet, np.array([-2.0, -1.0, -0.5]))
