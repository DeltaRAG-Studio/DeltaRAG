from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np

from deltarag.config import DEFAULT_RERANK_CANDIDATES, LabConfig
from deltarag.engine.field_rescue import form_field_lexical_bonus
from deltarag.engine.historical_ranking import apply_historical_prior
from deltarag.engine.historical_refs import (
    historical_cross_refs,
    named_section_targets,
    snapshot_title,
)
from deltarag.engine.identifier_lookup import identifier, unique_exact, visible_document
from deltarag.engine.model_usage import measure_model_call
from deltarag.engine.search_memo import SearchMemo, memo_key
from deltarag.engine.section_renumbering import SectionHistory
from deltarag.engine.toc_semantics import score_toc_soft_scoping, select_toc_recall_sections
from deltarag.metadata_filter import MetadataFilter
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    FusionMode,
    SearchChannelReport,
    SearchDegradation,
    SearchHealth,
    SearchHit,
    SearchLatencyMode,
    SearchResponse,
    SearchResultStatus,
    SearchTemporalMode,
    SearchTimings,
    TocNodeVector,
    VectorReadiness,
)
from deltarag.providers.base import BaseEmbedder, BaseReranker, ModalInput
from deltarag.retrieval_budget import SCAN_WORKERS, bounded_scan, check_query
from deltarag.storage.base import StorageBackend
from deltarag.storage.cas import LocalCAS
from deltarag.storage.sqlite import _bm25_score_rows

_UNSET: Any = object()


logger = logging.getLogger(__name__)


def chunk_in_snapshot(
    chunk: ChunkRecord,
    *,
    valid_time: datetime,
    tx_time: datetime | None,
) -> bool:
    """True when a chunk is visible at one frozen (valid_time, tx_time) pair."""
    if chunk.valid_from > valid_time:
        return False
    if chunk.valid_to is not None and chunk.valid_to <= valid_time:
        return False
    if tx_time is not None:
        if chunk.tx_from is not None and chunk.tx_from > tx_time:
            return False
        if chunk.tx_to is not None and chunk.tx_to <= tx_time:
            return False
    return True


def blend_rerank_with_tree_prior(rerank_score: float, tree_prior_score: float | None) -> float:
    """`0.92 * rerank + 0.08 * tree_prior`.

    `tree_prior_score` is already scaled by outline `structure_confidence`.
    """
    tp = float(tree_prior_score or 0.0)
    return round(0.92 * float(rerank_score) + 0.08 * tp, 6)


def summarize_embedding_readiness(
    counts: dict[str, int],
) -> tuple[VectorReadiness, list[SearchDegradation]]:
    """Turn per-status chunk counts into a readiness verdict plus explicit notes.

    The split between text and visual matters: a base whose text is fully embedded but
    whose figure crops are still queued cannot answer an image query, while text search
    keeps working.
    """
    ready = counts.get("ready_text", 0) + counts.get("ready_visual_region", 0)
    pending_text = counts.get("pending_text", 0)
    pending_visual = counts.get("pending_visual_region", 0)
    failed_text = counts.get("failed_text", 0)
    failed_visual = counts.get("failed_visual_region", 0)
    total = ready + pending_text + pending_visual + failed_text + failed_visual

    notes: list[SearchDegradation] = []
    if total == 0:
        return "unknown", [
            SearchDegradation(
                code="index_empty",
                severity="info",
                detail="No active chunks are indexed in this knowledge base yet.",
            )
        ]
    if pending_visual:
        notes.append(
            SearchDegradation(
                code="visual_vectors_pending",
                severity="warning",
                detail=(
                    f"{pending_visual} visual chunk(s) are still being embedded; "
                    "figure-only content cannot be recalled until they are ready."
                ),
            )
        )
    if failed_visual:
        notes.append(
            SearchDegradation(
                code="visual_vectors_failed",
                severity="warning",
                detail=(
                    f"{failed_visual} visual chunk(s) failed to embed; they are reachable "
                    "only through lexical matches such as captions."
                ),
            )
        )
    if pending_text:
        notes.append(
            SearchDegradation(
                code="text_vectors_pending",
                severity="info",
                detail=f"{pending_text} text chunk(s) are still being embedded.",
            )
        )
    if failed_text:
        notes.append(
            SearchDegradation(
                code="text_vectors_failed",
                severity="warning",
                detail=(
                    f"{failed_text} text chunk(s) failed to embed; they are recalled "
                    "lexically only."
                ),
            )
        )

    pending = pending_text + pending_visual
    failed = failed_text + failed_visual
    if ready == 0 and pending:
        readiness: VectorReadiness = "partial_pending"
    elif pending and failed:
        readiness = "mixed"
    elif pending:
        readiness = "partial_pending"
    elif failed:
        readiness = "failed_chunks"
    elif ready:
        readiness = "ready"
    else:
        readiness = "unknown"
    return readiness, notes


_DEGRADED_CHANNEL_CODES = {
    "query_embedding_failed",
    "query_embedding_dimension_mismatch",
    "query_image_unsupported",
}


def classify_result_status(
    *,
    hit_count: int,
    ready_chunks: int,
    total_chunks: int,
    degradations: list[SearchDegradation],
) -> SearchResultStatus:
    """Separate "nothing matched" from "the index or a model was not available"."""
    if hit_count > 0:
        return "ok"
    if total_chunks == 0:
        return "empty"
    if ready_chunks == 0:
        return "not_ready"
    if any(d.code in _DEGRADED_CHANNEL_CODES and d.severity == "warning" for d in degradations):
        return "degraded_empty"
    return "empty"


def format_context_envelope(chunk: ChunkRecord) -> str:
    """Wrap retrieved chunk with explicit bi-temporal (Valid × Tx) status header."""
    valid_from = chunk.valid_from.strftime("%Y-%m-%d %H:%M UTC")
    valid_to = chunk.valid_to.strftime("%Y-%m-%d %H:%M UTC") if chunk.valid_to else "present"
    header_parts = [
        f"Doc: {chunk.doc_title or chunk.external_id}",
        f"Version: v{chunk.version}",
        f"Status: {chunk.status}",
        f"Valid: {valid_from} ~ {valid_to}",
    ]
    if chunk.tx_from is not None:
        tx_to = chunk.tx_to.strftime("%Y-%m-%d %H:%M UTC") if chunk.tx_to else "present"
        header_parts.append(f"Tx: {chunk.tx_from.strftime('%Y-%m-%d %H:%M UTC')} ~ {tx_to}")
    if chunk.section_path:
        header_parts.append(f"Section: {chunk.section_path}")
    if chunk.page_num is not None:
        header_parts.append(f"Page: {chunk.page_num}")
    if chunk.bbox and chunk.bbox.form_line:
        header_parts.append(f"Form line: {chunk.bbox.form_line}")
    header_parts.append(f"Modality: {chunk.modality}")
    if chunk.ocr_model:
        header_parts.append(f"OCR: {chunk.ocr_model}")
    if chunk.ocr_confidence is not None:
        header_parts.append(f"OCRConfidence: {chunk.ocr_confidence:.2f}")
    if chunk.needs_visual_verification:
        header_parts.append("NeedsVisualVerification: true")
    if chunk.embed_status == "PENDING":
        header_parts.append("IndexState: PENDING_VECTOR")
    header = "[" + " | ".join(header_parts) + "]"
    body = chunk.text_content
    if chunk.blob_uri:
        body = f"{body}\n[Visual Region Asset: /{chunk.blob_uri}]".strip()
    return f"{header}\n{body}"


