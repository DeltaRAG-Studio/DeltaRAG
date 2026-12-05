"""Budgeted two-hop retrieval outside the storage kernel.

The kernel may follow stored cross-references with no model call. This module is the
query orchestrator: it locks one snapshot, extracts bridge clues, and may ask an
optional rewriter supplied by the caller. It never constructs a generative client.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

from deltarag.engine.bridge_queries import pick_evidence_gap, pick_text_bridge, rewrite_bridge_query
from deltarag.engine.bridge_requirements import inspect_bridge_requirements
from deltarag.engine.evidence_chains import (
    has_legacy_supported_pair,
    has_supported_pair,
    rank_pooled_evidence,
)
from deltarag.engine.evidence_chains import merge_hops as _merge_hops
from deltarag.engine.role_names import name_key, parse_role_question, retain_cast_evidence
from deltarag.engine.structured_evidence import inspect_role_evidence, inspect_structured_evidence
from deltarag.models import SearchHit, SearchLatencyMode, SearchResponse, SearchTemporalMode

_ENTITY_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}\b|[\u4e00-\u9fff]{2,12}")


class BridgeRewriter(Protocol):
    """Caller-supplied bridge rewrite. The kernel does not implement this."""

    async def rewrite(self, question: str, clues: list[str]) -> str:
        """Return the second-hop query. Counted as one LLM call by the orchestrator."""


SearchCall = Callable[..., Awaitable[SearchResponse]]


@dataclass(frozen=True)
class HopBudget:
    hop1_top_k: int = 5
    hop2_top_k: int = 5
    max_bridges: int = 2
    total_top_k: int = 8
    followup_mode: Literal["always", "on_demand", "rewrite", "gap", "joint_gap"] = "always"
    merge_mode: Literal["legacy", "pooled", "joint"] = "legacy"
    force_followup: bool = False
    stop_on_supported_pair: bool = False
    evidence_gate: Literal[
        "bridge_requirements", "role_alias", "structured", "calibrated", "legacy"
    ] = "bridge_requirements"


@dataclass(frozen=True)
class RetrievalSnapshot:
    collections: tuple[str, ...]
    lineage_ids: tuple[str, ...] | None
    temporal_mode: SearchTemporalMode
    at_time: datetime | None
    at_tx_time: datetime | None
    frozen_now: datetime


@dataclass
class HopStats:
    hop1_ms: float = 0.0
    hop2_ms: float = 0.0
    total_ms: float = 0.0
    retrieval_calls: int = 0
    embed_calls: int = 0
    rerank_calls: int = 0
    llm_calls: int = 0


@dataclass
class TwoHopResult:
    hits: list[SearchHit] = field(default_factory=list)
    stats: HopStats = field(default_factory=HopStats)
    snapshot: RetrievalSnapshot | None = None
    bridges: list[str] = field(default_factory=list)
    followup_reason: Literal["supported_pair", "no_query", "searched"] | None = None


def extract_bridge_clues(
    question: str, hits: list[SearchHit], *, limit: int
) -> list[tuple[str, str | None]]:
    """Zero-LLM clues: section titles, document titles, stored cross-refs, and entity phrases.

    Each clue keeps the hop-1 chunk id it came from so hop 2 can record `expanded_from_chunk_id`.
    """
    if limit <= 0:
        return []
    question_fold = question.casefold()
    clues: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    def _push(raw: str, source_chunk_id: str | None) -> None:
        text = " ".join(raw.split())
        if len(text) < 2 or len(text) > 80:
            return
        key = text.casefold()
        if key in seen or key in question_fold:
            return
        seen.add(key)
        clues.append((text, source_chunk_id))

    for hit in hits:
        if hit.hop_index != 1:
            continue
        if hit.chunk.doc_title:
            _push(hit.chunk.doc_title, hit.chunk.chunk_id)
        if hit.chunk.section_path:
            _push(hit.chunk.section_path.split(" > ")[-1], hit.chunk.chunk_id)
        for ref in hit.cross_refs:
            _push(ref.target_ref_text, hit.chunk.chunk_id)
        for phrase in _ENTITY_RE.findall(hit.chunk.text_content):
            _push(phrase, hit.chunk.chunk_id)
            if len(clues) >= limit:
                return clues[:limit]
    return clues[:limit]


class BudgetedTwoHopRetriever:
    """Two retrieval waves over one frozen scope, permission set, and time point."""

    def __init__(
        self,
        search: SearchCall,
        *,
        latency_mode: SearchLatencyMode = "fast",
        rerank_enabled: bool = False,
        rewriter: BridgeRewriter | None = None,
    ) -> None:
        self._search = search
        self.latency_mode = latency_mode
        self.rerank_enabled = rerank_enabled
        self.rewriter = rewriter

    async def retrieve(
        self,
        *,
        collections: list[str],
        query: str,
        lineage_ids: list[str] | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        budget: HopBudget | None = None,
        frozen_now: datetime | None = None,
    ) -> TwoHopResult:
        started = time.perf_counter()
        plan = budget or HopBudget()
        names = tuple(dict.fromkeys(name.strip() for name in collections if name and name.strip()))
        scope = tuple(
            dict.fromkeys(item.strip() for item in (lineage_ids or []) if item and item.strip())
        )
        snapshot = RetrievalSnapshot(
            collections=names,
            lineage_ids=scope or None,
            temporal_mode=temporal_mode,
            at_time=at_time,
            at_tx_time=at_tx_time,
            frozen_now=frozen_now or datetime.now(UTC),
        )
        stats = HopStats()
        if not names or plan.hop1_top_k <= 0:
            stats.total_ms = _ms(started)
            return TwoHopResult(stats=stats, snapshot=snapshot)

        role = (
            parse_role_question(query)
            if plan.followup_mode == "joint_gap"
            and plan.evidence_gate in {"role_alias", "bridge_requirements"}
            else None
        )
        first_query = role.work_search() if role and role.year and role.work else query
        hop1_started = time.perf_counter()
        hop1_hits = await self._search_locked(snapshot, first_query, plan.hop1_top_k, stats)
        stats.hop1_ms = _ms(hop1_started)
        initial_joint: list[SearchHit] | None = None
        structured = None
        structured_query = ""
        cast_anchors: list[SearchHit] = []
        if plan.followup_mode == "joint_gap":
            initial_joint = rank_pooled_evidence(query, hop1_hits, [], plan.total_top_k, joint=True)
            if plan.evidence_gate in {"structured", "role_alias", "bridge_requirements"}:
                structured = inspect_structured_evidence(query, initial_joint)
                if role:
                    role_evidence, cast_anchors = inspect_role_evidence(
                        query, role, hop1_hits, initial_joint
                    )
                    structured = role_evidence or structured
                if plan.evidence_gate == "bridge_requirements" and not role:
                    requirements, cast_anchors = inspect_bridge_requirements(
                        query, hop1_hits, initial_joint
                    )
                    structured = requirements or structured
                initial_joint = retain_cast_evidence(initial_joint, cast_anchors, plan.total_top_k)
            gate = (
                has_legacy_supported_pair if plan.evidence_gate == "legacy" else has_supported_pair
            )
            if plan.stop_on_supported_pair and (
                gate(query, initial_joint)
                if structured is None
                else structured.supported and (structured.cast_check or gate(query, initial_joint))
            ):
                stats.total_ms = _ms(started)
                return TwoHopResult(
                    hits=initial_joint,
                    stats=stats,
                    snapshot=snapshot,
                    followup_reason="supported_pair",
                )
        anchor = ""
        bridge_rows: list[tuple[str, str | None]] = []
        if plan.followup_mode == "always":
            bridge_rows = extract_bridge_clues(query, hop1_hits, limit=max(0, plan.max_bridges))
        elif plan.followup_mode in {"gap", "joint_gap"}:
            if plan.max_bridges > 0:
                seed = initial_joint if initial_joint is not None else hop1_hits
                clue, source = "", None
                work_rescue = role and structured and structured.query == role.work_search()
                if (
                    work_rescue
                    or structured is None
                    or not (structured.cast_check and structured.query)
                ):
                    clue, source, anchor = pick_evidence_gap(query, seed)
                if (
                    structured
                    and structured.query
                    and (
                        not clue or (work_rescue and role and name_key(clue) == name_key(role.role))
                    )
                ):
                    clue, source = structured.clue, structured.source_id
                    structured_query = structured.query
                if clue:
                    bridge_rows.append((clue, source))
        else:
            bridge = pick_text_bridge(query, hop1_hits) if plan.max_bridges > 0 else None
            if bridge is not None:
                clue, source, anchor = bridge
                bridge_rows.append((clue, source))
        if not bridge_rows and plan.force_followup and plan.max_bridges > 0:
            bridge_rows.append(("", None))

        hop2_hits: list[SearchHit] = []
        hop2_started = time.perf_counter()
        for clue, source_chunk_id in bridge_rows:
            if not clue:
                hop_query = query
            elif self.rewriter is not None:
                hop_query = await self.rewriter.rewrite(query, [clue])
                stats.llm_calls += 1
            elif structured_query:
                hop_query = structured_query
            elif plan.followup_mode in {"rewrite", "gap", "joint_gap"}:
                hop_query = rewrite_bridge_query(query, clue, anchor)
            else:
                hop_query = f"{query}\n{clue}"
            found = await self._search_locked(snapshot, hop_query, plan.hop2_top_k, stats)
            for hit in found:
                hop2_hits.append(
                    hit.model_copy(
                        update={"hop_index": 2, "expanded_from_chunk_id": source_chunk_id}
                    )
                )
        stats.hop2_ms = _ms(hop2_started) if bridge_rows else 0.0
        if initial_joint is not None and not bridge_rows:
            hits = initial_joint
        elif initial_joint is None and plan.merge_mode == "legacy":
            hits = _merge_hops(hop1_hits, hop2_hits, plan.total_top_k)
        else:
            hits = rank_pooled_evidence(
                query,
                hop1_hits,
                hop2_hits,
                plan.total_top_k,
                joint=initial_joint is not None or plan.merge_mode == "joint",
            )
        if role and hop2_hits:
            _, resolved = inspect_role_evidence(query, role, [*hop1_hits, *hop2_hits], hits)
            hits = retain_cast_evidence(hits, resolved or cast_anchors, plan.total_top_k)
        stats.total_ms = _ms(started)
        return TwoHopResult(
            hits=hits,
            stats=stats,
            snapshot=snapshot,
            bridges=[clue for clue, _source in bridge_rows if clue],
            followup_reason="searched" if bridge_rows else "no_query",
        )

    async def _search_locked(
        self,
        snapshot: RetrievalSnapshot,
        query: str,
        top_k: int,
        stats: HopStats,
    ) -> list[SearchHit]:
        found: list[SearchHit] = []
        seen: set[str] = set()
        for name in snapshot.collections:
            stats.retrieval_calls += 1
            stats.embed_calls += 1
            if self.latency_mode == "accurate" and self.rerank_enabled:
                stats.rerank_calls += 1
            response = await self._search(
                collection_name=name,
                query=query,
                temporal_mode=snapshot.temporal_mode,
                at_time=snapshot.at_time,
                at_tx_time=snapshot.at_tx_time,
                frozen_now=snapshot.frozen_now,
                top_k=top_k,
                lineage_ids=list(snapshot.lineage_ids) if snapshot.lineage_ids else None,
                latency_mode=self.latency_mode,
                structural_hop=False,
            )
            for hit in response.hits:
                if hit.chunk.chunk_id in seen:
                    continue
                seen.add(hit.chunk.chunk_id)
                found.append(hit)
        return found


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 2)
