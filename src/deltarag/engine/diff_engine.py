from __future__ import annotations

import asyncio
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from deltarag.engine.hasher import (
    compute_embed_cache_key,
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
    phash_hamming_distance,
)
from deltarag.engine.toc_semantics import build_toc_node_vectors
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    ConcurrencyConflictError,
    CrossRefEdge,
    DeleteReceipt,
    DiffEvent,
    DiffReceipt,
    DiffSummary,
    LineageEdge,
    ParsedUnit,
    StageTimings,
    TocNode,
    TocNodeVector,
)
from deltarag.parsers.base import BaseParser, ParseResult
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs
from deltarag.providers.base import BaseEmbedder, ModalInput
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc, intersect_valid, partition_for_valid
from deltarag.storage.cas import LocalCAS

HUNGARIAN_MATCH_THRESHOLD = 0.72
CONTAINMENT_THRESHOLD = 0.45
SPLIT_MERGE_COVERAGE_THRESHOLD = 0.60
SPLIT_MERGE_MAX_SIBLING_JACCARD = 0.35
MAX_CONCURRENCY_RETRIES = 4

_TOK_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")


def _tokens(text: str) -> set[str]:
    return set(_TOK_RE.findall(text.lower()))


def _jaccard(ta: set[str], tb: set[str]) -> float:
    if not ta or not tb:
        return 0.0
    union = len(ta | tb)
    return len(ta & tb) / union if union > 0 else 0.0