def potas_upper_tail_calibrate(
    channel_hits: list[tuple[ChunkRecord, float]],
    tail_k: int = 30,
    *,
    channel_kind: Literal["cosine", "bm25"] = "cosine",
) -> dict[str, float]:
    """Quality-Gated PoTAS Upper-Tail Moment Calibration (TMC, arXiv:2611.39198).

    Fixes small-sample & low-similarity inflation:
    - For cosine channels, negative or near-zero scores are strictly quality-gated so a single
      irrelevant visual chunk (e.g. cos = -0.9) NEVER calibrates to 1.0.
    - When len(hits) < 3 or sigma < 1e-6, uses raw bounded calibration (`clamp(cos, 0, 1)` for
      cosine, `s / (s + 2.0)` for BM25) instead of rank-only 1.0 assignment.
    """
    if not channel_hits:
        return {}

    def _raw_fallback(raw: float) -> float:
        if channel_kind == "cosine":
            return max(0.0, min(1.0, raw))
        return max(0.0, raw) / (max(0.0, raw) + 2.0)

    top_slice = channel_hits[:tail_k]
    vals = np.asarray([s for _, s in top_slice], dtype=np.float32)
    mu = float(np.mean(vals))
    sigma = float(np.std(vals))

    if len(channel_hits) < 3 or sigma < 1e-6:
        return {ch.chunk_id: round(_raw_fallback(raw), 6) for ch, raw in channel_hits}

    out: dict[str, float] = {}
    for ch, raw in channel_hits:
        z = (raw - mu) / sigma
        cal = 1.0 / (1.0 + math.exp(-max(-10.0, min(10.0, z))))
        if channel_kind == "cosine":
            if raw <= 0.0:
                cal = 0.0
            elif raw < 0.25:
                cal *= raw / 0.25
        elif raw <= 0.0:
            cal = 0.0
        out[ch.chunk_id] = round(cal, 6)
    return out


@bounded_scan
async def _score_scoped_lexical(query: str, rows: list[tuple[ChunkRecord, str]]):
    return await asyncio.to_thread(_bm25_score_rows, query, rows)


