"""Query-local result controls for the search_latest tools."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import isfinite

from deltarag.models import FusionMode, SearchHealth, SearchHit

SCORE_NOTE = (
    "Scores rank chunks for this query and configuration. "
    "They are uncalibrated and are not probabilities of relevance."
)


def score_kind(hit: SearchHit, fusion_mode: FusionMode) -> str:
    return "rerank_plus_tree_prior" if hit.rerank_score is not None else fusion_mode


DEGRADED_HINT = (
    "An empty result here does not prove the knowledge base lacks this content: the index or a "
    "model was unavailable during the query. Retry once embeddings finish, or surface the "
    "degradation instead of concluding the content is absent."
)


def retrieval_health_payload(health: SearchHealth) -> dict:
    """Serialize readiness for tool callers, flagging when an empty answer is unreliable."""
    payload = health.model_dump()
    if health.result_status in {"degraded_empty", "not_ready"}:
        payload["hint"] = DEGRADED_HINT
    return payload


@dataclass(frozen=True)
class SearchEvidence:
    top_k: int
    min_score: float | None = None
    max_per_doc: int | None = None

    def __post_init__(self) -> None:
        if self.min_score is not None and not isfinite(self.min_score):
            raise ValueError("min_score must be finite")
        if self.max_per_doc is not None and self.max_per_doc < 1:
            raise ValueError("max_per_doc must be at least 1")

    @property
    def candidate_limit(self) -> int:
        # Bound the additional reranking cost when a document cap is requested.
        return max(self.top_k, min(48, self.top_k * 4)) if self.max_per_doc else self.top_k

    def select(
        self, candidates: list[tuple[str, SearchHit]]
    ) -> tuple[list[tuple[str, SearchHit]], dict]:
        eligible = [
            (collection, hit)
            for collection, hit in candidates
            if self.min_score is None or hit.final_score >= self.min_score
        ]
        matches = []
        per_doc: Counter[tuple[str, str]] = Counter()
        for collection, hit in eligible:
            key = (collection, hit.chunk.lineage_id)
            if self.max_per_doc is not None and per_doc[key] >= self.max_per_doc:
                continue
            per_doc[key] += 1
            matches.append((collection, hit))
            if len(matches) >= self.top_k:
                break
        reason = None
        if not candidates:
            reason = "no_candidates"
        elif not eligible:
            reason = "below_min_score"
        return matches, {
            "abstained": reason is not None,
            "abstention_reason": reason,
            "best_score": max((hit.final_score for _, hit in candidates), default=None),
            "candidate_count": len(candidates),
            "above_threshold_count": len(eligible) if self.min_score is not None else None,
            "score_note": SCORE_NOTE,
        }
