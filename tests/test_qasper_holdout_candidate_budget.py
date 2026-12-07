"""Frozen gates for the QASPER candidate-budget diagnostic. No PDF required."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
sys.path.insert(0, str(BENCHMARKS))

from qasper_candidate_budget_metrics import (
    CONTROL_BUDGET,
    EMBEDDER_NAME,
    EXPECTED_DOCUMENTS,
    EXPECTED_QUESTIONS,
    INDEPENDENT_CORPUS,
    PRACTICAL_GAIN,
    RERANKER_USED,
    TOP_K,
    TREATMENT_BUDGET,
    judge_budget,
    paired_interval,
    scoped_recall_k,
    score_ranking,
    summarize_cases,
)

from deltarag.config import DEFAULT_RERANK_CANDIDATES

ROOT = Path(__file__).resolve().parents[1]


def test_protocol_is_frozen_before_the_run():
    source = (ROOT / "src/deltarag/engine/retrieval.py").read_text(encoding="utf-8")
    assert "recall_k = max(top_k * 3, self.rerank_candidates, 20)" in source
    assert "recall_k = max(recall_k * 4, 80)" in source
    assert CONTROL_BUDGET == DEFAULT_RERANK_CANDIDATES == 8
    assert TREATMENT_BUDGET == 20
    assert TOP_K == 5
    assert PRACTICAL_GAIN == 5
    assert EXPECTED_QUESTIONS == 36
    assert EXPECTED_DOCUMENTS == 12
    assert RERANKER_USED is False
    assert INDEPENDENT_CORPUS is False
    assert EMBEDDER_NAME == "mock-hash-384"
    same = scoped_recall_k(TOP_K, CONTROL_BUDGET, known_document=True)
    assert scoped_recall_k(TOP_K, TREATMENT_BUDGET, known_document=True) == same == 80
    assert scoped_recall_k(TOP_K, TREATMENT_BUDGET + 1, known_document=True) > same


def _text(chunk_id: str) -> dict:
    return {
        "chunk": SimpleNamespace(modality="text", chunk_id=chunk_id),
        "visual_score": None,
        "bm25_score": None,
    }


def _visual(chunk_id: str) -> dict:
    return {
        "chunk": SimpleNamespace(modality="visual_region", chunk_id=chunk_id),
        "visual_score": 0.9,
        "bm25_score": None,
    }


def test_rank_ten_enters_the_wider_window_without_changing_top5():
    ranked = [_text(f"t{index}") for index in range(25)]
    gold = ranked[9]["chunk"]
    narrow = score_ranking(ranked, lambda chunk: chunk is gold, CONTROL_BUDGET)
    wide = score_ranking(ranked, lambda chunk: chunk is gold, TREATMENT_BUDGET)
    assert narrow["fused_rank"] == wide["fused_rank"] == 10
    assert narrow["in_window"] is False
    assert wide["in_window"] is True
    assert narrow["in_top5"] is False
    assert wide["in_top5"] is False
    assert narrow["ranking_digest"] == wide["ranking_digest"]


def test_visual_reservation_can_drop_a_tail_anchor_inside_the_default_budget():
    ranked = [_text(f"t{index}") for index in range(8)] + [_visual("v0"), _visual("v1")]
    gold = ranked[7]["chunk"]
    narrow = score_ranking(ranked, lambda chunk: chunk is gold, CONTROL_BUDGET)
    wide = score_ranking(ranked, lambda chunk: chunk is gold, TREATMENT_BUDGET)
    assert narrow["fused_rank"] == 8
    assert narrow["in_window"] is False
    assert wide["in_window"] is True
    head = ranked[4]["chunk"]
    assert score_ranking(ranked, lambda chunk: chunk is head, CONTROL_BUDGET)["in_top5"] is True
    assert score_ranking(ranked, lambda chunk: chunk is head, TREATMENT_BUDGET)["in_top5"] is True


def _case(document: str, *, enter_wide: bool, digest: str = "same") -> dict:
    arm = {
        "fused_pool_size": 40,
        "fused_rank": 10 if enter_wide else 30,
        "in_top5": False,
        "live_hit": False,
        "live_evidence_rank": 0,
        "ranking_digest": digest,
    }
    return {
        "document": document,
        "sha256": "abc",
        "query": f"{document}-{enter_wide}-{digest}",
        "source_anchor_verified": True,
        "evidence_in_index": True,
        "control": {**arm, "budget": CONTROL_BUDGET, "in_window": False},
        "treatment": {**arm, "budget": TREATMENT_BUDGET, "in_window": enter_wide},
    }


def test_clear_upper_bound_still_keeps_the_product_default():
    documents = [f"{index:04d}.pdf" for index in range(EXPECTED_DOCUMENTS)]
    cases = [
        _case(documents[index % EXPECTED_DOCUMENTS], enter_wide=True)
        for index in range(EXPECTED_QUESTIONS)
    ]
    summary = summarize_cases(cases, questions=EXPECTED_QUESTIONS, documents=EXPECTED_DOCUMENTS)
    decision = summary["decision"]
    assert summary["window_hit"] == {"8": 0, "20": 36}
    assert summary["top5_hit"] == {"8": 0, "20": 0}
    assert summary["gained"] == 36
    assert summary["lost"] == 0
    assert summary["question_interval"]["ci95"] == [1.0, 1.0]
    assert summary["document_interval"]["ci95"] == [1.0, 1.0]
    assert decision["mechanism_upper_bound_holds"] is True
    assert decision["adopt_product_default"] is False
    assert decision["decision"] == "keep_product_default"
    assert decision["core_or_lab_changed"] is False
    assert decision["adoption_blockers"] == [
        "no_reranker_truncation_upper_bound_only",
        "frozen_holdout_is_not_an_independent_corpus",
    ]


def test_flat_windows_do_not_meet_the_mechanism_gate():
    documents = [f"{index:04d}.pdf" for index in range(EXPECTED_DOCUMENTS)]
    cases = [
        _case(documents[index % EXPECTED_DOCUMENTS], enter_wide=False)
        for index in range(EXPECTED_QUESTIONS)
    ]
    decision = summarize_cases(cases, questions=EXPECTED_QUESTIONS, documents=EXPECTED_DOCUMENTS)[
        "decision"
    ]
    assert decision["mechanism_upper_bound_holds"] is False
    assert decision["decision"] == "keep_product_default"
    assert "gain_below_5" in decision["reasons"]
    assert "document_ci_not_strictly_positive" in decision["reasons"]
    assert "question_ci_not_strictly_positive" in decision["reasons"]


def test_gain_below_five_or_a_ci_touching_zero_does_not_hold():
    almost = judge_budget(
        differences=[1, 1, 1, 1] + [0] * 32,
        verified_questions=36,
        coverage_ok=True,
        top5_changed=0,
        rankings_identical=True,
        live_mismatches=0,
        document_ci=[0.2, 0.4],
        question_ci=[0.2, 0.4],
        reranker_used=False,
        independent_corpus=False,
    )
    assert almost["net_window_gain"] == 4
    assert almost["mechanism_upper_bound_holds"] is False
    assert "gain_below_5" in almost["reasons"]
    touching = judge_budget(
        differences=[1] * 36,
        verified_questions=36,
        coverage_ok=True,
        top5_changed=0,
        rankings_identical=True,
        live_mismatches=0,
        document_ci=[0.0, 1.0],
        question_ci=[0.5, 1.0],
        reranker_used=True,
        independent_corpus=True,
    )
    assert touching["mechanism_upper_bound_holds"] is False
    assert touching["adopt_product_default"] is False
    assert "document_ci_not_strictly_positive" in touching["reasons"]


def test_question_interval_collapses_when_every_paired_difference_matches():
    stats = paired_interval([1, 1, 1, 1], [0, 0, 1, 1])
    assert stats["estimate"] == 1
    assert stats["ci95"] == [1.0, 1.0]
    assert stats["n"] == 4