def _asymmetric_containment(text_a: str, text_b: str) -> float:
    """Asymmetric Containment Overlap: |T(A) ∩ T(B)| / min(|T(A)|, |T(B)|).

    Unlike symmetric Jaccard (whose ceiling on a 50/50 split is 0.5), asymmetric containment
    approaches 1.0 whenever a child chunk is a clean split of a parent (or parent merges children).
    """
    ta = _tokens(text_a)
    tb = _tokens(text_b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    return inter / min(len(ta), len(tb))


def _cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def _collect_section_paths(nodes: list[TocNode]) -> list[str]:
    out: list[str] = []

    def _walk(items: list[TocNode]) -> None:
        for n in items:
            out.append(n.section_path)
            if n.children:
                _walk(n.children)

    _walk(nodes)
    return out


def _interval_covers(
    outer_vf: datetime,
    outer_vt: datetime | None,
    inner_vf: datetime,
    inner_vt: datetime | None,
) -> bool:
    """Return True iff [outer_vf, outer_vt) completely covers [inner_vf, inner_vt)."""
    ovf = ensure_utc(outer_vf)
    ivf = ensure_utc(inner_vf)
    if ovf > ivf:
        return False
    if outer_vt is None:
        return True
    if inner_vt is None:
        return False
    return ensure_utc(outer_vt) >= ensure_utc(inner_vt)


class DeltaDiffEngine:
    """v0.2+ Delta Diff Engine:
    - Cryptographic BLAKE3 Exact-Hash Reuse + Content-Addressed Embedding Cache
    - Occurrence-Aware Duplicate Matching + Bi-Temporal Location Revisions (`shifted`)
    - Sound Two-Stage Evolution DAG Alignment (Dummy-Slack Hungarian + Coverage-Gated SPLIT/MERGE)
    - True Bi-Temporal Interval Subtraction + Optimistic Concurrency Retry
    - LSM Dual-Track Async Embedding with Cross-Partition CAS Guard & TOC Backfill
    """

    def __init__(
        self,
        storage: StorageBackend,
        cas: LocalCAS,
        parser: BaseParser,
        embedder: BaseEmbedder,
        churn_threshold: float = 0.25,
    ) -> None:
        self.storage = storage
        self.cas = cas
        self.parser = parser
        self.embedder = embedder
        self.churn_threshold = churn_threshold
        self._bg_tasks: set[asyncio.Task] = set()

    def _model_fingerprint(self) -> str:
        return f"{self.embedder.provider_name}:{self.embedder.model_name}"

    def _two_stage_evolution_align(
        self,
        inserted_units: list[ParsedUnit],
        inserted_vectors: list[list[float] | None],
        expired_chunks: list[ChunkRecord],
    ) -> tuple[
        dict[int, tuple[ChunkRecord, float, int | None]],
        list[tuple[int, int, str, float, float]],
    ]:
        """Sound Two-Stage Evolution DAG Alignment:
        Stage A: Exclusive, coverage-gated (>=0.60) & low-sibling-overlap (<0.35 Jaccard)
                 1->N SPLIT and N->1 MERGE detection via Asymmetric Containment.
        Stage B: Dummy-Slack Exact Hungarian (`linear_sum_assignment`) strictly over the valid
                 subgraph `score >= HUNGARIAN_MATCH_THRESHOLD` so a valid 1:1 match is NEVER
                 sacrificed for invalid pairs.
        """
        n_new = len(inserted_units)
        n_old = len(expired_chunks)
        if n_new == 0 or n_old == 0:
            return {}, []

        old_toks = [_tokens(c.text_content) if c.modality == "text" else set() for c in expired_chunks]
        new_toks = [_tokens(u.text_content) if u.modality == "text" else set() for u in inserted_units]

        # Candidate SPLIT groups: (coverage, oi, [(ni, sim, cont), ...])
        split_candidates: list[tuple[float, int, list[tuple[int, float, float]]]] = []
        for oi, old_ch in enumerate(expired_chunks):
            if old_ch.modality != "text" or not old_toks[oi]:
                continue
            len_old = len(old_toks[oi])
            raw_kids: list[tuple[float, int, float]] = []
            for ni, u in enumerate(inserted_units):
                if u.modality != "text" or not new_toks[ni]:
                    continue
                len_new = len(new_toks[ni])
                if len_new < len_old * 0.85:
                    cont = len(old_toks[oi] & new_toks[ni]) / min(len_old, len_new)
                    if cont >= CONTAINMENT_THRESHOLD:
                        sim = (
                            _cosine(inserted_vectors[ni], old_ch.embedding)
                            if inserted_vectors[ni] is not None
                            else cont
                        )
                        raw_kids.append((cont, ni, sim))
            if len(raw_kids) < 2:
                continue
            raw_kids.sort(key=lambda x: (x[0], len(new_toks[x[1]])), reverse=True)
            chosen_kids: list[tuple[int, float, float]] = []
            covered: set[str] = set()
            for cont, ni, sim in raw_kids:
                if any(
                    _jaccard(new_toks[ni], new_toks[prev_ni]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                    for prev_ni, _, _ in chosen_kids
                ):
                    continue
                chosen_kids.append((ni, round(sim, 4), round(cont, 4)))
                covered |= old_toks[oi] & new_toks[ni]
            coverage = len(covered) / len_old
            if len(chosen_kids) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
                split_candidates.append((coverage, oi, chosen_kids))

        # Candidate MERGE groups: (coverage, ni, [(oi, sim, cont), ...])
        merge_candidates: list[tuple[float, int, list[tuple[int, float, float]]]] = []
        for ni, u in enumerate(inserted_units):
            if u.modality != "text" or not new_toks[ni]:
                continue
            len_new = len(new_toks[ni])
            raw_parents: list[tuple[float, int, float]] = []
            for oi, old_ch in enumerate(expired_chunks):
                if old_ch.modality != "text" or not old_toks[oi]:
                    continue
                len_old = len(old_toks[oi])
                if len_old < len_new * 0.85:
                    cont = len(old_toks[oi] & new_toks[ni]) / min(len_old, len_new)
                    if cont >= CONTAINMENT_THRESHOLD:
                        sim = (
                            _cosine(inserted_vectors[ni], old_ch.embedding)
                            if inserted_vectors[ni] is not None
                            else cont
                        )
                        raw_parents.append((cont, oi, sim))
            if len(raw_parents) < 2:
                continue
            raw_parents.sort(key=lambda x: (x[0], len(old_toks[x[1]])), reverse=True)
            chosen_parents: list[tuple[int, float, float]] = []
            covered = set()
            for cont, oi, sim in raw_parents:
                if any(
                    _jaccard(old_toks[oi], old_toks[prev_oi]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                    for prev_oi, _, _ in chosen_parents
                ):
                    continue
                chosen_parents.append((oi, round(sim, 4), round(cont, 4)))
                covered |= old_toks[oi] & new_toks[ni]
            coverage = len(covered) / len_new
            if len(chosen_parents) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
                merge_candidates.append((coverage, ni, chosen_parents))

        # Claim SPLIT & MERGE groups exclusively in descending coverage order
        dag_triples: list[tuple[int, int, str, float, float]] = []
        claimed_new: set[int] = set()
        claimed_old: set[int] = set()

        combined_groups: list[tuple[float, str, int, list[tuple[int, float, float]]]] = [
            (cov, "split", oi, kids) for cov, oi, kids in split_candidates
        ] + [(cov, "merged", ni, parents) for cov, ni, parents in merge_candidates]
        combined_groups.sort(key=lambda x: x[0], reverse=True)

        for _cov, kind, anchor_idx, members in combined_groups:
            if kind == "split":
                oi = anchor_idx
                if oi in claimed_old:
                    continue
                free_kids = [m for m in members if m[0] not in claimed_new]
                if len(free_kids) < 2:
                    continue
                cov_check = len(set().union(*(old_toks[oi] & new_toks[k[0]] for k in free_kids))) / len(old_toks[oi])
                if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                    continue
                claimed_old.add(oi)
                for ni, sim, cont in free_kids:
                    claimed_new.add(ni)
                    dag_triples.append((oi, ni, "split", sim, cont))
            else:
                ni = anchor_idx
                if ni in claimed_new:
                    continue
                free_parents = [m for m in members if m[0] not in claimed_old]
                if len(free_parents) < 2:
                    continue
                cov_check = len(set().union(*(old_toks[p[0]] & new_toks[ni] for p in free_parents))) / len(new_toks[ni])
                if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                    continue
                claimed_new.add(ni)
                for oi, sim, cont in free_parents:
                    claimed_old.add(oi)
                    dag_triples.append((oi, ni, "merged", sim, cont))

        # Stage B: Dummy-Slack Exact Hungarian over remaining unclaimed (inserted, expired) pairs
        rem_new = [i for i in range(n_new) if i not in claimed_new]
        rem_old = [j for j in range(n_old) if j not in claimed_old]
        matched_1to1: dict[int, tuple[ChunkRecord, float, int | None]] = {}

        if rem_new and rem_old:
            r_cnt = len(rem_new)
            c_cnt = len(rem_old)
            # Columns 0..c_cnt-1: real pairs (valid >= threshold else -1e6); columns c_cnt..c_cnt+r_cnt-1: 0.0 dummy slack
            invalid_penalty = -1e6
            aug_mat = np.zeros((r_cnt, c_cnt + r_cnt), dtype=np.float64)
            aug_mat[:, :c_cnt] = invalid_penalty
            raw_scores = np.zeros((r_cnt, c_cnt), dtype=np.float64)
            dist_cache: dict[tuple[int, int], int | None] = {}

            for ri, ni in enumerate(rem_new):
                u = inserted_units[ni]
                vec = inserted_vectors[ni]
                for ci, oi in enumerate(rem_old):
                    old_ch = expired_chunks[oi]
                    if u.modality != old_ch.modality:
                        continue
                    cos = (
                        _cosine(vec, old_ch.embedding)
                        if vec is not None and old_ch.embedding is not None
                        else _asymmetric_containment(u.text_content, old_ch.text_content)
                    )
                    if u.modality == "visual_region":
                        dist = phash_hamming_distance(u.perceptual_hash, old_ch.perceptual_hash)
                        dist_cache[(ni, oi)] = dist
                        phash_sim = (1.0 - dist / 64.0) if dist is not None else cos
                        sec_bonus = 0.08 if u.section_path == old_ch.section_path else 0.0
                        sc = 0.55 * cos + 0.37 * phash_sim + sec_bonus
                    else:
                        dist_cache[(ni, oi)] = None
                        sec_bonus = 0.18 if u.section_path == old_ch.section_path else 0.0
                        sc = 0.82 * cos + sec_bonus
                    raw_scores[ri, ci] = sc
                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                        aug_mat[ri, ci] = sc

            row_ind, col_ind = linear_sum_assignment(-aug_mat)
            for ri, ci in zip(row_ind, col_ind, strict=False):
                ci_int = int(ci)
                if ci_int < c_cnt:
                    sc = float(raw_scores[int(ri), ci_int])
                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                        ni = rem_new[int(ri)]
                        oi = rem_old[ci_int]
                        matched_1to1[ni] = (expired_chunks[oi], round(sc, 4), dist_cache.get((ni, oi)))

        return matched_1to1, dag_triples

    async def _async_backfill_embeddings(
        self,
        *,
        collection_id: str,
        lineage_id: str,
        version: int,
        doc_title: str,
        toc_tree: list[TocNode],
        all_version_chunks: list[ChunkRecord],
        pending_records: list[ChunkRecord],
        modal_inputs: list[ModalInput],
        cache_keys: list[str],
        is_staged: bool,
    ) -> None:
        """LSM Background Micro-Batch Worker with Cross-Partition CAS Guard, Cache Write & TOC Backfill."""
        if not pending_records:
            return
        try:
            model_fp = self._model_fingerprint()
            dim = self.embedder.dimensions
            vectors = await self.embedder.embed_items(modal_inputs)

            cache_entries: list[tuple[str, str, int, list[float]]] = []
            vec_by_id: dict[str, list[float]] = {}
            for rec, ck, vec in zip(pending_records, cache_keys, vectors, strict=False):
                vec_by_id[rec.chunk_id] = vec
                cache_entries.append((ck, model_fp, dim, vec))
                await self.storage.cas_write_embedding(
                    chunk_id=rec.chunk_id,
                    generation=rec.generation,
                    exact_hash=rec.exact_hash,
                    embedding=vec,
                    is_staged=is_staged,
                    anchor_id=rec.anchor_id,
                )

            if cache_entries:
                await self.storage.put_cached_embeddings(cache_entries)

            # Backfill Multi-Prototype TOC Node Vectors once async chunk embeddings land
            if toc_tree:
                enriched = [
                    ch.model_copy(update={"embedding": vec_by_id.get(ch.chunk_id, ch.embedding)})
                    for ch in all_version_chunks
                ]
                toc_vecs = await build_toc_node_vectors(
                    collection_id=collection_id,
                    lineage_id=lineage_id,
                    version=version,
                    doc_title=doc_title,
                    toc_tree=toc_tree,
                    chunks_with_vecs=enriched,
                    embedder=self.embedder,
                    storage=self.storage,
                    model_fingerprint=model_fp,
                )
                if toc_vecs:
                    await self.storage.upsert_toc_vectors_for_version(
                        collection_id=collection_id,
                        lineage_id=lineage_id,
                        version=version,
                        toc_vectors=toc_vecs,
                    )
        except Exception:
            # Leave embed_status = PENDING so BM25 + RRF compensation keeps document searchable
            return

    async def upsert(
        self,
        *,
        collection: CollectionInfo,
        external_id: str,
        title: str,
        file_path: Path | None = None,
        text_content: str | None = None,
        source_format: str = "md",
        parsed_override: ParseResult | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
    ) -> DiffReceipt:
        if collection.embedding_dim != self.embedder.dimensions:
            raise ValueError(
                f"Embedding dimension mismatch: collection '{collection.name}' requires "
                f"{collection.embedding_dim}d, but active embedder outputs {self.embedder.dimensions}d."
            )

        last_err: ConcurrencyConflictError | None = None
        for attempt in range(MAX_CONCURRENCY_RETRIES):
            try:
                return await self._upsert_once(
                    collection=collection,
                    external_id=external_id,
                    title=title,
                    file_path=file_path,
                    text_content=text_content,
                    source_format=source_format,
                    parsed_override=parsed_override,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    async_embed=async_embed,
                )
            except ConcurrencyConflictError as exc:
                last_err = exc
                await asyncio.sleep(0.015 * (attempt + 1))

        assert last_err is not None
        raise last_err

    async def _upsert_once(
        self,
        *,
        collection: CollectionInfo,
        external_id: str,
        title: str,
        file_path: Path | None,
        text_content: str | None,
        source_format: str,
        parsed_override: ParseResult | None,
        valid_from: datetime | None,
        valid_to: datetime | None,
        async_embed: bool,
    ) -> DiffReceipt:
        t_start = time.perf_counter()
        timings = StageTimings()

        now = datetime.now(UTC)
        # Ensure any due staged partitions & page_fingerprints are synced before diffing
        await self.storage.activate_due_staged(now)

        eff_valid_from = ensure_utc(valid_from) if valid_from is not None else now
        eff_valid_to = ensure_utc(valid_to) if valid_to is not None else None
        if eff_valid_to is not None and eff_valid_to <= eff_valid_from:
            raise ValueError("valid_to must be strictly greater than valid_from.")

        target_partition = partition_for_valid(eff_valid_from, eff_valid_to, now)
        is_staged = target_partition == "chunks_staged"
        model_changed = (
            collection.embed_provider != self.embedder.provider_name
            or collection.embed_model != self.embedder.model_name
        )

        prev_lineage = await self.storage.get_lineage_by_external_id(
            collection.collection_id, external_id
        )
        expected_base_version = prev_lineage.current_version if prev_lineage else 0

        # Load ALL current-truth (`tx_to = INF`) facts across active/staged/history for exact overlap
        all_live_facts: list[ChunkRecord] = []
        if prev_lineage:
            all_live_facts = await self.storage.get_live_facts_for_lineage(prev_lineage.lineage_id)

        overlapping_facts = [
            ch
            for ch in all_live_facts
            if intersect_valid(ch.valid_from, ch.valid_to, eff_valid_from, eff_valid_to) is not None
        ]
        prev_active_for_skip = [
            ch for ch in all_live_facts if ch.status == "CURRENT"
        ] if (prev_lineage and not prev_lineage.is_deleted and target_partition == "chunks_active") else []

        # Stage 0 & 1: Layout-Aware Parse (Tall-Box XY-Cut + Sound Page Skip)
        t_parse = time.perf_counter()
        if parsed_override is not None:
            parsed = parsed_override
        elif file_path is not None:
            parsed = self.parser.parse_file(
                file_path,
                title=title,
                prev_page_fingerprints=(
                    prev_lineage.page_fingerprints
                    if (
                        prev_lineage
                        and not prev_lineage.is_deleted
                        and target_partition == "chunks_active"
                        and not model_changed
                    )
                    else None
                ),
                prev_active_chunks=prev_active_for_skip if not model_changed else [],
            )
        elif text_content is not None:
            parsed = self.parser.parse_text(text_content, title=title, source_format=source_format)
        else:
            raise ValueError("Either file_path, text_content, or parsed_override must be provided.")

        # Defensive invariant: guarantee every ParsedUnit carries a valid BLAKE3 exact_hash
        # so custom parsers or `parsed_override` callers can never collide on empty cache keys.
        for unit in parsed.units:
            if not unit.exact_hash:
                if unit.modality == "visual_region" and unit.image_bytes:
                    unit.exact_hash = compute_visual_exact_hash(unit.image_bytes, unit.text_content)
                    if not unit.perceptual_hash:
                        try:
                            unit.perceptual_hash = compute_phash(unit.image_bytes)
                        except Exception:
                            unit.perceptual_hash = None
                else:
                    unit.exact_hash = compute_text_exact_hash(unit.text_content)

        timings.parse_ms = round((time.perf_counter() - t_parse) * 1000.0, 2)

        # Stage 2: Occurrence-Aware Cryptographic BLAKE3 Exact-Hash Set Diff over Overlapping Facts
        t_diff = time.perf_counter()
        old_buckets: dict[tuple[str, str], list[ChunkRecord]] = {}
        for ch in overlapping_facts:
            old_buckets.setdefault((ch.modality, ch.exact_hash), []).append(ch)

        reused_pairs: list[tuple[ChunkRecord, ParsedUnit]] = []
        # interval_reuse_pairs: identical hash & location, but old valid interval did NOT fully cover new window
        interval_reuse_pairs: list[tuple[ChunkRecord, ParsedUnit]] = []
        shifted_pairs: list[tuple[ChunkRecord, ParsedUnit]] = []
        inserted_units: list[ParsedUnit] = []

        for unit in parsed.units:
            key = (unit.modality, unit.exact_hash)
            bucket = old_buckets.get(key) if not model_changed else None
            if bucket:
                # Occurrence-aware match: prefer same section, closest page, and full interval coverage
                best_idx = min(
                    range(len(bucket)),
                    key=lambda idx: (
                        0 if bucket[idx].section_path == unit.section_path else 1,
                        abs((bucket[idx].page_num or 0) - (unit.page_num or 0)),
                        0 if bucket[idx].bbox == unit.bbox else 1,
                        0
                        if _interval_covers(
                            bucket[idx].valid_from,
                            bucket[idx].valid_to,
                            eff_valid_from,
                            eff_valid_to,
                        )
                        else 1,
                    ),
                )
                matched_old = bucket.pop(best_idx)
                moved_loc = (
                    matched_old.page_num != unit.page_num
                    or matched_old.section_path != unit.section_path
                    or matched_old.bbox != unit.bbox
                )
                covers_fully = _interval_covers(
                    matched_old.valid_from,
                    matched_old.valid_to,
                    eff_valid_from,
                    eff_valid_to,
                )
                if moved_loc:
                    shifted_pairs.append((matched_old, unit))
                elif covers_fully:
                    reused_pairs.append((matched_old, unit))
                else:
                    interval_reuse_pairs.append((matched_old, unit))
            else:
                inserted_units.append(unit)

        expired_chunks: list[ChunkRecord] = []
        for rem in old_buckets.values():
            expired_chunks.extend(rem)

        timings.diff_ms = round((time.perf_counter() - t_diff) * 1000.0, 2)

        # Persist visual region PNGs into Local CAS (150 DPI index + optional 500 DPI hi-res)
        new_blobs: list[tuple[str, str, int]] = []
        for unit in inserted_units:
            if unit.modality == "visual_region" and unit.image_bytes:
                uri, sha, size = self.cas.put_bytes(unit.image_bytes, ext="png")
                unit.blob_uri = uri
                new_blobs.append((uri, sha, size))
                if unit.hi_res_image_bytes:
                    h_uri, h_sha, h_size = self.cas.put_bytes(unit.hi_res_image_bytes, ext="png")
                    unit.hi_res_blob_uri = h_uri
                    new_blobs.append((h_uri, h_sha, h_size))

        # Stage 3: Content-Addressed Embedding Cache + Incremental Multimodal Embedding
        # Decouple volatile `section_path` from dense embedding input so heading renames reuse cached vectors!
        t_embed = time.perf_counter()
        model_fp = self._model_fingerprint()
        dim = self.embedder.dimensions
        unit_cache_keys = [
            compute_embed_cache_key(
                model_fingerprint=model_fp,
                dimensions=dim,
                modality=u.modality,
                input_hash=u.exact_hash,
            )
            for u in inserted_units
        ]
        cached_map = (
            await self.storage.get_cached_embeddings(unit_cache_keys)
            if unit_cache_keys
            else {}
        )

        modal_inputs = [
            ModalInput(
                text=u.text_content,
                image_bytes=(
                    (u.image_bytes or (self.cas.read_bytes(u.blob_uri) if u.blob_uri else None))
                    if u.modality == "visual_region"
                    else None
                ),
            )
            for u in inserted_units
        ]

        inserted_vectors: list[list[float] | None] = [
            cached_map.get(ck) for ck in unit_cache_keys
        ]
        miss_indices = [i for i, vec in enumerate(inserted_vectors) if vec is None]

        if miss_indices and not async_embed:
            # Deduplicate identical cache-miss items in the same commit
            unique_miss_keys: list[str] = []
            unique_miss_inputs: list[ModalInput] = []
            seen_miss: set[str] = set()
            for idx in miss_indices:
                ck = unit_cache_keys[idx]
                if ck not in seen_miss:
                    seen_miss.add(ck)
                    unique_miss_keys.append(ck)
                    unique_miss_inputs.append(modal_inputs[idx])

            fresh_vecs = list(await self.embedder.embed_items(unique_miss_inputs))
            fresh_map = dict(zip(unique_miss_keys, fresh_vecs, strict=False))
            await self.storage.put_cached_embeddings(
                [(ck, model_fp, dim, vec) for ck, vec in fresh_map.items()]
            )
            for idx in miss_indices:
                inserted_vectors[idx] = fresh_map.get(unit_cache_keys[idx])

        timings.embed_ms = round((time.perf_counter() - t_embed) * 1000.0, 2)

        # Stage 4: Sound Two-Stage Evolution DAG Alignment
        t_align = time.perf_counter()
        matched_1to1, dag_triples = self._two_stage_evolution_align(
            inserted_units, inserted_vectors, expired_chunks
        )
        timings.align_ms = round((time.perf_counter() - t_align) * 1000.0, 2)

        # Assemble Commit Records, Bi-Temporal Shifted Revisions, Lineage Edges, Cross-Refs & Diff Events
        next_ver = expected_base_version + 1
        lineage_id_hint = prev_lineage.lineage_id if prev_lineage else ""
        known_sections = _collect_section_paths(parsed.toc_tree)

        diff_events: list[DiffEvent] = []
        inserted_records: list[ChunkRecord] = []
        pending_records: list[ChunkRecord] = []
        pending_inputs: list[ModalInput] = []
        pending_keys: list[str] = []
        lineage_edges: list[LineageEdge] = []
        cross_refs: list[CrossRefEdge] = []
        expired_for_subtraction: list[str] = [c.chunk_id for c in expired_chunks]

        new_dag_info: dict[int, list[tuple[ChunkRecord, str, float, float]]] = {}
        for oi, ni, rel, sim, cont in dag_triples:
            new_dag_info.setdefault(ni, []).append((expired_chunks[oi], rel, sim, cont))

        status_for_new = (
            "STAGED"
            if target_partition == "chunks_staged"
            else ("SUPERSEDED" if target_partition == "chunks_history" else "CURRENT")
        )

        # 4a. True zero-write reused chunks
        version_snapshot_chunks: list[ChunkRecord] = []
        for old_ch, _u in reused_pairs:
            version_snapshot_chunks.append(old_ch)
            diff_events.append(
                DiffEvent(
                    action="reused",
                    modality=old_ch.modality,
                    chunk_id=old_ch.chunk_id,
                    anchor_id=old_ch.anchor_id,
                    section_path=old_ch.section_path,
                    page_num=old_ch.page_num,
                    exact_hash=old_ch.exact_hash,
                    perceptual_hash=old_ch.perceptual_hash,
                    text_preview=old_ch.text_content[:260],
                    blob_uri=old_ch.blob_uri,
                    bbox=old_ch.bbox,
                )
            )

        # 4b. Zero-embed interval-extended reused chunks (exact hash + location, extending valid window)
        for old_ch, u in interval_reuse_pairs:
            expired_for_subtraction.append(old_ch.chunk_id)
            new_id = str(uuid.uuid4())
            reused_vec = old_ch.embedding
            if reused_vec is None:
                ck = compute_embed_cache_key(
                    model_fingerprint=model_fp,
                    dimensions=dim,
                    modality=old_ch.modality,
                    input_hash=old_ch.exact_hash,
                )
                reused_vec = (await self.storage.get_cached_embeddings([ck])).get(ck)
            rec = ChunkRecord(
                chunk_id=new_id,
                collection_id=collection.collection_id,
                lineage_id=lineage_id_hint,
                anchor_id=old_ch.anchor_id,
                version=next_ver,
                generation=old_ch.generation if reused_vec is None else next_ver,
                modality=old_ch.modality,
                exact_hash=old_ch.exact_hash,
                perceptual_hash=old_ch.perceptual_hash,
                section_path=u.section_path,
                text_content=old_ch.text_content,
                blob_uri=old_ch.blob_uri,
                hi_res_blob_uri=old_ch.hi_res_blob_uri,
                page_num=u.page_num,
                bbox=u.bbox or old_ch.bbox,
                valid_from=eff_valid_from,
                valid_to=eff_valid_to,
                tx_from=now,
                status=status_for_new,  # type: ignore[arg-type]
                embed_status="READY" if reused_vec is not None else "PENDING",
                doc_title=title,
                external_id=external_id,
                embedding=reused_vec,
            )
            inserted_records.append(rec)
            version_snapshot_chunks.append(rec)
            if reused_vec is None:
                ck = compute_embed_cache_key(
                    model_fingerprint=model_fp,
                    dimensions=dim,
                    modality=old_ch.modality,
                    input_hash=old_ch.exact_hash,
                )
                img_b = (
                    (u.image_bytes or (self.cas.read_bytes(old_ch.blob_uri) if old_ch.blob_uri else None))
                    if old_ch.modality == "visual_region"
                    else None
                )
                pending_records.append(rec)
                pending_inputs.append(ModalInput(text=old_ch.text_content, image_bytes=img_b))
                pending_keys.append(ck)
            lineage_edges.append(
                LineageEdge(
                    edge_id=str(uuid.uuid4()),
                    parent_chunk_id=old_ch.chunk_id,
                    child_chunk_id=new_id,
                    relation_type="shifted",
                    similarity=1.0,
                    containment_score=1.0,
                    parent_section=old_ch.section_path,
                    child_section=u.section_path,
                )
            )
            if old_ch.blob_uri:
                new_blobs.append((old_ch.blob_uri, "", 0))
            if old_ch.hi_res_blob_uri:
                new_blobs.append((old_ch.hi_res_blob_uri, "", 0))
            diff_events.append(
                DiffEvent(
                    action="reused",
                    modality=old_ch.modality,
                    chunk_id=new_id,
                    anchor_id=old_ch.anchor_id,
                    section_path=u.section_path,
                    page_num=u.page_num,
                    exact_hash=old_ch.exact_hash,
                    perceptual_hash=old_ch.perceptual_hash,
                    text_preview=old_ch.text_content[:260],
                    blob_uri=old_ch.blob_uri,
                    bbox=u.bbox or old_ch.bbox,
                )
            )

        # 4c. Bi-Temporal Shifted Revisions (zero re-embedding, preserves old page/section in historical PIT!)
        for old_ch, u in shifted_pairs:
            expired_for_subtraction.append(old_ch.chunk_id)
            new_id = str(uuid.uuid4())
            reused_vec = old_ch.embedding
            if reused_vec is None:
                ck = compute_embed_cache_key(
                    model_fingerprint=model_fp,
                    dimensions=dim,
                    modality=old_ch.modality,
                    input_hash=old_ch.exact_hash,
                )
                reused_vec = (await self.storage.get_cached_embeddings([ck])).get(ck)
            rec = ChunkRecord(
                chunk_id=new_id,
                collection_id=collection.collection_id,
                lineage_id=lineage_id_hint,
                anchor_id=old_ch.anchor_id,
                version=next_ver,
                generation=old_ch.generation if reused_vec is None else next_ver,
                modality=old_ch.modality,
                exact_hash=old_ch.exact_hash,
                perceptual_hash=old_ch.perceptual_hash,
                section_path=u.section_path,
                text_content=old_ch.text_content,
                blob_uri=old_ch.blob_uri,
                hi_res_blob_uri=old_ch.hi_res_blob_uri,
                page_num=u.page_num,
                bbox=u.bbox or old_ch.bbox,
                valid_from=eff_valid_from,
                valid_to=eff_valid_to,
                tx_from=now,
                status=status_for_new,  # type: ignore[arg-type]
                embed_status="READY" if reused_vec is not None else "PENDING",
                doc_title=title,
                external_id=external_id,
                embedding=reused_vec,
            )
            inserted_records.append(rec)
            version_snapshot_chunks.append(rec)
            if reused_vec is None:
                ck = compute_embed_cache_key(
                    model_fingerprint=model_fp,
                    dimensions=dim,
                    modality=old_ch.modality,
                    input_hash=old_ch.exact_hash,
                )
                img_b = (
                    (u.image_bytes or (self.cas.read_bytes(old_ch.blob_uri) if old_ch.blob_uri else None))
                    if old_ch.modality == "visual_region"
                    else None
                )
                pending_records.append(rec)
                pending_inputs.append(ModalInput(text=old_ch.text_content, image_bytes=img_b))
                pending_keys.append(ck)
            lineage_edges.append(
                LineageEdge(
                    edge_id=str(uuid.uuid4()),
                    parent_chunk_id=old_ch.chunk_id,
                    child_chunk_id=new_id,
                    relation_type="shifted",
                    similarity=1.0,
                    containment_score=1.0,
                    parent_section=old_ch.section_path,
                    child_section=u.section_path,
                )
            )
            if old_ch.blob_uri:
                new_blobs.append((old_ch.blob_uri, "", 0))
            if old_ch.hi_res_blob_uri:
                new_blobs.append((old_ch.hi_res_blob_uri, "", 0))
            diff_events.append(
                DiffEvent(
                    action="shifted",
                    modality=old_ch.modality,
                    chunk_id=new_id,
                    anchor_id=old_ch.anchor_id,
                    section_path=u.section_path,
                    page_num=u.page_num,
                    prev_page_num=old_ch.page_num,
                    exact_hash=old_ch.exact_hash,
                    perceptual_hash=old_ch.perceptual_hash,
                    text_preview=old_ch.text_content[:260],
                    blob_uri=old_ch.blob_uri,
                    bbox=u.bbox,
                )
            )

        # 4d. Newly inserted / modified / split / merged chunks
        split_count = 0
        merge_count = 0
        for ni, (u, vec) in enumerate(zip(inserted_units, inserted_vectors, strict=False)):
            new_chunk_id = str(uuid.uuid4())
            rel_type = None
            related_ids: list[str] = []
            prev_preview = None
            prev_blob = None
            m_score = None
            p_dist = None

            if ni in matched_1to1:
                old_ch, m_score, p_dist = matched_1to1[ni]
                anchor_id = old_ch.anchor_id
                prev_preview = old_ch.text_content[:260]
                prev_blob = old_ch.blob_uri
                rel_type = "modified"
                related_ids = [old_ch.chunk_id]
                lineage_edges.append(
                    LineageEdge(
                        edge_id=str(uuid.uuid4()),
                        parent_chunk_id=old_ch.chunk_id,
                        child_chunk_id=new_chunk_id,
                        relation_type="modified",
                        similarity=m_score,
                        containment_score=None,
                        parent_section=old_ch.section_path,
                        child_section=u.section_path,
                    )
                )
            elif ni in new_dag_info:
                parents = new_dag_info[ni]
                first_parent, rel_label, first_sim, _first_cont = parents[0]
                rel_type = rel_label  # "split" or "merged"
                anchor_id = first_parent.anchor_id if rel_label == "merged" else str(uuid.uuid4())
                prev_preview = first_parent.text_content[:260]
                m_score = first_sim
                related_ids = [p[0].chunk_id for p in parents]
                for old_ch, r_lbl, sim, cont in parents:
                    lineage_edges.append(
                        LineageEdge(
                            edge_id=str(uuid.uuid4()),
                            parent_chunk_id=old_ch.chunk_id,
                            child_chunk_id=new_chunk_id,
                            relation_type=r_lbl,  # type: ignore[arg-type]
                            similarity=sim,
                            containment_score=cont,
                            parent_section=old_ch.section_path,
                            child_section=u.section_path,
                        )
                    )
                if rel_label == "split":
                    split_count += 1
                else:
                    merge_count += 1
            else:
                anchor_id = str(uuid.uuid4())

            cross_refs.extend(
                extract_zero_llm_cross_refs(new_chunk_id, u.text_content, known_sections)
            )

            rec = ChunkRecord(
                chunk_id=new_chunk_id,
                collection_id=collection.collection_id,
                lineage_id=lineage_id_hint,
                anchor_id=anchor_id,
                version=next_ver,
                generation=next_ver,
                modality=u.modality,
                exact_hash=u.exact_hash,
                perceptual_hash=u.perceptual_hash,
                section_path=u.section_path,
                text_content=u.text_content,
                blob_uri=u.blob_uri,
                hi_res_blob_uri=u.hi_res_blob_uri,
                page_num=u.page_num,
                bbox=u.bbox,
                valid_from=eff_valid_from,
                valid_to=eff_valid_to,
                tx_from=now,
                status=status_for_new,  # type: ignore[arg-type]
                embed_status="PENDING" if vec is None else "READY",
                doc_title=title,
                external_id=external_id,
                embedding=vec,
            )
            inserted_records.append(rec)
            version_snapshot_chunks.append(rec)
            if vec is None:
                pending_records.append(rec)
                pending_inputs.append(modal_inputs[ni])
                pending_keys.append(unit_cache_keys[ni])

            diff_events.append(
                DiffEvent(
                    action="inserted",
                    modality=u.modality,
                    chunk_id=new_chunk_id,
                    anchor_id=anchor_id,
                    section_path=u.section_path,
                    page_num=u.page_num,
                    exact_hash=u.exact_hash,
                    perceptual_hash=u.perceptual_hash,
                    text_preview=u.text_content[:260],
                    prev_text_preview=prev_preview,
                    blob_uri=u.blob_uri,
                    prev_blob_uri=prev_blob,
                    bbox=u.bbox,
                    anchor_match_score=m_score,
                    phash_distance=p_dist,
                    relation_type=rel_type,  # type: ignore[arg-type]
                    related_chunk_ids=related_ids,
                )
            )

        for old_ch in expired_chunks:
            diff_events.append(
                DiffEvent(
                    action="expired",
                    modality=old_ch.modality,
                    chunk_id=old_ch.chunk_id,
                    anchor_id=old_ch.anchor_id,
                    section_path=old_ch.section_path,
                    page_num=old_ch.page_num,
                    exact_hash=old_ch.exact_hash,
                    perceptual_hash=old_ch.perceptual_hash,
                    text_preview=old_ch.text_content[:260],
                    blob_uri=old_ch.blob_uri,
                    bbox=old_ch.bbox,
                )
            )

        # Build Anti-Black-Hole Multi-Prototype TOC Node Vectors (cached by anchor hash -> 0 embeds on unchanged!)
        toc_vectors: list[TocNodeVector] = []
        if not pending_records:
            toc_vectors = await build_toc_node_vectors(
                collection_id=collection.collection_id,
                lineage_id=lineage_id_hint or "pending",
                version=next_ver,
                doc_title=title,
                toc_tree=parsed.toc_tree,
                chunks_with_vecs=version_snapshot_chunks,
                embedder=self.embedder,
                storage=self.storage,
                model_fingerprint=model_fp,
            )

        reused_total = len(reused_pairs) + len(interval_reuse_pairs)
        total_new = reused_total + len(shifted_pairs) + len(inserted_units)
        skipped_embed = reused_total + len(shifted_pairs) + (len(inserted_units) - len(miss_indices))
        reuse_ratio = round(skipped_embed / total_new, 4) if total_new > 0 else 0.0

        # Stage 5: Atomic Three-Partition Bi-Temporal Commit with Optimistic Concurrency Guard
        t_commit = time.perf_counter()
        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        summary = DiffSummary(
            reused=reused_total,
            shifted=len(shifted_pairs),
            inserted=len(inserted_units),
            expired=len(expired_chunks),
            splits=split_count,
            merges=merge_count,
            total_new_units=total_new,
            pages_total=parsed.pages_total,
            pages_skipped=parsed.pages_skipped,
            reuse_ratio=reuse_ratio,
            llm_tokens_used=0,
            staged=is_staged,
            embed_status="PENDING" if pending_records else "READY",
            timings=timings,
        )

        lineage, committed_ver = await self.storage.commit_delta(
            collection_id=collection.collection_id,
            external_id=external_id,
            title=title,
            source_format=parsed.source_format,
            page_fingerprints=parsed.page_fingerprints,
            toc_tree=parsed.toc_tree,
            toc_vectors=toc_vectors,
            diff_summary=summary,
            diff_events=diff_events,
            lineage_edges=lineage_edges,
            cross_refs=cross_refs,
            expired_chunk_ids=expired_for_subtraction,
            shifted_updates=[],
            inserted_chunks=inserted_records,
            new_blobs=new_blobs,
            committed_at=now,
            valid_from=eff_valid_from,
            valid_to=eff_valid_to,
            is_staged=is_staged,
            expected_base_version=expected_base_version,
            version_snapshot_chunks=version_snapshot_chunks,
            use_commit_time_as_valid_from=(valid_from is None),
        )
        timings.commit_ms = round((time.perf_counter() - t_commit) * 1000.0, 2)
        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        summary.timings = timings

        # Dispatch LSM Async Micro-Batch Embedding Worker if any chunks are still PENDING
        if pending_records:
            task = asyncio.create_task(
                self._async_backfill_embeddings(
                    collection_id=collection.collection_id,
                    lineage_id=lineage.lineage_id,
                    version=committed_ver,
                    doc_title=title,
                    toc_tree=parsed.toc_tree,
                    all_version_chunks=version_snapshot_chunks,
                    pending_records=pending_records,
                    modal_inputs=pending_inputs,
                    cache_keys=pending_keys,
                    is_staged=is_staged,
                )
            )
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

        actual_committed = lineage.updated_at
        actual_vf = actual_committed if valid_from is None else eff_valid_from
        return DiffReceipt(
            collection=collection.name,
            lineage_id=lineage.lineage_id,
            external_id=external_id,
            title=title,
            version=committed_ver,
            committed_at=actual_committed,
            valid_from=actual_vf,
            valid_to=eff_valid_to,
            staged=is_staged,
            summary=summary,
            events=diff_events,
            lineage_edges=lineage_edges,
            cross_refs=cross_refs,
            toc_tree=parsed.toc_tree,
        )

    async def delete(
        self,
        *,
        collection: CollectionInfo,
        external_id: str,
        hard_delete: bool = False,
    ) -> DeleteReceipt:
        t0 = time.perf_counter()
        lineage = await self.storage.get_lineage_by_external_id(
            collection.collection_id, external_id
        )
        if not lineage:
            raise KeyError(f"Document '{external_id}' not found in collection '{collection.name}'.")

        blobs_purged = 0
        if hard_delete:
            deleted_count, zero_blobs = await self.storage.hard_delete_lineage(lineage.lineage_id)
            for uri in zero_blobs:
                if self.cas.delete_blob(uri):
                    blobs_purged += 1
        else:
            deleted_count = await self.storage.soft_delete_lineage(
                lineage.lineage_id, datetime.now(UTC)
            )

        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        return DeleteReceipt(
            collection=collection.name,
            lineage_id=lineage.lineage_id,
            external_id=external_id,
            hard_delete=hard_delete,
            archived_or_deleted_chunks=deleted_count,
            blobs_purged=blobs_purged,
            elapsed_ms=elapsed,
        )