class TemporalRetrievalEngine:
    """v0.2+ Hybrid Retrieval Engine:
    - 3-Way Modality-Stratified Recall (Text Dense + Visual Region Dense + BM25)
      with Graceful Lexical Degradation if Embedder fails
    - Bounded Multi-Prototype TOC Supplementary Recall + Soft Scoping Prior Boost
    - Dual Fusion: RRF (with PENDING LSM compensation) OR Quality-Gated PoTAS TMC
    - Modality-Stratified Candidate Reservation into Cross-Modal Reranker
    - Zero-LLM Cross-Ref Enrichment + Bi-Temporal (Valid × Tx) Routing
    """

    def __init__(
        self,
        storage: StorageBackend,
        cas: LocalCAS,
        embedder: BaseEmbedder,
        reranker: BaseReranker,
        rerank_candidates: int = DEFAULT_RERANK_CANDIDATES,
        rrf_visual_slot_reservation_no_rerank: bool = False,
        lab: LabConfig | None = None,
    ) -> None:
        self.storage = storage
        self.cas = cas
        self.embedder = embedder
        self.reranker = reranker
        self.rerank_candidates = rerank_candidates
        self.rrf_visual_slot_reservation_no_rerank = rrf_visual_slot_reservation_no_rerank

        self.configure_lab(lab or LabConfig())

    def configure_lab(self, lab: LabConfig) -> None:
        self.lab = lab
        self._memo = SearchMemo()

    @staticmethod
    def cache_scope(collection: CollectionInfo) -> tuple[str, str, str, str]:
        return (
            collection.tenant_id, collection.collection_id,
            collection.embedding_profile_id, collection.rerank_profile_id,
        )

    async def _embed_query_safe(
        self, modal_query: ModalInput, *, scope: tuple | None = None
    ) -> tuple[list[float] | None, float, str]:
        """Embed the query, reporting the failure reason instead of swallowing it."""
        t_emb = time.perf_counter()
        q_vec: list[float] | None = None
        error = ""
        try:
            async def embed():
                return await measure_model_call(
                    self.embedder.embed_query(modal_query), self.embedder, "search.embed", [modal_query]
                )

            if scope and self.lab.search_model_cache and not modal_query.image_bytes:
                key = memo_key(scope, self.embedder, "query", [modal_query.text])

                async def checked_embedding():
                    vector = await embed()
                    if len(vector) != self.embedder.dimensions or not all(
                        math.isfinite(x) for x in vector
                    ):
                        raise ValueError("Invalid query embedding")
                    return vector

                q_vec = list(await self._memo.get(key, checked_embedding))
            else:
                q_vec = await embed()
        except Exception as exc:  # dense recall degrades to lexical recall
            error = f"{type(exc).__name__}: {exc}"[:240]
        return q_vec, round((time.perf_counter() - t_emb) * 1000.0, 2), error

    @staticmethod
    def _reserve_visual_candidates(ranked: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
        candidates = ranked[:budget]
        if len(ranked) > budget:
            vis_in_cands = sum(1 for item in candidates if item["chunk"].modality == "visual_region")
            vis_reserve = min(3, max(1, budget // 4))
            if vis_in_cands < vis_reserve:
                extra_visuals = [
                    item
                    for item in ranked[budget:]
                    if item["chunk"].modality == "visual_region"
                    and (
                        (item["visual_score"] is not None and item["visual_score"] >= 0.20)
                        or (item["bm25_score"] is not None and item["bm25_score"] > 0.0)
                    )
                ][: vis_reserve - vis_in_cands]
                if extra_visuals:
                    replaced = 0
                    for v_item in extra_visuals:
                        for i in range(len(candidates) - 1, -1, -1):
                            if candidates[i]["chunk"].modality != "visual_region":
                                candidates[i] = v_item
                                replaced += 1
                                break
                        if replaced >= len(extra_visuals):
                            break
        return candidates

    async def _search_lexical(
        self, collection_id: str, query: str, *, top_k: int, as_of_valid: datetime,
        degradations: list[SearchDegradation] | None = None,
        metadata_filter: MetadataFilter | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        filter_kw = {} if metadata_filter is None else {"metadata_filter": metadata_filter}
        try:
            return await self.storage.bm25_search_active(
                collection_id, query, top_k=top_k, as_of_valid=as_of_valid, **filter_kw,
            )
        except Exception:
            logger.warning("Active lexical retrieval failed", exc_info=True)
            if degradations is not None:
                degradations.append(SearchDegradation(
                    code="lexical_search_failed", severity="warning",
                    detail="Lexical search is unavailable. Results use the remaining retrieval channels.",
                ))
            return []

    async def _recall_and_fuse_collection(
        self,
        *,
        collection: CollectionInfo,
        query: str,
        q_vec: list[float] | None,
        temporal_mode: SearchTemporalMode,
        fusion_mode: FusionMode,
        tree_boost_enabled: bool,
        historical_tree_boost: bool = False,
        at_time: datetime | None,
        at_tx_time: datetime | None,
        top_k: int,
        lineage_ids: list[str] | None,
        now: datetime,
        skip_staged_activation: bool = False,
        strict_lineage_scope: bool = False,
        degradations: list[SearchDegradation] | None = None,
        channels: SearchChannelReport | None = None,
        metadata_filter: MetadataFilter | None = None,
    ) -> tuple[list[dict[str, Any]], float, float]:
        # Guard against embedding dimension mismatch between collection and active embedder
        eff_q_vec = q_vec
        if eff_q_vec is not None and len(eff_q_vec) != collection.embedding_dim:
            eff_q_vec = None
            if degradations is not None:
                degradations.append(
                    SearchDegradation(
                        code="query_embedding_dimension_mismatch",
                        detail=(
                            f"Query vector has {len(q_vec)} dimensions but "
                            f"'{collection.name}' stores {collection.embedding_dim}; "
                            "dense recall was skipped and only lexical recall ran."
                        ),
                    )
                )

        # 2. Auto-refresh due staged partitions (fast no-op when nothing is due) + TOC Soft Scoping
        t_tree = time.perf_counter()
        toc_priors: dict[tuple[str, str], float] = {}
        toc_vecs: list[TocNodeVector] = []
        if not skip_staged_activation and temporal_mode != "point_in_time":
            await self.storage.activate_due_staged(now)
        if tree_boost_enabled and temporal_mode != "point_in_time" and eff_q_vec is not None:
            toc_vecs = await self.storage.get_active_toc_vectors(collection.collection_id)
            toc_priors = score_toc_soft_scoping(eff_q_vec, toc_vecs)
        elif tree_boost_enabled and temporal_mode != "point_in_time" and degradations is not None:
            degradations.append(
                SearchDegradation(
                    code="tree_boost_unavailable",
                    severity="info",
                    detail=(
                        "Outline-scoped recall needs a query vector; it was skipped because "
                        "the query could not be embedded for this knowledge base."
                    ),
                )
            )
        tree_prior_ms = round((time.perf_counter() - t_tree) * 1000.0, 2)

        # 3. 3-Way Modality-Stratified Recall + Bounded TOC Supplementary Recall
        t_rec = time.perf_counter()
        allowed_scope = {s.strip() for s in (lineage_ids or []) if s and s.strip()}
        recall_k = max(top_k * 3, self.rerank_candidates, 20)
        if allowed_scope:
            recall_k = max(recall_k * 4, 80)

        def _in_scope(ch: ChunkRecord) -> bool:
            if not allowed_scope:
                return True
            return ch.lineage_id in allowed_scope or (not strict_lineage_scope and ch.external_id in allowed_scope)

        filter_kw = {} if metadata_filter is None else {"metadata_filter": metadata_filter}
        if temporal_mode == "point_in_time":
            target_valid = at_time or now
            text_vec_hits, vis_vec_hits, lex_hits = await self.storage.search_point_in_time(
                collection.collection_id,
                eff_q_vec or [],
                query,
                target_valid,
                at_tx_time=at_tx_time,
                top_k=recall_k,
                **filter_kw,
            )
            toc_recall_chunks: list[ChunkRecord] = []
        else:
            if eff_q_vec is not None:
                text_vec_hits = await self.storage.vector_search_active(
                    collection.collection_id, eff_q_vec, top_k=recall_k, modality="text", as_of_valid=now,
                    **filter_kw,
                )
                vis_vec_hits = await self.storage.vector_search_active(
                    collection.collection_id,
                    eff_q_vec,
                    top_k=recall_k,
                    modality="visual_region",
                    as_of_valid=now,
                    **filter_kw,
                )
            else:
                text_vec_hits = []
                vis_vec_hits = []

            lex_hits = await self._search_lexical(
                collection.collection_id, query, top_k=recall_k, as_of_valid=now,
                degradations=degradations,
                metadata_filter=metadata_filter,
            )

            # Bounded TOC Supplementary Recall. Weak outlines (low structure_confidence) add nothing.
            # A metadata filter must not be widened by section lookup that ignores attributes.
            toc_recall_chunks = []
            if toc_priors and metadata_filter is None:
                top_sections = select_toc_recall_sections(
                    toc_priors,
                    toc_vecs,
                    allowed_scope or None,
                )
                if top_sections:
                    toc_recall_chunks = await self.storage.get_chunks_by_sections(
                        collection.collection_id,
                        top_sections,
                        as_of_valid=now,
                        limit_per_section=2,
                    )

        if allowed_scope:
            text_vec_hits = [(ch, s) for ch, s in text_vec_hits if _in_scope(ch)]
            vis_vec_hits = [(ch, s) for ch, s in vis_vec_hits if _in_scope(ch)]
            lex_hits = [(ch, s) for ch, s in lex_hits if _in_scope(ch)]
            toc_recall_chunks = [ch for ch in toc_recall_chunks if _in_scope(ch)]

            # Direct scoped recall guarantee: if selected files were drowned out by global top-K,
            # pull active chunks directly from those lineages. Only chunks with real READY finite
            # non-zero embeddings enter dense channels; vectorless/PENDING chunks NEVER get fake vector scores.
            unique_seen = (
                {ch.chunk_id for ch, _ in text_vec_hits}
                | {ch.chunk_id for ch, _ in vis_vec_hits}
                | {ch.chunk_id for ch, _ in lex_hits}
            )
            historical_scope = strict_lineage_scope and temporal_mode == "point_in_time"
            if (
                metadata_filter is None
                and (historical_scope or temporal_mode != "point_in_time")
                and len(unique_seen) < top_k
            ):
                seen_vec_ids = {ch.chunk_id for ch, _ in text_vec_hits} | {
                    ch.chunk_id for ch, _ in vis_vec_hits
                }
                seen_lex_ids = {ch.chunk_id for ch, _ in lex_hits}
                q_arr = np.asarray(eff_q_vec, dtype=np.float32) if eff_q_vec is not None else None
                q_valid = (
                    q_arr is not None
                    and bool(np.all(np.isfinite(q_arr)))
                    and float(np.linalg.norm(q_arr)) > 1e-8
                )
                q_norm = float(np.linalg.norm(q_arr)) if q_valid and q_arr is not None else 0.0
                if strict_lineage_scope:
                    matched_lids = sorted(allowed_scope)
                else:
                    col_lineages = await self.storage.list_lineages(collection.collection_id, include_deleted=False)
                    matched_lids = [
                        ln.lineage_id for ln in col_lineages
                        if ln.lineage_id in allowed_scope or ln.external_id in allowed_scope
                    ]
                lex_candidates: list[tuple[ChunkRecord, str]] = []
                for lid in matched_lids:
                    scoped_chunks = (
                        await self.storage.get_lineage_chunks_at(lid, at_time or now, at_tx_time)
                        if historical_scope else await self.storage.get_active_chunks_for_lineage(lid)
                    )
                    for ch in scoped_chunks:
                        if ch.collection_id != collection.collection_id:
                            continue
                        if not historical_scope and (
                            ch.valid_from > now or (ch.valid_to is not None and ch.valid_to <= now)
                        ):
                            continue
                        if ch.chunk_id not in seen_lex_ids:
                            lex_candidates.append(
                                (ch, f"{ch.section_path} {ch.text_content}" if historical_scope
                                 else f"{ch.doc_title} {ch.section_path} {ch.text_content}")
                            )
                        if (
                            ch.chunk_id not in seen_vec_ids
                            and ch.embed_status == "READY"
                            and q_valid
                            and q_arr is not None
                            and ch.embedding
                        ):
                            v_arr = np.asarray(ch.embedding, dtype=np.float32)
                            if (
                                v_arr.shape == q_arr.shape
                                and bool(np.all(np.isfinite(v_arr)))
                            ):
                                v_norm = float(np.linalg.norm(v_arr))
                                if v_norm > 1e-8:
                                    sim = round(float(np.dot(q_arr, v_arr) / (q_norm * v_norm)), 6)
                                    # Strip raw embedding payload to match standard search DTO contract
                                    dto_ch = ch.model_copy(update={"embedding": None})
                                    if ch.modality == "visual_region":
                                        vis_vec_hits.append((dto_ch, sim))
                                    else:
                                        text_vec_hits.append((dto_ch, sim))
                                    seen_vec_ids.add(ch.chunk_id)

                if lex_candidates and query.strip():
                    lex_scores = await _score_scoped_lexical(query, lex_candidates)
                    for ch, bm_sc in lex_scores[:recall_k]:
                        if ch.chunk_id not in seen_lex_ids:
                            lex_hits.append((ch.model_copy(update={"embedding": None}), bm_sc))
                            seen_lex_ids.add(ch.chunk_id)

                text_vec_hits.sort(key=lambda pair: pair[1], reverse=True)
                vis_vec_hits.sort(key=lambda pair: pair[1], reverse=True)
                lex_hits.sort(key=lambda pair: pair[1], reverse=True)

        if channels is not None:
            channels.dense_text = len(text_vec_hits)
            channels.dense_visual = len(vis_vec_hits)
            channels.lexical = len(lex_hits)
            channels.tree = len(toc_recall_chunks)

        recall_ms = round((time.perf_counter() - t_rec) * 1000.0, 2)

        # 4. Merge & Fuse Channels (RRF with PENDING/FAILED compensation OR Quality-Gated PoTAS)
        merged: dict[str, dict[str, Any]] = {}

        def _ensure(ch: ChunkRecord) -> dict[str, Any]:
            return merged.setdefault(
                ch.chunk_id,
                {
                    "chunk": ch,
                    "collection_name": collection.name,
                    "collection_id": collection.collection_id,
                    "vector_score": None,
                    "visual_score": None,
                    "bm25_score": None,
                    "tree_prior_score": None,
                    "fused": 0.0,
                },
            )

        if fusion_mode == "potas":
            cal_text = potas_upper_tail_calibrate(text_vec_hits, channel_kind="cosine")
            cal_vis = potas_upper_tail_calibrate(vis_vec_hits, channel_kind="cosine")
            cal_bm25 = potas_upper_tail_calibrate(lex_hits, channel_kind="bm25")
            for ch, s in text_vec_hits:
                e = _ensure(ch)
                e["vector_score"] = s
                e["fused"] += 0.72 * cal_text.get(ch.chunk_id, 0.0)
            for ch, s in vis_vec_hits:
                e = _ensure(ch)
                e["visual_score"] = s
                e["fused"] += 0.72 * cal_vis.get(ch.chunk_id, 0.0)
            for ch, s in lex_hits:
                e = _ensure(ch)
                e["bm25_score"] = s
                w = 0.72 if ch.embed_status in {"PENDING", "FAILED"} else 0.28
                e["fused"] += w * cal_bm25.get(ch.chunk_id, 0.0)
        else:
            rrf_k = 60.0
            field_bonus = form_field_lexical_bonus(query, lex_hits)
            for rank, (ch, s) in enumerate(text_vec_hits, start=1):
                e = _ensure(ch)
                e["vector_score"] = s
                e["fused"] += 1.0 / (rrf_k + rank)
            for rank, (ch, s) in enumerate(vis_vec_hits, start=1):
                e = _ensure(ch)
                e["visual_score"] = s
                e["fused"] += 1.0 / (rrf_k + rank)
            for rank, (ch, s) in enumerate(lex_hits, start=1):
                e = _ensure(ch)
                e["bm25_score"] = s
                lexical_weight = 1.0 + field_bonus if rank == 1 else 1.0
                e["fused"] += lexical_weight / (rrf_k + rank)
                if ch.embed_status in {"PENDING", "FAILED"}:
                    e["fused"] += 0.85 / (rrf_k + rank)

        # When both independent channels agree, reduce the outline's influence.
        tree_scale = 1.0
        if self.lab.adaptive_tree_weight and text_vec_hits and lex_hits:
            dense, lexical = text_vec_hits[0][0], lex_hits[0][0]
            if dense.chunk_id == lexical.chunk_id and dense.lineage_id == lexical.lineage_id:
                tree_scale = 0.5

        # Inject bounded TOC supplementary recall chunks (rescues section-relevant chunks missed by direct recall)
        for ch in toc_recall_chunks:
            if ch.chunk_id not in merged:
                e = _ensure(ch)
                prior = toc_priors.get((ch.lineage_id, ch.section_path), 0.30)
                e["tree_prior_score"] = prior * tree_scale
                e["fused"] += tree_scale * prior * (0.18 if fusion_mode == "potas" else 0.008)

        # Apply Top-Down Soft Scoping Prior Boost (bounded non-exclusive, never hard-filters!)
        if toc_priors:
            for e in merged.values():
                ch: ChunkRecord = e["chunk"]
                prior = toc_priors.get((ch.lineage_id, ch.section_path))
                if prior is not None:
                    e["tree_prior_score"] = prior * tree_scale
                    boost_scale = 0.12 if fusion_mode == "potas" else 0.004
                    e["fused"] += boost_scale * prior * tree_scale

        if temporal_mode == "point_in_time" and historical_tree_boost and eff_q_vec is not None:
            t_historical = time.perf_counter()
            await apply_historical_prior(
                self.storage, collection.collection_id, eff_q_vec, merged, fusion_mode, tree_scale=tree_scale
            )
            tree_prior_ms += round((time.perf_counter() - t_historical) * 1000.0, 2)

        ranked = sorted(merged.values(), key=lambda x: x["fused"], reverse=True)
        return ranked, tree_prior_ms, recall_ms

    async def _rerank_and_finalize(
        self,
        *,
        ranked: list[dict[str, Any]],
        modal_query: ModalInput,
        temporal_mode: SearchTemporalMode,
        latency_mode: SearchLatencyMode,
        fusion_mode: FusionMode = "rrf",
        top_k: int,
        degradations: list[SearchDegradation] | None = None,
        scope: tuple | None = None,
        priority: dict[str, Any] | None = None,
    ) -> tuple[list[tuple[str, SearchHit]], float]:
        budget = max(top_k, self.rerank_candidates)
        candidates = self._reserve_visual_candidates(ranked, budget)
        if priority is not None and all(e is not priority for e in candidates):
            candidates = [priority, *candidates[:budget-1]]
        if modal_query.image_bytes and not self.reranker.supports_vision:
            # The reranker cannot look at the query image, so rank on text alone rather
            # than sending bytes it would silently ignore (or reject).
            modal_query = ModalInput(text=modal_query.text)
            if degradations is not None and self.reranker.provider_name != "none":
                degradations.append(
                    SearchDegradation(
                        code="rerank_image_unsupported",
                        detail=(
                            f"'{self.reranker.model_name}' cannot rerank images, so the "
                            "query image was ignored and text ranking was used."
                        ),
                    )
                )

        # 5. Budgeted Cross-Modal Rerank (`accurate` mode) — ONE uniform call so score scales never mix!
        t_rr = time.perf_counter()
        if latency_mode == "accurate" and candidates and self.reranker.provider_name != "none":
            doc_inputs: list[ModalInput] = []
            unranked_visuals = 0
            for item in candidates:
                ch = item["chunk"]
                img_data = None
                if ch.modality == "visual_region" and ch.blob_uri:
                    if self.reranker.supports_vision:
                        img_data = await asyncio.to_thread(self.cas.read_bytes, ch.blob_uri)
                    else:
                        unranked_visuals += 1
                doc_inputs.append(ModalInput(text=ch.text_content, image_bytes=img_data))
            if unranked_visuals and degradations is not None:
                degradations.append(
                    SearchDegradation(
                        code="visual_candidates_unranked",
                        severity="info",
                        detail=(
                            f"{unranked_visuals} visual candidate(s) were ranked on text only "
                            "because the active reranker has no vision support."
                        ),
                    )
                )

            try:
                top_n = min(top_k, len(candidates))

                async def rerank():
                    return await measure_model_call(
                        self.reranker.rerank(modal_query, doc_inputs, top_n=top_n),
                        self.reranker, "search.rerank", [modal_query, *doc_inputs],
                    )

                inputs = [modal_query, *doc_inputs]
                if scope and self.lab.search_model_cache and not any(x.image_bytes for x in inputs):
                    key = memo_key(scope, self.reranker, "rerank", [x.text for x in inputs], top_n)
                    rr_res = await self._memo.get(key, rerank)
                else:
                    rr_res = await rerank()
                final_entries = []
                for r in rr_res:
                    if 0 <= r.index < len(candidates):
                        ent = candidates[r.index]
                        ent["rerank_score"] = round(r.score, 6)
                        ent["final_score"] = blend_rerank_with_tree_prior(
                            r.score, ent.get("tree_prior_score")
                        )
                        final_entries.append(ent)
                final_entries.sort(key=lambda x: x["final_score"], reverse=True)
            except Exception as exc:  # external reranker failed: fall back to fused order
                final_entries = candidates[:top_k]
                for ent in final_entries:
                    ent["rerank_score"] = None
                    ent["final_score"] = round(ent["fused"], 6)
                if degradations is not None:
                    degradations.append(
                        SearchDegradation(
                            code="rerank_failed",
                            detail=(
                                f"'{self.reranker.model_name}' failed ({type(exc).__name__}: "
                                f"{exc}"[:200]
                            )
                            + "; results fall back to fused recall order.",
                        )
                    )
        else:
            final_entries = (
                self._reserve_visual_candidates(ranked, top_k)
                if fusion_mode == "rrf" and self.rrf_visual_slot_reservation_no_rerank
                else candidates[:top_k]
            )
            for ent in final_entries:
                ent["rerank_score"] = None
                ent["final_score"] = round(ent["fused"], 6)
        if priority is not None:
            priority.setdefault("rerank_score", None)
            priority["final_score"] = max(
                [entry["final_score"] for entry in final_entries] + [priority["fused"]]
            )
            final_entries = [priority, *(e for e in final_entries if e is not priority)][:top_k]
        rerank_ms = round((time.perf_counter() - t_rr) * 1000.0, 2)

        # 6. Fetch Cross-Refs + Evolution Chains, then run FINAL per-collection Visibility Guard
        hit_ids = [ent["chunk"].chunk_id for ent in final_entries]
        if temporal_mode == "point_in_time":
            xref_map = await historical_cross_refs(
                self.storage, [ent["chunk"] for ent in final_entries]
            )
        else:
            xref_map = await self.storage.get_cross_refs_for_chunks(hit_ids)
        chains_by_id: dict[str, list[ChunkRecord]] = {}
        if temporal_mode == "timeline_diff":
            for ent in final_entries:
                ch = ent["chunk"]
                chains_by_id[ch.chunk_id] = await self.storage.get_anchor_chain(
                    ent["collection_id"], ch.anchor_id
                )

        if temporal_mode != "point_in_time" and final_entries:
            ids_by_col: dict[str, list[str]] = {}
            for ent in final_entries:
                ids_by_col.setdefault(ent["collection_id"], []).append(ent["chunk"].chunk_id)
            still_live_all: set[str] = set()
            guard_now = datetime.now(UTC)
            for col_id, cids in ids_by_col.items():
                still_live_all |= await self.storage.filter_active_chunk_ids(
                    col_id, cids, as_of_valid=guard_now
                )
            final_entries = [ent for ent in final_entries if ent["chunk"].chunk_id in still_live_all]

        out: list[tuple[str, SearchHit]] = []
        for ent in final_entries[:top_k]:
            ch = ent["chunk"]
            chain = chains_by_id.get(ch.chunk_id, [])
            if temporal_mode == "timeline_diff":
                env_parts = [format_context_envelope(c) for c in chain]
                envelope = "\n---\n".join(env_parts) if env_parts else format_context_envelope(ch)
            else:
                envelope = format_context_envelope(ch)

            out.append(
                (
                    ent["collection_name"],
                    SearchHit(
                        chunk=ch,
                        vector_score=ent["vector_score"],
                        visual_score=ent["visual_score"],
                        bm25_score=ent["bm25_score"],
                        tree_prior_score=ent["tree_prior_score"],
                        rrf_score=round(ent["fused"], 6),
                        rerank_score=ent["rerank_score"],
                        final_score=ent["final_score"],
                        context_envelope=envelope,
                        evolution_chain=chain,
                        cross_refs=xref_map.get(ch.chunk_id, []),
                    ),
                )
            )
        return out, rerank_ms

    async def _expand_structural_hop(
        self,
        hits: list[SearchHit],
        *,
        collection: CollectionInfo,
        valid_time: datetime,
        tx_time: datetime,
        temporal_mode: SearchTemporalMode,
        lineage_ids: list[str] | None,
        max_hop2_chunks: int,
    ) -> list[SearchHit]:
        """Follow stored cross-refs inside the caller's snapshot. No generative model."""
        if max_hop2_chunks <= 0 or not hits:
            return hits
        allowed = {item.strip() for item in (lineage_ids or []) if item and item.strip()}
        seen = {hit.chunk.chunk_id for hit in hits}
        added: list[SearchHit] = []

        def _in_scope(chunk: ChunkRecord) -> bool:
            if not allowed:
                return True
            return chunk.lineage_id in allowed or chunk.external_id in allowed

        async def _lexical(query_text: str, limit: int) -> list[ChunkRecord]:
            if temporal_mode == "point_in_time":
                _text, _vis, lex = await self.storage.search_point_in_time(
                    collection.collection_id,
                    [],
                    query_text,
                    valid_time,
                    at_tx_time=tx_time,
                    top_k=limit,
                )
                return [chunk for chunk, _score in lex]
            pairs = await self._search_lexical(
                collection.collection_id,
                query_text,
                top_k=limit,
                as_of_valid=valid_time,
            )
            return [chunk for chunk, _score in pairs]

        named = await named_section_targets(
            self.storage, collection.collection_id, [hit.chunk for hit in hits],
            valid_time, tx_time, allowed,
        )
        visible: dict[str, list[ChunkRecord]] = {}
        history = SectionHistory(self.storage, collection.collection_id, tx_time)

        async def _candidates(hit: SearchHit) -> AsyncIterator[ChunkRecord]:
            for target in named.get(hit.chunk.chunk_id, []):
                lineage = target.lineage
                if lineage not in visible:
                    visible[lineage] = await self.storage.get_lineage_chunks_at(
                        lineage, valid_time, tx_time,
                    )
                for chunk in await history.resolve(target, visible[lineage]):
                    yield chunk.model_copy(update={"doc_title": target.title})
            for ref in hit.cross_refs:
                if ref.ref_type in {"internal_section", "table_fig"} and ref.target_section_path:
                    path = ref.target_section_path
                    section_chunks = await self.storage.get_section_chunks(
                        hit.chunk.lineage_id, hit.chunk.version, section_path_prefix=path,
                    )
                    for chunk in section_chunks:
                        if chunk.section_path == path or chunk.section_path.startswith(path + " > "):
                            yield chunk
                elif ref.ref_type == "amendment" and ref.target_ref_text.strip():
                    for chunk in await _lexical(ref.target_ref_text, max(4, max_hop2_chunks)):
                        yield chunk

        for hit in hits:
            async for chunk in _candidates(hit):
                if chunk.chunk_id in seen or not _in_scope(chunk):
                    continue
                if not chunk_in_snapshot(chunk, valid_time=valid_time, tx_time=tx_time):
                    continue
                seen.add(chunk.chunk_id)
                parent_score = hit.final_score
                added.append(
                    SearchHit(
                        chunk=chunk,
                        rrf_score=round(parent_score * 0.5, 6),
                        final_score=round(parent_score * 0.5, 6),
                        context_envelope=format_context_envelope(chunk),
                        hop_index=2,
                        expanded_from_chunk_id=hit.chunk.chunk_id,
                    )
                )
                if len(added) >= max_hop2_chunks:
                    return hits + added
        return hits + added

    async def search(
        self,
        *,
        collection: CollectionInfo,
        query: str,
        image_bytes: bytes | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "accurate",
        fusion_mode: FusionMode = "rrf",
        tree_boost_enabled: bool = True,
        historical_tree_boost: bool = False,
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
        lineage_ids: list[str] | None = None,
        frozen_now: datetime | None = None,
        structural_hop: bool = False,
        max_hop2_chunks: int = 4,
        query_embedding: tuple[list[float] | None, float, str] | None = None,
        routed_snapshot: bool = False,
        metadata_filter: MetadataFilter | None = None,
    ) -> SearchResponse:
        check_query(query)
        scope = self.cache_scope(collection)
        text_only = not image_bytes
        t_start = time.perf_counter()
        timings = SearchTimings()
        degradations: list[SearchDegradation] = []
        channels = SearchChannelReport()
        if metadata_filter is not None and getattr(self.storage, "qdrant", None) is not None:
            degradations.append(
                SearchDegradation(
                    code="external_vector_index_skipped",
                    severity="info",
                    detail=(
                        "The external vector index does not apply versioned metadata filters, "
                        "so this query used filtered SQL recall."
                    ),
                )
            )
        if image_bytes and not self.embedder.supports_vision:
            degradations.append(
                SearchDegradation(
                    code="query_image_unsupported",
                    detail=(
                        f"'{self.embedder.model_name}' cannot embed images, so the query image "
                        "was dropped and only its text was embedded."
                    ),
                )
            )
            image_bytes = None
        modal_query = ModalInput(text=query, image_bytes=image_bytes)
        now = frozen_now or datetime.now(UTC)
        snapshot_valid = (at_time or now) if temporal_mode == "point_in_time" else now
        snapshot_tx = (at_tx_time or now) if temporal_mode == "point_in_time" else now
        frozen = structural_hop or frozen_now is not None
        # The active table can change between hops. Audited reads use the stored
        # valid/transaction intervals for both waves, including frozen latest requests.
        recall_mode = "point_in_time" if frozen else temporal_mode

        lab = self.lab
        identifier_key = identifier(query) if text_only and lab.exact_identifier_retrieval else None
        document = None
        exact = None
        scoped = temporal_mode != "timeline_diff" and lineage_ids and len(lineage_ids) == 1
        lookup_started = time.perf_counter()
        checked_scope = bool(scoped and (identifier_key or lab.snapshot_citation_binding))
        if checked_scope and lineage_ids:
            if not frozen and temporal_mode == "latest":
                await self.storage.activate_due_staged(now)
            document = await visible_document(
                self.storage, collection, lineage_ids[0].strip(), snapshot_valid, snapshot_tx,
                strict=routed_snapshot, bind=lab.snapshot_citation_binding,
            )
            if identifier_key and document:
                exact = unique_exact(identifier_key, document.facts)
        if metadata_filter is not None:
            exact = None
        lookup_ms = round((time.perf_counter() - lookup_started) * 1000, 2) if checked_scope else 0
        bypass = bool(
            exact and lab.exact_query_bypass and top_k == 1 and not structural_hop
            and query_embedding is None and not routed_snapshot
        )
        if bypass:
            ranked = []
            channels.tree = 1
        else:
            q_vec, timings.embed_ms, embed_error = (
                query_embedding or await self._embed_query_safe(modal_query, scope=scope)
            )
            if q_vec is None and embed_error:
                degradations.append(
                    SearchDegradation(
                        code="query_embedding_failed",
                        detail=(
                            f"Query embedding failed ({embed_error}); dense and outline channels were "
                            "skipped and only lexical recall ran."
                        ),
                    )
                )
            ranked, timings.tree_prior_ms, timings.recall_ms = await self._recall_and_fuse_collection(
                collection=collection,
                query=query,
                q_vec=q_vec,
                temporal_mode=recall_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost and temporal_mode == "point_in_time",
                at_time=snapshot_valid if frozen else at_time,
                at_tx_time=snapshot_tx if frozen else at_tx_time,
                top_k=top_k,
                lineage_ids=lineage_ids,
                now=now,
                skip_staged_activation=frozen_now is not None or checked_scope,
                strict_lineage_scope=routed_snapshot,
                degradations=degradations,
                channels=channels,
                metadata_filter=metadata_filter,
            )
        timings.recall_ms += lookup_ms
        match = "none"
        priority = None
        if exact:
            priority = next((e for e in ranked if e["chunk"].chunk_id == exact.chunk_id), None)
            if priority is not None:
                match = "exact"
            elif bypass or lab.structural_recall_rescue:
                priority = {
                    "chunk": exact, "collection_name": collection.name,
                    "collection_id": collection.collection_id, "vector_score": None,
                    "visual_score": None, "tree_prior_score": None, "bm25_score": None,
                    "fused": 0.0,
                }
                match = "exact" if bypass else "rescued"
            if priority is not None:
                ranked = [priority, *(e for e in ranked if e is not priority)]
        skip = bool(priority and lab.adaptive_reranking and latency_mode == "accurate"
                    and self.reranker.provider_name != "none")
        if routed_snapshot:
            # Lineage titles are mutable metadata. The routed snapshot formats evidence
            # using immutable outline text (or the stable document identifier).
            titles: dict[tuple[str, int], str] = {}
            for entry in self._reserve_visual_candidates(ranked, max(top_k, self.rerank_candidates)):
                chunk = entry["chunk"]
                key = (chunk.lineage_id, chunk.version)
                if key not in titles:
                    version = await self.storage.get_version(*key)
                    titles[key] = snapshot_title(version.toc_tree if version else [], chunk.external_id)
                chunk.doc_title = titles[key]
        clause_scores = {}
        clause_ms = 0.0
        if (
            lab.clause_evidence_selection and temporal_mode == "point_in_time"
            and latency_mode == "fast" and top_k == 4 and text_only and not structural_hop
            and not priority and not routed_snapshot and q_vec
            and all(entry["chunk"].modality == "text" for entry in ranked)
        ):
            from deltarag.engine.clause_selection import rank_clauses

            started = time.perf_counter()
            pool = ranked[:24]
            try:
                selection = await rank_clauses(
                    [entry["chunk"] for entry in pool], q_vec, self.embedder,
                    self._memo if lab.search_model_cache else None, scope,
                )
            except Exception:
                selection = None
                degradations.append(SearchDegradation(
                    code="rerank_failed", detail="Clause selection failed. Using fused order."
                ))
            if selection:
                ranked = [pool[i] for i, _ in selection]
                clause_scores = {pool[i]["chunk"].chunk_id: score for i, score in selection}
            clause_ms = (time.perf_counter() - started) * 1000
        final_pairs, timings.rerank_ms = await self._rerank_and_finalize(
            ranked=ranked,
            modal_query=modal_query,
            temporal_mode=recall_mode,
            scope=scope if text_only else None,
            priority=priority,
            latency_mode="fast" if skip else latency_mode,
            fusion_mode=fusion_mode,
            top_k=top_k,
            degradations=degradations,
        )
        timings.rerank_ms += round(clause_ms, 2)
        hits = [hit for _, hit in final_pairs]
        for hit in hits:
            if hit.chunk.chunk_id in clause_scores:
                hit.rerank_score = hit.final_score = clause_scores[hit.chunk.chunk_id]
        if structural_hop:
            hits = await self._expand_structural_hop(
                hits,
                collection=collection,
                valid_time=snapshot_valid,
                tx_time=snapshot_tx,
                temporal_mode=recall_mode,
                lineage_ids=lineage_ids,
                max_hop2_chunks=max_hop2_chunks,
            )
        if lab.snapshot_citation_binding and temporal_mode != "timeline_diff":
            # Resolve each returned lineage once at the original clocks.
            groups = {}
            for hit in hits:
                groups.setdefault(hit.chunk.lineage_id, []).append(hit)
            for scope, group in groups.items():
                visible = document if scoped else await visible_document(
                    self.storage, collection, scope, snapshot_valid, snapshot_tx,
                    strict=True, bind=True,
                )
                if not visible or not visible.members:
                    continue
                for hit in group:
                    bound = visible.binding(hit.chunk)
                    if bound is not None:
                        hit.chunk = hit.chunk.model_copy(update={
                            "version": bound, "origin_version": hit.chunk.version,
                        })
                        hit.context_envelope = format_context_envelope(hit.chunk)
        if lab.term_dependencies and temporal_mode != "timeline_diff":
            from deltarag.engine.term_dependencies import annotate
            await annotate(self.storage, hits, snapshot_valid, snapshot_tx)
        counts = await self.storage.embedding_readiness(collection.collection_id)
        readiness, readiness_notes = summarize_embedding_readiness(counts)
        degradations.extend(readiness_notes)
        ready_chunks = counts.get("ready_text", 0) + counts.get("ready_visual_region", 0)
        pending_chunks = counts.get("pending_text", 0) + counts.get("pending_visual_region", 0)
        total_chunks = (
            ready_chunks
            + pending_chunks
            + counts.get("failed_text", 0)
            + counts.get("failed_visual_region", 0)
        )
        result_status = classify_result_status(
            hit_count=len(hits),
            ready_chunks=ready_chunks,
            total_chunks=total_chunks,
            degradations=degradations,
        )
        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        return SearchResponse(
            identifier_match=match,
            embedding_skipped_exact=bypass,
            rerank_skipped_exact=skip,
            collection=collection.name,
            query=query,
            temporal_mode=temporal_mode,
            latency_mode=latency_mode,
            fusion_mode=fusion_mode,
            tree_boost_enabled=tree_boost_enabled,
            historical_tree_boost=historical_tree_boost and temporal_mode == "point_in_time",
            index_freshness="partial_pending" if pending_chunks else "ready",
            result_status=result_status,
            vector_readiness=readiness,
            channels=channels,
            degradations=degradations,
            chunk_counts=counts,
            at_time=at_time,
            at_tx_time=at_tx_time,
            snapshot_valid_time=snapshot_valid,
            snapshot_tx_time=snapshot_tx,
            hits=hits,
            timings=timings,
        )

    async def search_multi(
        self,
        *,
        collections: list[CollectionInfo],
        query: str,
        image_bytes: bytes | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "accurate",
        fusion_mode: FusionMode = "rrf",
        tree_boost_enabled: bool = True,
        historical_tree_boost: bool = False,
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
        lineage_ids: list[str] | None = None,
        frozen_now: datetime | None = None,
        health: SearchHealth | None = None,
    ) -> tuple[list[tuple[str, SearchHit]], float]:
        """Two-phase federated search: 1 shared query embedding + per-collection recall + 1 global rerank.

        Pass ``health`` to receive the aggregated readiness report for the searched bases.
        """
        check_query(query)
        t0 = time.perf_counter()
        if not collections:
            return [], 0.0

        now = frozen_now or datetime.now(UTC)
        if frozen_now is None and temporal_mode != "point_in_time":
            await self.storage.activate_due_staged(now)

        degradations: list[SearchDegradation] = []
        channels = SearchChannelReport()
        if image_bytes and not self.embedder.supports_vision:
            degradations.append(
                SearchDegradation(
                    code="query_image_unsupported",
                    detail=(
                        f"'{self.embedder.model_name}' cannot embed images, so the query image "
                        "was dropped and only its text was embedded."
                    ),
                )
            )
            image_bytes = None
        modal_query = ModalInput(text=query, image_bytes=image_bytes)
        scope = None
        if self.lab.search_model_cache and not image_bytes and not degradations:
            scope = (
                self.cache_scope(collections[0])
                if len(collections) == 1
                else tuple(sorted(self.cache_scope(col) for col in collections))
            )
        q_vec, _, embed_error = await self._embed_query_safe(modal_query, scope=scope)
        if q_vec is None and embed_error:
            degradations.append(
                SearchDegradation(
                    code="query_embedding_failed",
                    detail=(
                        f"Query embedding failed ({embed_error}); dense and outline channels were "
                        "skipped and only lexical recall ran."
                    ),
                )
            )

        per_col_budget = max(top_k * 2, self.rerank_candidates)
        async def recall(col: CollectionInfo):
            return await self._recall_and_fuse_collection(
                collection=col,
                query=query,
                q_vec=q_vec,
                temporal_mode=temporal_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=per_col_budget,
                lineage_ids=lineage_ids,
                now=now,
                skip_staged_activation=True,
                degradations=degradations,
                channels=channels,
            )
        results = []
        for offset in range(0, len(collections), SCAN_WORKERS):
            results.extend(await asyncio.gather(
                *(recall(col) for col in collections[offset:offset + SCAN_WORKERS]),
                return_exceptions=True,
            ))

        # Combine per-collection ranked lists with uniform cross-collection rank fusion
        global_pool: list[dict[str, Any]] = []
        seen_chunk_ids: set[str] = set()
        for res in results:
            if isinstance(res, BaseException):
                continue
            col_ranked, _, _ = res
            for rank, item in enumerate(col_ranked[:per_col_budget], start=1):
                cid = item["chunk"].chunk_id
                if cid in seen_chunk_ids:
                    continue
                seen_chunk_ids.add(cid)
                # Blend normalized intra-collection fused score with rank tie-break for fair federation
                ent = dict(item)
                ent["fused"] = float(item["fused"]) + (1e-4 / (60.0 + rank))
                global_pool.append(ent)

        global_pool.sort(key=lambda x: x["fused"], reverse=True)
        final_pairs, _ = await self._rerank_and_finalize(
            ranked=global_pool,
            scope=scope,
            modal_query=modal_query,
            temporal_mode=temporal_mode,
            latency_mode=latency_mode,
            fusion_mode=fusion_mode,
            top_k=top_k,
            degradations=degradations,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if self.lab.term_dependencies and temporal_mode != "timeline_diff":
            from deltarag.engine.term_dependencies import annotate

            historical = temporal_mode == "point_in_time"
            await annotate(
                self.storage,
                [h for _, h in final_pairs],
                (at_time or now) if historical else now,
                (at_tx_time or now) if historical else now,
            )
        if health is not None:
            await self._fill_federated_health(
                health, collections, degradations, channels, len(final_pairs)
            )
        return final_pairs, elapsed_ms

    async def _fill_federated_health(
        self,
        health: SearchHealth,
        collections: list[CollectionInfo],
        degradations: list[SearchDegradation],
        channels: SearchChannelReport,
        hit_count: int,
    ) -> None:
        reports = await asyncio.gather(
            *(self.storage.embedding_readiness(col.collection_id) for col in collections),
            return_exceptions=True,
        )
        counts: dict[str, int] = {}
        for report in reports:
            if isinstance(report, BaseException):
                continue
            for key, value in report.items():
                counts[key] = counts.get(key, 0) + int(value)
        readiness, readiness_notes = summarize_embedding_readiness(counts)
        deduped: list[SearchDegradation] = []
        seen: set[tuple[str, str]] = set()
        for note in [*degradations, *readiness_notes]:
            key = (note.code, note.detail)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(note)
        ready_chunks = counts.get("ready_text", 0) + counts.get("ready_visual_region", 0)
        total_chunks = sum(counts.values())
        health.result_status = classify_result_status(
            hit_count=hit_count,
            ready_chunks=ready_chunks,
            total_chunks=total_chunks,
            degradations=deduped,
        )
        health.vector_readiness = readiness
        health.channels = channels
        health.degradations = deduped
        health.counts = counts
