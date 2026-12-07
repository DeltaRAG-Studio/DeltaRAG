"""Frozen protocol and paired statistics for the QASPER budget diagnostic."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict

import numpy as np
from summarize_full_retrieval import BOOTSTRAP_DRAWS, SEED, bootstrap_differences

from deltarag.config import DEFAULT_RERANK_CANDIDATES
from deltarag.engine.retrieval import TemporalRetrievalEngine

CONTROL_BUDGET = 8
TREATMENT_BUDGET = 20
TOP_K = 5
PRACTICAL_GAIN = 5
EXPECTED_QUESTIONS = 36
EXPECTED_DOCUMENTS = 12
RERANKER_USED = False
INDEPENDENT_CORPUS = False
PARSER_USED = "pymupdf-xycut-fallback"
EMBEDDER_NAME = "mock-hash-384"
LIMITATIONS = (
    "truncation_upper_bound",
    "no_reranker",
    "mock_hash_384_not_minilm",
    "known_document_scope_held_fixed",
    "short_anchor_not_answer_correctness",
    "same_frozen_36_not_an_independent_corpus",
)
if CONTROL_BUDGET != DEFAULT_RERANK_CANDIDATES:
    raise RuntimeError("control budget drifted from the product default")


def scoped_recall_k(top_k: int, rerank_candidates: int, *, known_document: bool) -> int:
    """Copy of the recall depth in TemporalRetrievalEngine._recall_and_fuse_collection."""
    recall_k = max(top_k * 3, rerank_candidates, 20)
    if known_document:
        recall_k = max(recall_k * 4, 80)
    return recall_k


def assert_protocol_recall_depth() -> int:
    control = scoped_recall_k(TOP_K, CONTROL_BUDGET, known_document=True)
    treatment = scoped_recall_k(TOP_K, TREATMENT_BUDGET, known_document=True)
    wider = scoped_recall_k(TOP_K, TREATMENT_BUDGET + 1, known_document=True)
    if control != treatment or wider <= control:
        raise SystemExit("budget 20 is no longer a truncation-only contrast")
    return control


def protocol_record() -> dict:
    return {
        "control_budget": CONTROL_BUDGET,
        "treatment_budget": TREATMENT_BUDGET,
        "top_k": TOP_K,
        "practical_window_gain": PRACTICAL_GAIN,
        "expected_questions": EXPECTED_QUESTIONS,
        "expected_documents": EXPECTED_DOCUMENTS,
        "parser": PARSER_USED,
        "embedder": EMBEDDER_NAME,
        "reranker": "none",
        "latency_mode": "fast",
        "fusion_mode": "rrf",
        "known_document": True,
        "tree_boost_enabled": True,
        "reranker_used": RERANKER_USED,
        "independent_corpus": INDEPENDENT_CORPUS,
        "known_document_recall_k": assert_protocol_recall_depth(),
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "bootstrap_seed": SEED,
        "primary_estimand": (
            "mean difference in short-anchor presence inside the production "
            "rank-input window, treatment budget minus control budget"
        ),
        "mechanism_gate": (
            "source-verified 36/36, identical fused rankings, unchanged no-reranker "
            "top-5, no window losses, question and document 95% intervals strictly "
            f"above 0, and at least {PRACTICAL_GAIN} net questions entering the window"
        ),
        "adoption_gate": (
            "mechanism gate, plus a real reranker and a corpus that is not this "
            "frozen 36-question holdout"
        ),
        "limitations": list(LIMITATIONS),
    }


def ranking_digest(ranked: list[dict]) -> str:
    payload = "\n".join(entry["chunk"].chunk_id for entry in ranked)
    return hashlib.sha256(payload.encode()).hexdigest()


def score_ranking(ranked: list[dict], match, budget: int, *, top_k: int = TOP_K) -> dict:
    window = TemporalRetrievalEngine._reserve_visual_candidates(ranked, budget)
    ranks = [index for index, entry in enumerate(ranked, 1) if match(entry["chunk"])]
    return {
        "budget": budget,
        "fused_pool_size": len(ranked),
        "fused_rank": min(ranks, default=0),
        "in_window": any(match(entry["chunk"]) for entry in window),
        "in_top5": any(match(entry["chunk"]) for entry in window[:top_k]),
        "ranking_digest": ranking_digest(ranked),
    }


def rank_bin(rank: int) -> str:
    if rank <= 0:
        return "absent"
    if rank <= TOP_K:
        return f"1-{TOP_K}"
    if rank <= CONTROL_BUDGET:
        return f"{TOP_K + 1}-{CONTROL_BUDGET}"
    if rank <= TREATMENT_BUDGET:
        return f"{CONTROL_BUDGET + 1}-{TREATMENT_BUDGET}"
    return f"{TREATMENT_BUDGET + 1}+"


def paired_interval(differences: list[int], groups: list[int]) -> dict:
    if not differences:
        return {
            "estimate": None,
            "ci95": None,
            "n": 0,
            "draws": BOOTSTRAP_DRAWS,
            "seed": SEED,
        }
    values = np.asarray(differences, dtype=np.float64)
    clusters = np.asarray(groups, dtype=np.int64)
    low, high = bootstrap_differences(values, clusters)
    return {
        "estimate": float(values.mean()),
        "ci95": [float(low), float(high)],
        "n": int(values.size),
        "draws": BOOTSTRAP_DRAWS,
        "seed": SEED,
    }


def window_difference(case: dict) -> int:
    return int(case["treatment"]["in_window"]) - int(case["control"]["in_window"])


def judge_budget(
    *,
    differences: list[int],
    verified_questions: int,
    coverage_ok: bool,
    top5_changed: int,
    rankings_identical: bool,
    live_mismatches: int,
    document_ci: list[float] | None,
    question_ci: list[float] | None,
    reranker_used: bool,
    independent_corpus: bool,
) -> dict:
    reasons: list[str] = []
    gain = sum(differences)
    if (
        not coverage_ok
        or verified_questions != EXPECTED_QUESTIONS
        or len(differences) != verified_questions
    ):
        reasons.append("incomplete_frozen_coverage")
    if top5_changed:
        reasons.append("top5_changed_without_reranker")
    if any(item < 0 for item in differences):
        reasons.append("window_loss")
    if not rankings_identical:
        reasons.append("fused_rankings_diverged")
    if live_mismatches:
        reasons.append("live_path_mismatch")
    if document_ci is None or not document_ci[0] > 0:
        reasons.append("document_ci_not_strictly_positive")
    if question_ci is None or not question_ci[0] > 0:
        reasons.append("question_ci_not_strictly_positive")
    if gain < PRACTICAL_GAIN:
        reasons.append("gain_below_5")
    mechanism = not reasons
    blockers: list[str] = []
    if not reranker_used:
        blockers.append("no_reranker_truncation_upper_bound_only")
    if not independent_corpus:
        blockers.append("frozen_holdout_is_not_an_independent_corpus")
    adopt = mechanism and not blockers
    return {
        "mechanism_upper_bound_holds": mechanism,
        "adopt_product_default": adopt,
        "decision": "adopt_wider_budget" if adopt else "keep_product_default",
        "product_default_budget": CONTROL_BUDGET,
        "core_or_lab_changed": False,
        "net_window_gain": gain,
        "reasons": reasons,
        "adoption_blockers": blockers,
    }


def summarize_cases(cases: list[dict], *, questions: int, documents: int) -> dict:
    verified = [case for case in cases if case["source_anchor_verified"]]
    coverage_ok = (
        questions == EXPECTED_QUESTIONS
        and documents == EXPECTED_DOCUMENTS
        and len(cases) == EXPECTED_QUESTIONS
        and len(verified) == EXPECTED_QUESTIONS
    )
    differences = [window_difference(case) for case in verified]
    document_names = [case["document"] for case in verified]
    document_index = {name: index for index, name in enumerate(sorted(set(document_names)))}
    question_groups = list(range(len(verified)))
    document_groups = [document_index[name] for name in document_names]
    question_interval = paired_interval(differences, question_groups)
    document_interval = paired_interval(differences, document_groups)
    live_mismatches = [
        case["query"]
        for case in cases
        if case["control"]["live_hit"] != case["control"]["in_top5"]
        or case["treatment"]["live_hit"] != case["treatment"]["in_top5"]
    ]
    rankings_identical = all(
        case["control"]["ranking_digest"] == case["treatment"]["ranking_digest"]
        for case in verified
    )
    top5_changed = sum(
        case["control"]["live_hit"] != case["treatment"]["live_hit"] for case in verified
    )
    per_document = []
    buckets: dict[str, list[dict]] = defaultdict(list)
    for case in verified:
        buckets[case["document"]].append(case)
    for document in sorted(buckets):
        items = buckets[document]
        diffs = [window_difference(item) for item in items]
        per_document.append(
            {
                "document": document,
                "sha256": items[0].get("sha256"),
                "questions": len(items),
                "window_8": sum(item["control"]["in_window"] for item in items),
                "window_20": sum(item["treatment"]["in_window"] for item in items),
                "top5_8": sum(item["control"]["live_hit"] for item in items),
                "top5_20": sum(item["treatment"]["live_hit"] for item in items),
                "paired_difference": paired_interval(diffs, list(range(len(diffs)))),
            }
        )
    decision = judge_budget(
        differences=differences,
        verified_questions=len(verified),
        coverage_ok=coverage_ok,
        top5_changed=top5_changed,
        rankings_identical=bool(verified) and rankings_identical,
        live_mismatches=len(live_mismatches),
        document_ci=document_interval["ci95"],
        question_ci=question_interval["ci95"],
        reranker_used=RERANKER_USED,
        independent_corpus=INDEPENDENT_CORPUS,
    )
    return {
        "verified_items": len(verified),
        "coverage_ok": coverage_ok,
        "window_hit": {
            str(CONTROL_BUDGET): sum(case["control"]["in_window"] for case in verified),
            str(TREATMENT_BUDGET): sum(case["treatment"]["in_window"] for case in verified),
        },
        "top5_hit": {
            str(CONTROL_BUDGET): sum(case["control"]["live_hit"] for case in verified),
            str(TREATMENT_BUDGET): sum(case["treatment"]["live_hit"] for case in verified),
        },
        "evidence_in_index": sum(case["evidence_in_index"] for case in verified),
        "gained": sum(item > 0 for item in differences),
        "lost": sum(item < 0 for item in differences),
        "rankings_identical": rankings_identical,
        "live_path_mismatches": live_mismatches,
        "question_interval": {**question_interval, "cluster": "question"},
        "document_interval": {**document_interval, "cluster": "document"},
        "per_document": per_document,
        "control_rank_bins": dict(
            Counter(rank_bin(case["control"]["fused_rank"]) for case in verified)
        ),
        "treatment_rank_bins": dict(
            Counter(rank_bin(case["treatment"]["fused_rank"]) for case in verified)
        ),
        "raw_rank_window_disagreements": sum(
            ((0 < case[arm]["fused_rank"] <= case[arm]["budget"]) != case[arm]["in_window"])
            for case in verified
            for arm in ("control", "treatment")
        ),
        "decision": decision,
    }
