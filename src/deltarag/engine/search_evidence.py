"""Query-local result controls for the search_latest tools."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import zip_longest
from math import isfinite

from deltarag.engine.retrieval import format_context_envelope
from deltarag.models import FusionMode, RoutedSearchResponse, SearchHealth, SearchHit

_BRANCH_TOKEN = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]+")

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


def blended_hits(result: RoutedSearchResponse, top_k: int) -> list[SearchHit]:
    """Interleave hybrid citations with diverse passages from the chosen branches."""
    if not result.search:
        return []
    terms = set(_BRANCH_TOKEN.findall(result.search.query.casefold()))
    branches = [
        sorted(section.chunks, key=lambda chunk: -len(
            terms.intersection(_BRANCH_TOKEN.findall(chunk.text_content.casefold()))
        ))
        for section in result.drilldown
    ]
    refs = {key: edges for section in result.drilldown for key, edges in section.cross_refs.items()}
    structural = [
        SearchHit(
            chunk=chunk, rrf_score=0.0, final_score=0.0,
            cross_refs=refs.get(chunk.chunk_id, []), context_envelope=format_context_envelope(chunk),
        )
        for row in zip_longest(*branches) for chunk in row if chunk is not None
    ]
    if result.routing_signals.get("query_intent") == "mixed":
        # Exp 9 counted a page/section once per channel, even for multiple chunks.
        scores: Counter[tuple] = Counter()
        ordered: dict[tuple, SearchHit] = {}
        for channel in (result.search.hits, structural):
            seen = set()
            for hit in channel:
                c = hit.chunk
                key = (c.lineage_id, c.version, c.page_num, c.section_path)
                if key in seen:
                    continue
                seen.add(key)
                ordered.setdefault(key, hit)
                scores[key] += 1 / (60 + len(seen))
                if len(seen) == top_k:
                    break
        return [ordered[key] for key, _ in scores.most_common(top_k)]
    hybrid_ids = {hit.chunk.chunk_id for hit in result.search.hits}
    structural = [hit for hit in structural if hit.chunk.chunk_id not in hybrid_ids]
    hits: dict[str, SearchHit] = {}
    for row in zip_longest(result.search.hits, structural):
        for hit in row:
            if hit is not None:
                hits.setdefault(hit.chunk.chunk_id, hit)
                if len(hits) >= top_k:
                    return list(hits.values())
    return list(hits.values())
