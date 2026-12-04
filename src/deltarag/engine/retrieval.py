from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from typing import Literal

import numpy as np

from deltarag.engine.toc_semantics import score_toc_soft_scoping
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    FusionMode,
    SearchHit,
    SearchLatencyMode,
    SearchResponse,
    SearchTemporalMode,
    SearchTimings,
)
from deltarag.providers.base import BaseEmbedder, BaseReranker, ModalInput
from deltarag.storage.base import StorageBackend
from deltarag.storage.cas import LocalCAS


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
    header_parts.append(f"Modality: {chunk.modality}")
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
        rerank_candidates: int = 12,
    ) -> None:
        self.storage = storage
        self.cas = cas
        self.embedder = embedder
        self.reranker = reranker
        self.rerank_candidates = rerank_candidates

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
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
        lineage_ids: list[str] | None = None,
    ) -> SearchResponse:
        t_start = time.perf_counter()
        timings = SearchTimings()

        # 1. Embed query with graceful lexical degradation on provider failure
        t_emb = time.perf_counter()
        modal_query = ModalInput(text=query, image_bytes=image_bytes)
        q_vec: list[float] | None = None
        try:
            q_vec = await self.embedder.embed_query(modal_query)
        except Exception:
            q_vec = None
        timings.embed_ms = round((time.perf_counter() - t_emb) * 1000.0, 2)

        # 2. Auto-refresh due staged partitions (fast no-op when nothing is due) + TOC Soft Scoping
        t_tree = time.perf_counter()
        toc_priors: dict[tuple[str, str], float] = {}
        now = datetime.now(UTC)
        if temporal_mode != "point_in_time":
            await self.storage.activate_due_staged(now)
        if tree_boost_enabled and temporal_mode != "point_in_time" and q_vec is not None:
            toc_vecs = await self.storage.get_active_toc_vectors(collection.collection_id)
            toc_priors = score_toc_soft_scoping(q_vec, toc_vecs)
        timings.tree_prior_ms = round((time.perf_counter() - t_tree) * 1000.0, 2)

        # 3. 3-Way Modality-Stratified Recall + Bounded TOC Supplementary Recall
        t_rec = time.perf_counter()
        allowed_scope = {s.strip() for s in (lineage_ids or []) if s and s.strip()}
        recall_k = max(top_k * 3, self.rerank_candidates, 20)
        if allowed_scope:
            recall_k = max(recall_k * 4, 80)

        def _in_scope(ch: ChunkRecord) -> bool:
            if not allowed_scope:
                return True
            return ch.lineage_id in allowed_scope or ch.external_id in allowed_scope

        if temporal_mode == "point_in_time":
            target_valid = at_time or now
            text_vec_hits, vis_vec_hits, lex_hits = await self.storage.search_point_in_time(
                collection.collection_id,
                q_vec or [],
                query,
                target_valid,
                at_tx_time=at_tx_time,
                top_k=recall_k,
            )
            toc_recall_chunks: list[ChunkRecord] = []
        else:
            if q_vec is not None:
                text_vec_hits = await self.storage.vector_search_active(
                    collection.collection_id, q_vec, top_k=recall_k, modality="text", as_of_valid=now
                )
                vis_vec_hits = await self.storage.vector_search_active(
                    collection.collection_id,
                    q_vec,
                    top_k=recall_k,
                    modality="visual_region",
                    as_of_valid=now,
                )
            else:
                text_vec_hits = []
                vis_vec_hits = []

            lex_hits = await self.storage.bm25_search_active(
                collection.collection_id, query, top_k=recall_k, as_of_valid=now
            )

            # Bounded TOC Supplementary Recall: fetch up to 2 chunks from top-2 matching sections
            toc_recall_chunks = []
            if toc_priors:
                top_sections = [
                    sec_key
                    for sec_key, sc in sorted(
                        toc_priors.items(), key=lambda kv: kv[1], reverse=True
                    )
                    if sc >= 0.30 and (not allowed_scope or sec_key[0] in allowed_scope)
                ][:2]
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
            # pull active chunks directly from those lineages and score against query vector.
            if temporal_mode != "point_in_time" and (len(text_vec_hits) + len(vis_vec_hits) + len(lex_hits)) < top_k:
                seen_ids = {ch.chunk_id for ch, _ in text_vec_hits} | {ch.chunk_id for ch, _ in vis_vec_hits}
                q_arr = np.asarray(q_vec, dtype=np.float32) if q_vec is not None else None
                q_norm = float(np.linalg.norm(q_arr)) if q_arr is not None else 0.0
                col_lineages = await self.storage.list_lineages(collection.collection_id, include_deleted=False)
                matched_lids = [
                    ln.lineage_id
                    for ln in col_lineages
                    if ln.lineage_id in allowed_scope or ln.external_id in allowed_scope
                ]
                for lid in matched_lids:
                    for ch in await self.storage.get_active_chunks_for_lineage(lid):
                        if ch.chunk_id in seen_ids:
                            continue
                        if ch.valid_from > now or (ch.valid_to is not None and ch.valid_to <= now):
                            continue
                        sim = 0.0
                        if q_arr is not None and q_norm > 1e-8 and ch.embedding:
                            v_arr = np.asarray(ch.embedding, dtype=np.float32)
                            v_norm = float(np.linalg.norm(v_arr))
                            if v_norm > 1e-8 and v_arr.shape == q_arr.shape:
                                sim = float(np.dot(q_arr, v_arr) / (q_norm * v_norm))
                        if ch.modality == "visual_region":
                            vis_vec_hits.append((ch, sim))
                        else:
                            text_vec_hits.append((ch, sim))
                        seen_ids.add(ch.chunk_id)
                text_vec_hits.sort(key=lambda pair: pair[1], reverse=True)
                vis_vec_hits.sort(key=lambda pair: pair[1], reverse=True)

        timings.recall_ms = round((time.perf_counter() - t_rec) * 1000.0, 2)

        # 4. Merge & Fuse Channels (RRF with PENDING compensation OR Quality-Gated PoTAS)
        merged: dict[str, dict] = {}

        def _ensure(ch: ChunkRecord) -> dict:
            return merged.setdefault(
                ch.chunk_id,
                {
                    "chunk": ch,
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
                w = 0.72 if ch.embed_status == "PENDING" else 0.28
                e["fused"] += w * cal_bm25.get(ch.chunk_id, 0.0)
        else:
            rrf_k = 60.0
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
                e["fused"] += 1.0 / (rrf_k + rank)
                if ch.embed_status == "PENDING":
                    e["fused"] += 0.85 / (rrf_k + rank)

        # Inject bounded TOC supplementary recall chunks (rescues section-relevant chunks missed by direct recall)
        for ch in toc_recall_chunks:
            if ch.chunk_id not in merged:
                e = _ensure(ch)
                prior = toc_priors.get((ch.lineage_id, ch.section_path), 0.30)
                e["tree_prior_score"] = prior
                e["fused"] += (0.18 * prior) if fusion_mode == "potas" else (0.008 * prior)

        # Apply Top-Down Soft Scoping Prior Boost (bounded non-exclusive, never hard-filters!)
        if toc_priors:
            for e in merged.values():
                ch: ChunkRecord = e["chunk"]
                prior = toc_priors.get((ch.lineage_id, ch.section_path))
                if prior is not None:
                    e["tree_prior_score"] = prior
                    boost_scale = 0.12 if fusion_mode == "potas" else 0.004
                    e["fused"] += boost_scale * prior

        ranked = sorted(merged.values(), key=lambda x: x["fused"], reverse=True)

        # Modality-stratified candidate budget into reranker:
        # Reserve up to 3 slots for quality-gated visual_region hits so dense+BM25 text hits
        # cannot evict top visual charts before cross-modal reranking!
        budget = max(top_k, self.rerank_candidates)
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
                    # Replace lowest-scoring text entries at the tail of `candidates`
                    replaced = 0
                    for v_item in extra_visuals:
                        for i in range(len(candidates) - 1, -1, -1):
                            if candidates[i]["chunk"].modality != "visual_region":
                                candidates[i] = v_item
                                replaced += 1
                                break
                        if replaced >= len(extra_visuals):
                            break

        # 5. Budgeted Cross-Modal Rerank (`accurate` mode)
        t_rr = time.perf_counter()
        if latency_mode == "accurate" and candidates and self.reranker.provider_name != "none":
            doc_inputs: list[ModalInput] = []
            for item in candidates:
                ch = item["chunk"]
                img_data = None
                if ch.modality == "visual_region" and ch.blob_uri and self.reranker.supports_vision:
                    img_data = self.cas.read_bytes(ch.blob_uri)
                doc_inputs.append(ModalInput(text=ch.text_content, image_bytes=img_data))

            try:
                rr_res = await self.reranker.rerank(
                    modal_query, doc_inputs, top_n=min(top_k, len(candidates))
                )
                final_entries = []
                for r in rr_res:
                    if 0 <= r.index < len(candidates):
                        ent = candidates[r.index]
                        ent["rerank_score"] = round(r.score, 6)
                        tp = ent.get("tree_prior_score") or 0.0
                        ent["final_score"] = round(0.92 * r.score + 0.08 * tp, 6)
                        final_entries.append(ent)
                final_entries.sort(key=lambda x: x["final_score"], reverse=True)
            except Exception:
                # Graceful fallback to fused order if external reranker errors
                final_entries = candidates[:top_k]
                for ent in final_entries:
                    ent["rerank_score"] = None
                    ent["final_score"] = round(ent["fused"], 6)
        else:
            final_entries = candidates[:top_k]
            for ent in final_entries:
                ent["rerank_score"] = None
                ent["final_score"] = round(ent["fused"], 6)
        timings.rerank_ms = round((time.perf_counter() - t_rr) * 1000.0, 2)

        # 6. Fetch Cross-Refs + Evolution Chains, then run FINAL Visibility Guard (zero awaits after check!)
        hit_ids = [ent["chunk"].chunk_id for ent in final_entries]
        xref_map = await self.storage.get_cross_refs_for_chunks(hit_ids)
        has_pending = await self.storage.has_pending_embeddings(collection.collection_id)
        chains_by_id: dict[str, list[ChunkRecord]] = {}
        if temporal_mode == "timeline_diff":
            for ent in final_entries:
                ch = ent["chunk"]
                chains_by_id[ch.chunk_id] = await self.storage.get_anchor_chain(
                    collection.collection_id, ch.anchor_id
                )

        if temporal_mode != "point_in_time" and final_entries:
            still_live = await self.storage.filter_active_chunk_ids(
                collection.collection_id, hit_ids, as_of_valid=datetime.now(UTC)
            )
            final_entries = [ent for ent in final_entries if ent["chunk"].chunk_id in still_live]

        hits: list[SearchHit] = []
        for ent in final_entries:
            ch = ent["chunk"]
            chain = chains_by_id.get(ch.chunk_id, [])
            if temporal_mode == "timeline_diff":
                env_parts = [format_context_envelope(c) for c in chain]
                envelope = "\n---\n".join(env_parts) if env_parts else format_context_envelope(ch)
            else:
                envelope = format_context_envelope(ch)

            hits.append(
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
                )
            )

        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        return SearchResponse(
            collection=collection.name,
            query=query,
            temporal_mode=temporal_mode,
            latency_mode=latency_mode,
            fusion_mode=fusion_mode,
            tree_boost_enabled=tree_boost_enabled,
            index_freshness="partial_pending" if has_pending else "ready",
            at_time=at_time,
            at_tx_time=at_tx_time,
            hits=hits,
            timings=timings,
        )
