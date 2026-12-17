from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse import csr_matrix

from deltarag.config import LabConfig
from deltarag.engine.hasher import (
    compute_embed_cache_key,
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
    phash_hamming_distance,
)
from deltarag.engine.model_usage import (
    current_model_usage,
    measure_model_call,
    model_usage_scope,
)
from deltarag.engine.publication import check_cover, check_publication
from deltarag.engine.toc_semantics import build_toc_node_vectors
from deltarag.engine.usage import UsageRecorder
from deltarag.metadata_filter import KEEP_METADATA, KeepMetadata, normalize_attributes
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
    PublicationStatus,
    StageTimings,
    TocNode,
    TocNodeVector,
)
from deltarag.parsers.base import BaseParser, ParseResult
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs
from deltarag.parsers.pdf_snapshot_order import record_pdf_chunk_order
from deltarag.providers.base import BaseEmbedder, ModalInput
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc, intersect_valid, partition_for_valid
from deltarag.storage.cas import LocalCAS, purge_unreferenced_blob
from deltarag.storage.document_leases import DOCUMENT_LEASE_SECONDS
from deltarag.storage.ingest_jobs import IngestCommit, IngestLease
from deltarag.storage.tenant_context import system_rls_bypass, tenant_scope

logger = logging.getLogger(__name__)
HUNGARIAN_MATCH_THRESHOLD = 0.72
CONTAINMENT_THRESHOLD = 0.45
SPLIT_MERGE_COVERAGE_THRESHOLD = 0.60
SPLIT_MERGE_MAX_SIBLING_JACCARD = 0.35
SPLIT_MERGE_MIN_MEMBER_SHARE = 0.10
SPLIT_MERGE_MIN_INTER_TOKENS = 2
MAX_CONCURRENCY_RETRIES = 4
_LEASE_WAIT_MIN_SECONDS = 0.05
_LEASE_WAIT_MAX_SECONDS = 1.0
_document_writes: WeakValueDictionary[tuple[int, str, str], asyncio.Lock] = WeakValueDictionary()


def _require_document_lease(lost: asyncio.Event | None, external_id: str) -> None:
    if lost is not None and lost.is_set():
        raise ConcurrencyConflictError(f"Document write lease lost on '{external_id}'.")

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
        reuse_leaf_vectors: bool = False,
        lab: LabConfig | None = None,
        page_costs: tuple[float, float, float] = (20, 0.5, 2),
    ) -> None:
        self.storage = storage
        self.cas = cas
        self.parser = parser
        self.embedder = embedder
        self.lab = lab or LabConfig()
        self.page_costs = page_costs
        self.reuse_leaf_vectors = reuse_leaf_vectors
        self.churn_threshold = churn_threshold
        self._bg_tasks: set[asyncio.Task] = set()
        self._toc_lock: asyncio.Lock = asyncio.Lock()

    def _model_fingerprint(self) -> str:
        return f"{self.embedder.provider_name}:{self.embedder.model_name}"

    @staticmethod
    def _build_token_csr(token_sets: list[set[str]], vocab: dict[str, int]) -> csr_matrix:
        n_rows = len(token_sets)
        if n_rows == 0 or not vocab:
            return csr_matrix((n_rows, max(1, len(vocab))), dtype=np.int32)
        indptr = np.zeros(n_rows + 1, dtype=np.int32)
        indices_list: list[int] = []
        for i, toks in enumerate(token_sets):
            if toks:
                col_ids = sorted(vocab[t] for t in toks if t in vocab)
                indices_list.extend(col_ids)
            indptr[i + 1] = len(indices_list)
        indices = np.asarray(indices_list, dtype=np.int32)
        data = np.ones(len(indices_list), dtype=np.int32)
        return csr_matrix((data, indices, indptr), shape=(n_rows, len(vocab)), dtype=np.int32)

    @staticmethod
    def _solve_bipartite_components(
        r_cnt: int,
        c_cnt: int,
        valid_edges: list[tuple[int, int, float]],
    ) -> list[tuple[int, int, float]]:
        """Decompose valid bipartite edges into connected components and run exact dummy-slack Hungarian per component."""
        if not valid_edges:
            return []
        row_adj: list[list[tuple[int, float]]] = [[] for _ in range(r_cnt)]
        col_adj: list[list[int]] = [[] for _ in range(c_cnt)]
        for ri, ci, sc in valid_edges:
            row_adj[ri].append((ci, sc))
            col_adj[ci].append(ri)

        visited_r = [False] * r_cnt
        visited_c = [False] * c_cnt
        matched: list[tuple[int, int, float]] = []

        for start_r in range(r_cnt):
            if visited_r[start_r] or not row_adj[start_r]:
                continue
            comp_r: list[int] = []
            comp_c: list[int] = []
            q: deque[tuple[bool, int]] = deque([(True, start_r)])
            visited_r[start_r] = True
            while q:
                is_row, idx = q.popleft()
                if is_row:
                    comp_r.append(idx)
                    for ci, _ in row_adj[idx]:
                        if not visited_c[ci]:
                            visited_c[ci] = True
                            q.append((False, ci))
                else:
                    comp_c.append(idx)
                    for ri in col_adj[idx]:
                        if not visited_r[ri]:
                            visited_r[ri] = True
                            q.append((True, ri))

            if len(comp_r) == 1 and len(comp_c) == 1:
                ri = comp_r[0]
                ci, sc = row_adj[ri][0]
                matched.append((ri, ci, sc))
                continue

            comp_r.sort()
            comp_c.sort()
            r_map = {ri: i for i, ri in enumerate(comp_r)}
            c_map = {ci: j for j, ci in enumerate(comp_c)}
            lr = len(comp_r)
            lc = len(comp_c)
            invalid_penalty = -1e6
            aug_mat = np.zeros((lr, lc + lr), dtype=np.float64)
            aug_mat[:, :lc] = invalid_penalty
            score_lookup: dict[tuple[int, int], float] = {}
            for ri in comp_r:
                i = r_map[ri]
                for ci, sc in row_adj[ri]:
                    j = c_map[ci]
                    aug_mat[i, j] = sc
                    score_lookup[(i, j)] = sc

            row_ind, col_ind = linear_sum_assignment(-aug_mat)
            for i_raw, j_raw in zip(row_ind, col_ind, strict=False):
                i_int = int(i_raw)
                j_int = int(j_raw)
                if j_int < lc:
                    sc_val = score_lookup.get((i_int, j_int))
                    if sc_val is not None and sc_val >= HUNGARIAN_MATCH_THRESHOLD:
                        matched.append((comp_r[i_int], comp_c[j_int], sc_val))

        return matched

    def _two_stage_evolution_align(
        self,
        inserted_units: list[ParsedUnit],
        inserted_vectors: list[list[float] | None],
        expired_chunks: list[ChunkRecord],
    ) -> tuple[
        dict[int, tuple[ChunkRecord, float, int | None]],
        list[tuple[int, int, str, float, float]],
    ]:
        """Sound Two-Stage Evolution DAG Alignment (Exact Chunked CSR + Batched Cosine + Component Hungarian):
        Stage A: Exclusive, coverage-gated (>=0.60) & low-sibling-overlap (<0.35 Jaccard)
                 1->N SPLIT and N->1 MERGE detection via exact Asymmetric Containment (chunked int32 CSR).
        Stage B: Dummy-Slack Exact Hungarian over connected components of the valid subgraph
                 `score >= HUNGARIAN_MATCH_THRESHOLD` using single-pass normalized BLAS cosine.
        """
        n_new = len(inserted_units)
        n_old = len(expired_chunks)
        if n_new == 0 or n_old == 0:
            return {}, []

        old_toks = [_tokens(c.text_content) if c.modality == "text" else set() for c in expired_chunks]
        new_toks = [_tokens(u.text_content) if u.modality == "text" else set() for u in inserted_units]
        old_lens = [len(t) for t in old_toks]
        new_lens = [len(t) for t in new_toks]

        # Build shared vocabulary & binary int32 CSR matrices for exact O(nnz) intersection counts
        vocab: dict[str, int] = {}
        for toks in old_toks:
            for tok in toks:
                if tok not in vocab:
                    vocab[tok] = len(vocab)
        for toks in new_toks:
            for tok in toks:
                if tok not in vocab:
                    vocab[tok] = len(vocab)

        x_old = self._build_token_csr(old_toks, vocab)
        x_new = self._build_token_csr(new_toks, vocab)
        x_new_t = x_new.T.tocsc()

        raw_split_kids: dict[int, list[tuple[float, int]]] = {}
        raw_merge_parents: dict[int, list[tuple[float, int]]] = {}

        # Chunked int32 CSR multiplication + vectorized NumPy containment & min-share filtering
        # keeps peak memory bounded and avoids O(nnz) pure-Python scanning on 10K+ chunk catalogs.
        old_lens_arr = np.asarray(old_lens, dtype=np.int32)
        new_lens_arr = np.asarray(new_lens, dtype=np.int32)
        new_min_split = np.ceil(CONTAINMENT_THRESHOLD * new_lens_arr).astype(np.int32)
        old_min_merge = np.ceil(CONTAINMENT_THRESHOLD * old_lens_arr).astype(np.int32)
        old_min_share = np.maximum(
            SPLIT_MERGE_MIN_INTER_TOKENS,
            np.ceil(SPLIT_MERGE_MIN_MEMBER_SHARE * old_lens_arr).astype(np.int32),
        )
        new_min_share = np.maximum(
            SPLIT_MERGE_MIN_INTER_TOKENS,
            np.ceil(SPLIT_MERGE_MIN_MEMBER_SHARE * new_lens_arr).astype(np.int32),
        )

        row_block = 512
        for oi0 in range(0, n_old, row_block):
            oi1 = min(n_old, oi0 + row_block)
            inter_blk = (x_old[oi0:oi1] @ x_new_t).tocsr()
            if inter_blk.nnz == 0:
                continue
            row_counts = np.diff(inter_blk.indptr)
            rows = np.repeat(np.arange(oi0, oi1, dtype=np.int32), row_counts)
            cols = inter_blk.indices
            vals = inter_blk.data
            lo = old_lens_arr[rows]
            ln = new_lens_arr[cols]
            nonzero_both = (lo > 0) & (ln > 0)

            s_mask = (
                nonzero_both
                & (ln < lo * 0.85)
                & (vals >= new_min_split[cols])
                & (vals >= old_min_share[rows])
            )
            if bool(s_mask.any()):
                s_rows = rows[s_mask]
                s_cols = cols[s_mask]
                s_cont = vals[s_mask] / ln[s_mask]
                for oi_v, ni_v, cont_v in zip(s_rows.tolist(), s_cols.tolist(), s_cont.tolist(), strict=True):
                    if cont_v >= CONTAINMENT_THRESHOLD:
                        raw_split_kids.setdefault(oi_v, []).append((cont_v, ni_v))

            m_mask = (
                nonzero_both
                & (~s_mask)
                & (lo < ln * 0.85)
                & (vals >= old_min_merge[rows])
                & (vals >= new_min_share[cols])
            )
            if bool(m_mask.any()):
                m_rows = rows[m_mask]
                m_cols = cols[m_mask]
                m_cont = vals[m_mask] / lo[m_mask]
                for oi_v, ni_v, cont_v in zip(m_rows.tolist(), m_cols.tolist(), m_cont.tolist(), strict=True):
                    if cont_v >= CONTAINMENT_THRESHOLD:
                        raw_merge_parents.setdefault(ni_v, []).append((cont_v, oi_v))

        # Candidate SPLIT groups: (coverage, oi, [(ni, cont), ...])
        split_candidates: list[tuple[float, int, list[tuple[int, float]]]] = []
        for oi in sorted(raw_split_kids.keys()):
            raw_kids = raw_split_kids[oi]
            if len(raw_kids) < 2:
                continue
            raw_kids.sort(key=lambda x: (-x[0], -new_lens[x[1]], x[1]))
            chosen_kids: list[tuple[int, float]] = []
            covered: set[str] = set()
            old_t = old_toks[oi]
            old_l = old_lens[oi]
            for cont, ni in raw_kids:
                if len(covered) >= old_l:
                    break
                gain = (old_t & new_toks[ni]) - covered
                if not gain:
                    continue
                if any(
                    _jaccard(new_toks[ni], new_toks[prev_ni]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                    for prev_ni, _ in chosen_kids
                ):
                    continue
                chosen_kids.append((ni, round(cont, 4)))
                covered |= gain
            coverage = len(covered) / old_l
            if len(chosen_kids) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
                split_candidates.append((coverage, oi, chosen_kids))

        # Candidate MERGE groups: (coverage, ni, [(oi, cont), ...])
        merge_candidates: list[tuple[float, int, list[tuple[int, float]]]] = []
        for ni in sorted(raw_merge_parents.keys()):
            raw_parents = raw_merge_parents[ni]
            if len(raw_parents) < 2:
                continue
            raw_parents.sort(key=lambda x: (-x[0], -old_lens[x[1]], x[1]))
            chosen_parents: list[tuple[int, float]] = []
            covered = set()
            new_t = new_toks[ni]
            new_l = new_lens[ni]
            for cont, oi in raw_parents:
                if len(covered) >= new_l:
                    break
                gain = (old_toks[oi] & new_t) - covered
                if not gain:
                    continue
                if any(
                    _jaccard(old_toks[oi], old_toks[prev_oi]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                    for prev_oi, _ in chosen_parents
                ):
                    continue
                chosen_parents.append((oi, round(cont, 4)))
                covered |= gain
            coverage = len(covered) / new_l
            if len(chosen_parents) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
                merge_candidates.append((coverage, ni, chosen_parents))

        # Claim SPLIT & MERGE groups exclusively in descending coverage order
        dag_triples: list[tuple[int, int, str, float, float]] = []
        claimed_new: set[int] = set()
        claimed_old: set[int] = set()

        combined_groups: list[tuple[float, str, int, list[tuple[int, float]]]] = [
            (cov, "split", oi, kids) for cov, oi, kids in split_candidates
        ] + [(cov, "merged", ni, parents) for cov, ni, parents in merge_candidates]
        # Keep SPLIT before MERGE on equal coverage, then prefer the earliest anchor.
        combined_groups.sort(key=lambda x: (-x[0], x[1] != "split", x[2]))

        for _cov, kind, anchor_idx, members in combined_groups:
            if kind == "split":
                oi = anchor_idx
                if oi in claimed_old:
                    continue
                free_kids = [m for m in members if m[0] not in claimed_new]
                if len(free_kids) < 2:
                    continue
                cov_check = len(set().union(*(old_toks[oi] & new_toks[k[0]] for k in free_kids))) / old_lens[oi]
                if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                    continue
                claimed_old.add(oi)
                old_emb = expired_chunks[oi].embedding
                for ni, cont in free_kids:
                    claimed_new.add(ni)
                    sim = (
                        _cosine(inserted_vectors[ni], old_emb)
                        if inserted_vectors[ni] is not None and old_emb is not None
                        else cont
                    )
                    dag_triples.append((oi, ni, "split", round(sim, 4), cont))
            else:
                ni = anchor_idx
                if ni in claimed_new:
                    continue
                free_parents = [m for m in members if m[0] not in claimed_old]
                if len(free_parents) < 2:
                    continue
                cov_check = len(set().union(*(old_toks[p[0]] & new_toks[ni] for p in free_parents))) / new_lens[ni]
                if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                    continue
                claimed_new.add(ni)
                new_emb = inserted_vectors[ni]
                for oi, cont in free_parents:
                    claimed_old.add(oi)
                    old_emb = expired_chunks[oi].embedding
                    sim = (
                        _cosine(new_emb, old_emb)
                        if new_emb is not None and old_emb is not None
                        else cont
                    )
                    dag_triples.append((oi, ni, "merged", round(sim, 4), cont))

        # Stage B: Modality-partitioned batched BLAS cosine + connected-component Dummy-Slack Hungarian
        rem_new = [i for i in range(n_new) if i not in claimed_new]
        rem_old = [j for j in range(n_old) if j not in claimed_old]
        matched_1to1: dict[int, tuple[ChunkRecord, float, int | None]] = {}

        if rem_new and rem_old:
            for modality in ("text", "visual_region"):
                m_new = [ni for ni in rem_new if inserted_units[ni].modality == modality]
                m_old = [oi for oi in rem_old if expired_chunks[oi].modality == modality]
                if not m_new or not m_old:
                    continue

                lr = len(m_new)
                lc = len(m_old)

                # Pre-normalize available vectors once for BLAS cosine matmul
                vec_dim: int | None = None
                for ni in m_new:
                    v = inserted_vectors[ni]
                    if v:
                        vec_dim = len(v)
                        break
                if vec_dim is None:
                    for oi in m_old:
                        v = expired_chunks[oi].embedding
                        if v:
                            vec_dim = len(v)
                            break

                new_has_vec = np.zeros(lr, dtype=bool)
                old_has_vec = np.zeros(lc, dtype=bool)
                new_mat: np.ndarray | None = None
                old_mat_t: np.ndarray | None = None
                has_vec_pair = False

                if vec_dim is not None:
                    new_mat = np.zeros((lr, vec_dim), dtype=np.float32)
                    old_mat = np.zeros((lc, vec_dim), dtype=np.float32)
                    for ri, ni in enumerate(m_new):
                        v = inserted_vectors[ni]
                        if v is not None and len(v) == vec_dim:
                            arr = np.asarray(v, dtype=np.float32)
                            norm = float(np.linalg.norm(arr))
                            new_has_vec[ri] = True
                            if norm >= 1e-12:
                                new_mat[ri] = arr / norm
                    for ci, oi in enumerate(m_old):
                        v = expired_chunks[oi].embedding
                        if v is not None and len(v) == vec_dim:
                            arr = np.asarray(v, dtype=np.float32)
                            norm = float(np.linalg.norm(arr))
                            old_has_vec[ci] = True
                            if norm >= 1e-12:
                                old_mat[ci] = arr / norm
                    if bool(new_has_vec.any()) and bool(old_has_vec.any()):
                        has_vec_pair = True
                        old_mat_t = old_mat.T

                # Precompute CSR token intersections ONLY if any remaining text pairs lack embeddings
                fallback_cont: dict[tuple[int, int], float] = {}
                if modality == "text" and (not bool(new_has_vec.all()) or not bool(old_has_vec.all())):
                    sub_new_csr = x_new[m_new]
                    sub_old_csr_t = x_old[m_old].T.tocsc()
                    inter_sub = (sub_new_csr @ sub_old_csr_t).tocsr()
                    indptr = inter_sub.indptr
                    indices = inter_sub.indices
                    data = inter_sub.data
                    for ri in range(lr):
                        ln_new = new_lens[m_new[ri]]
                        if ln_new == 0:
                            continue
                        for pos in range(int(indptr[ri]), int(indptr[ri + 1])):
                            ci = int(indices[pos])
                            if new_has_vec[ri] and old_has_vec[ci]:
                                continue
                            ln_old = old_lens[m_old[ci]]
                            if ln_old == 0:
                                continue
                            fallback_cont[(ri, ci)] = int(data[pos]) / min(ln_new, ln_old)

                valid_edges: list[tuple[int, int, float]] = []
                dist_cache: dict[tuple[int, int], int | None] = {}

                if modality == "text":
                    new_secs = [inserted_units[ni].section_path for ni in m_new]
                    old_secs = [expired_chunks[oi].section_path for oi in m_old]
                    # Fast row-blocked BLAS cosine keeps peak memory O(row_block * lc) instead of O(lr * lc)
                    # Max possible section bonus for text is 0.18 -> need 0.82 * cos + 0.18 >= 0.72 => cos >= 0.6585
                    min_cos_with_sec = (HUNGARIAN_MATCH_THRESHOLD - 0.18) / 0.82 - 1e-6
                    old_missing_cis = np.flatnonzero(~old_has_vec).tolist() if not bool(old_has_vec.all()) else []
                    cos_row_block = 512
                    for r0 in range(0, lr, cos_row_block):
                        r1 = min(lr, r0 + cos_row_block)
                        cos_blk = (
                            new_mat[r0:r1] @ old_mat_t
                            if has_vec_pair and new_mat is not None and old_mat_t is not None
                            else None
                        )
                        for local_r in range(r1 - r0):
                            ri = r0 + local_r
                            n_sec = new_secs[ri]
                            if cos_blk is not None and new_has_vec[ri]:
                                row_cos = cos_blk[local_r]
                                cand_cis = np.flatnonzero(old_has_vec & (row_cos >= min_cos_with_sec))
                                for ci_np in cand_cis:
                                    ci = int(ci_np)
                                    sec_bonus = 0.18 if n_sec == old_secs[ci] else 0.0
                                    sc = 0.82 * float(row_cos[ci]) + sec_bonus
                                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                                        valid_edges.append((ri, ci, sc))
                                # Also check any old chunks without vectors
                                for ci_i in old_missing_cis:
                                    cont = fallback_cont.get((ri, ci_i), 0.0)
                                    sec_bonus = 0.18 if n_sec == old_secs[ci_i] else 0.0
                                    sc = 0.82 * cont + sec_bonus
                                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                                        valid_edges.append((ri, ci_i, sc))
                            else:
                                for ci in range(lc):
                                    cont = fallback_cont.get((ri, ci), 0.0)
                                    sec_bonus = 0.18 if n_sec == old_secs[ci] else 0.0
                                    sc = 0.82 * cont + sec_bonus
                                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                                        valid_edges.append((ri, ci, sc))
                else:
                    cos_mat = (
                        new_mat @ old_mat_t
                        if has_vec_pair and new_mat is not None and old_mat_t is not None
                        else None
                    )
                    for ri, ni in enumerate(m_new):
                        u = inserted_units[ni]
                        for ci, oi in enumerate(m_old):
                            old_ch = expired_chunks[oi]
                            if cos_mat is not None and new_has_vec[ri] and old_has_vec[ci]:
                                cos = float(cos_mat[ri, ci])
                            else:
                                cos = _asymmetric_containment(u.text_content, old_ch.text_content)
                            dist = phash_hamming_distance(u.perceptual_hash, old_ch.perceptual_hash)
                            dist_cache[(ni, oi)] = dist
                            phash_sim = (1.0 - dist / 64.0) if dist is not None else cos
                            sec_bonus = 0.08 if u.section_path == old_ch.section_path else 0.0
                            sc = 0.55 * cos + 0.37 * phash_sim + sec_bonus
                            if sc >= HUNGARIAN_MATCH_THRESHOLD:
                                valid_edges.append((ri, ci, sc))

                for ri, ci, sc in self._solve_bipartite_components(lr, lc, valid_edges):
                    ni = m_new[ri]
                    oi = m_old[ci]
                    matched_1to1[ni] = (expired_chunks[oi], round(sc, 4), dist_cache.get((ni, oi)))

        return matched_1to1, dag_triples

    @staticmethod
    def _validate_embedding_vector(vec: Any, expected_dim: int) -> list[float] | None:
        if not isinstance(vec, list) or len(vec) != expected_dim:
            return None
        arr = np.asarray(vec, dtype=np.float32)
        if not bool(np.all(np.isfinite(arr))):
            return None
        if float(np.linalg.norm(arr)) <= 1e-12:
            return None
        return [float(x) for x in arr.tolist()]

    async def process_pending_embedding_jobs(
        self,
        *,
        chunk_ids: list[str] | None = None,
        batch_size: int = 32,
        max_batches: int = 8,
        cross_tenant: bool = False,
    ) -> int:
        """Claim and execute persistent async embedding & TOC backfill jobs with retry/backoff."""
        model_fp = self._model_fingerprint()
        processed = 0
        revisions: set[tuple[str, str, int]] = set()

        for _ in range(max_batches):
            with (
                system_rls_bypass("Claim due embedding jobs across workspaces")
                if cross_tenant else nullcontext()
            ):
                jobs = await self.storage.claim_due_embedding_jobs(
                    model_fp, job_kind="chunk", dimensions=self.embedder.dimensions,
                    limit=batch_size, lease_seconds=60.0, chunk_ids=chunk_ids,
                )
            if not jobs:
                break
            by_tenant: dict[str, list[dict[str, Any]]] = {}
            for job in jobs:
                tenant_id = job["usage_tenant_id"] or "default"
                by_tenant.setdefault(tenant_id, []).append(job)
                revisions.add((tenant_id, job["lineage_id"], job["version"]))
            for tenant_id, batch in by_tenant.items():
                with tenant_scope(tenant_id):
                    processed += await self._process_embedding_batch(batch, model_fp)
            if chunk_ids is not None:
                break

        async with self._toc_lock:
            processed += await self._process_toc_backfill_jobs(model_fp, cross_tenant=cross_tenant)

        for tenant_id, lineage_id, version in revisions:
            with tenant_scope(tenant_id):
                await self.storage.mark_ingest_jobs_vector_ready(lineage_id, version)
        return processed

    async def _process_embedding_batch(self, jobs: list[dict[str, Any]], model_fp: str) -> int:
        dim = self.embedder.dimensions
        cache_keys = [j["cache_key"] for j in jobs if j["cache_key"]]
        cached_vecs = await self.storage.get_cached_embeddings(cache_keys) if cache_keys else {}

        miss_jobs: list[dict[str, Any]] = []
        miss_inputs: list[ModalInput] = []
        ready_pairs: list[tuple[dict[str, Any], list[float]]] = []

        for job in jobs:
            ck = job["cache_key"]
            hit = cached_vecs.get(ck) if ck else None
            valid_hit = self._validate_embedding_vector(hit, dim) if hit is not None else None
            if valid_hit is not None:
                ready_pairs.append((job, valid_hit))
            else:
                img_bytes = (
                    self.cas.read_bytes(job["blob_uri"])
                    if job["modality"] == "visual_region" and job.get("blob_uri")
                    else None
                )
                miss_jobs.append(job)
                miss_inputs.append(
                    ModalInput(text=job.get("text_content", ""), image_bytes=img_bytes)
                )

        new_cache_entries: list[tuple[str, str, int, list[float]]] = []
        if miss_jobs:
            try:
                vectors = await self._embed_pending_jobs(miss_jobs, miss_inputs)
                if len(vectors) != len(miss_jobs):
                    raise RuntimeError(
                        f"Embedder returned {len(vectors)} vectors for {len(miss_jobs)} items."
                    )
                for job, raw_vec in zip(miss_jobs, vectors, strict=True):
                    valid_vec = self._validate_embedding_vector(raw_vec, dim)
                    if valid_vec is None:
                        delay = min(60.0, 0.25 * (2 ** job["attempts"])) + random.uniform(0.0, 0.08)
                        await self.storage.fail_embedding_job(
                            job["job_id"],
                            job["lease_token"],
                            error=f"Invalid embedding vector returned (expected dim={dim}).",
                            next_retry_at=datetime.now(UTC) + timedelta(seconds=delay),
                        )
                        continue
                    ready_pairs.append((job, valid_vec))
                    if job["cache_key"]:
                        new_cache_entries.append((job["cache_key"], model_fp, dim, valid_vec))
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                for job in miss_jobs:
                    delay = min(60.0, 0.25 * (2 ** job["attempts"])) + random.uniform(0.0, 0.08)
                    await self.storage.fail_embedding_job(
                        job["job_id"],
                        job["lease_token"],
                        error=err_msg,
                        next_retry_at=datetime.now(UTC) + timedelta(seconds=delay),
                    )

        if new_cache_entries:
            await self.storage.put_cached_embeddings(new_cache_entries)

        embedded_job_ids = {job["job_id"] for job in miss_jobs}
        for job, vec in ready_pairs:
            await self.storage.cas_write_embedding(
                chunk_id=job["chunk_id"],
                generation=job["generation"],
                exact_hash=job["exact_hash"],
                embedding=vec,
                is_staged=job["is_staged"],
                anchor_id=job["anchor_id"] or None,
            )
            await self.storage.complete_embedding_job(
                job["job_id"], job["lease_token"],
                embedded_items=int(job["job_id"] in embedded_job_ids),
            )

        return len(ready_pairs)

    async def _embed_pending_jobs(
        self, jobs: list[dict[str, Any]], inputs: list[ModalInput]
    ) -> list[list[float]]:
        by_actor: dict[tuple[str, str, str], list[int]] = {}
        for index, job in enumerate(jobs):
            scope = (
                job["usage_tenant_id"] or "default", job["usage_collection"] or "",
                job["usage_user_id"],
            )
            by_actor.setdefault(scope, []).append(index)
        vectors: list[list[float]] = [[] for _ in jobs]
        for (tenant_id, collection, user_id), indices in by_actor.items():
            batch = [inputs[index] for index in indices]
            with model_usage_scope(UsageRecorder(self.storage), tenant_id, collection, user_id=user_id):
                returned = await measure_model_call(
                    self.embedder.embed_items(batch), self.embedder, "ingest.embed", batch
                )
            for index, vector in zip(indices, returned, strict=True):
                vectors[index] = vector
        return vectors

    async def _process_toc_backfill_jobs(self, model_fp: str, *, cross_tenant: bool) -> int:
        processed = 0
        # Process due TOC backfill jobs whose chunk dependencies have all landed
        with (
            system_rls_bypass("Claim due TOC jobs across workspaces")
            if cross_tenant else nullcontext()
        ):
            toc_jobs = await self.storage.claim_due_embedding_jobs(
                model_fp,
                job_kind="toc",
                dimensions=self.embedder.dimensions,
                limit=8,
                lease_seconds=60.0,
            )
        for tjob in toc_jobs:
            with tenant_scope(tjob["usage_tenant_id"] or "default"):
                try:
                    doc_ver = await self.storage.get_version(tjob["lineage_id"], tjob["version"])
                    if not doc_ver or not doc_ver.toc_tree:
                        await self.storage.complete_embedding_job(tjob["job_id"], tjob["lease_token"])
                        continue
                    enriched = await self.storage.get_version_chunks_with_embeddings(
                        tjob["lineage_id"], tjob["version"]
                    )
                    item_counts: list[int] = []
                    with model_usage_scope(
                        UsageRecorder(self.storage), tjob["usage_tenant_id"] or "default",
                        tjob["usage_collection"] or "", user_id=tjob["usage_user_id"],
                    ):
                        toc_vecs = await build_toc_node_vectors(
                            collection_id=tjob["collection_id"],
                            lineage_id=tjob["lineage_id"],
                            version=tjob["version"],
                            doc_title=tjob.get("text_content", ""),
                            toc_tree=doc_ver.toc_tree,
                            chunks_with_vecs=enriched,
                            embedder=self.embedder,
                            storage=self.storage,
                            model_fingerprint=model_fp,
                            reuse_leaf_vectors=self.reuse_leaf_vectors,
                            count_embedded_items=item_counts.append,
                        )
                    if toc_vecs:
                        await self.storage.upsert_toc_vectors_for_version(
                            collection_id=tjob["collection_id"],
                            lineage_id=tjob["lineage_id"],
                            version=tjob["version"],
                            toc_vectors=toc_vecs,
                        )
                    await self.storage.complete_embedding_job(
                        tjob["job_id"], tjob["lease_token"], embedded_items=sum(item_counts),
                    )
                    processed += 1
                except Exception as exc:
                    delay = min(60.0, 0.25 * (2 ** tjob["attempts"])) + random.uniform(0.0, 0.08)
                    await self.storage.fail_embedding_job(
                        tjob["job_id"],
                        tjob["lease_token"],
                        error=f"{type(exc).__name__}: {exc}",
                        next_retry_at=datetime.now(UTC) + timedelta(seconds=delay),
                    )

        for job in toc_jobs:
            with tenant_scope(job["usage_tenant_id"] or "default"):
                await self.storage.mark_ingest_jobs_vector_ready(job["lineage_id"], job["version"])
        return processed

    async def recover_pending_embeddings(self, *, cross_tenant: bool = False, max_batches: int = 16) -> int:
        """Seed legacy PENDING chunks into embedding_jobs and process due backfill batches."""
        with system_rls_bypass("Recover legacy pending embedding jobs") if cross_tenant else nullcontext():
            await self.storage.seed_legacy_pending_embedding_jobs(
                self._model_fingerprint(), provider=self.embedder.provider_name,
                model=self.embedder.model_name, dimensions=self.embedder.dimensions,
            )
        return await self.process_pending_embedding_jobs(
            batch_size=32, max_batches=max_batches, cross_tenant=cross_tenant
        )

    def _parse_file(
        self, path: Path, title: str, fingerprints: dict[str, str] | None,
        previous: list[ChunkRecord],
    ) -> tuple[ParseResult, str | None]:
        if path.suffix.lower() in {".md", ".markdown", ".txt"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            return self.parser.parse_text(text, title=title, source_format=path.suffix[1:].lower()), text
        from deltarag.parsers.page_cost import cost_policy

        token = cost_policy.set(self.page_costs if self.lab.cost_aware_ingest else None)
        try:
            return self.parser.parse_file(
                path,
                title=title,
                prev_page_fingerprints=fingerprints,
                prev_active_chunks=previous,
            ), None
        finally:
            cost_policy.reset(token)

    async def _parse_queued_file(
        self, commit: IngestCommit, path: Path, title: str,
        fingerprints: dict[str, str] | None, previous: list[ChunkRecord],
    ) -> tuple[ParseResult, str | None]:
        commit.parse_started_at = datetime.now(UTC)
        if not await self.storage.update_ingest_job(
            commit.lease, parse_started_at=commit.parse_started_at,
        ):
            raise RuntimeError("Ingest lease lost before parsing the document.")
        start = time.perf_counter()
        try:
            parsed, text = await asyncio.to_thread(self._parse_file, path, title, fingerprints, previous)
            commit.reparsed_pages = parsed.pages_total - parsed.pages_skipped
            commit.skipped_pages = parsed.pages_skipped
            return parsed, text
        finally:
            commit.parse_finished_at = datetime.now(UTC)
            commit.parse_ms = (time.perf_counter() - start) * 1000
            await self.storage.update_ingest_job(
                commit.lease, parse_started_at=commit.parse_started_at,
                parse_finished_at=commit.parse_finished_at, parse_ms=commit.parse_ms,
                reparsed_pages=commit.reparsed_pages, skipped_pages=commit.skipped_pages,
            )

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
        publication_status: PublicationStatus | None = None,
        source_filename: str | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
        ingest_lease: IngestLease | None = None,
        metadata: dict[str, str] | KeepMetadata = KEEP_METADATA,
        source_digest: str = "",
    ) -> DiffReceipt:
        check_publication(
            collection, publication_status, valid_from, title, source_filename or "",
            file_path.name if file_path else "",
        )
        if collection.embedding_dim != self.embedder.dimensions:
            raise ValueError(
                f"Embedding dimension mismatch: collection '{collection.name}' requires "
                f"{collection.embedding_dim}d, but active embedder outputs {self.embedder.dimensions}d."
            )

        key = (id(self.storage), collection.collection_id, external_id)
        lock = _document_writes.setdefault(key, asyncio.Lock())
        attempt = 0
        async with lock:
            while attempt < MAX_CONCURRENCY_RETRIES:
                async with self._hold_document_write(collection.collection_id, external_id) as lost:
                    while not lost.is_set():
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
                                ingest_commit=IngestCommit(ingest_lease) if ingest_lease else None,
                                document_lease_lost=lost,
                                metadata=metadata,
                                source_digest=source_digest,
                            )
                        except ConcurrencyConflictError:
                            if lost.is_set():
                                break
                            attempt += 1
                            if attempt >= MAX_CONCURRENCY_RETRIES:
                                raise
                            await asyncio.sleep(0.015 * attempt)
                attempt += 1
                if attempt >= MAX_CONCURRENCY_RETRIES:
                    raise ConcurrencyConflictError(f"Document write lease lost on '{external_id}'.")
        raise AssertionError("Ingest retry count must be positive.")

    @asynccontextmanager
    async def _hold_document_write(self, collection_id: str, external_id: str):
        """Wait for the shared document lease, then keep it until this write finishes."""
        token = None
        delay = _LEASE_WAIT_MIN_SECONDS
        while token is None:
            token = await self.storage.claim_document_write(
                collection_id, external_id, DOCUMENT_LEASE_SECONDS,
            )
            if token is None:
                await asyncio.sleep(delay)
                delay = min(delay * 2, _LEASE_WAIT_MAX_SECONDS)
        lost = asyncio.Event()

        async def renew() -> None:
            try:
                while True:
                    await asyncio.sleep(DOCUMENT_LEASE_SECONDS / 3)
                    held = await self.storage.renew_document_write(
                        collection_id, external_id, token, DOCUMENT_LEASE_SECONDS,
                    )
                    if not held:
                        lost.set()
                        return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Document write lease renewal failed for %s", external_id)
                lost.set()

        beater = asyncio.create_task(renew())
        try:
            yield lost
        finally:
            beater.cancel()
            with suppress(asyncio.CancelledError):
                await beater
            await self.storage.release_document_write(collection_id, external_id, token)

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
        ingest_commit: IngestCommit | None,
        document_lease_lost: asyncio.Event | None = None,
        metadata: dict[str, str] | KeepMetadata = KEEP_METADATA,
        source_digest: str = "",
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
        previous_attributes = (
            await self.storage.version_attributes(prev_lineage.lineage_id, prev_lineage.current_version)
            if prev_lineage is not None else []
        )
        if metadata is KEEP_METADATA:
            attributes = previous_attributes
        elif isinstance(metadata, dict):
            attributes = normalize_attributes(metadata)
        else:
            raise ValueError("metadata must be an object or omitted.")
        attributes_changed = sorted(attributes) != sorted(previous_attributes)
        same_text = False
        text_format = (source_format or "").lower().lstrip(".") in {"md", "markdown", "txt"}
        if (
            prev_lineage is not None
            and not prev_lineage.is_deleted
            and text_content is not None
            and text_format
            and valid_from is None
            and valid_to is None
            and title == prev_lineage.title
            and source_format == prev_lineage.source_format
            and not attributes_changed
            and not model_changed
        ):
            previous = await self.storage.get_version_markdown(
                prev_lineage.lineage_id, prev_lineage.current_version,
            )
            same_text = (
                previous is not None
                and compute_text_exact_hash(previous) == compute_text_exact_hash(text_content)
            )
        if (
            prev_lineage is not None
            and not prev_lineage.is_deleted
            and (same_text or (source_digest and prev_lineage.source_digest == source_digest))
            and valid_from is None
            and valid_to is None
            and title == prev_lineage.title
            and source_format == prev_lineage.source_format
            and not attributes_changed
            and not model_changed
        ):
            return DiffReceipt(
                collection=collection.name,
                lineage_id=prev_lineage.lineage_id,
                external_id=external_id,
                title=prev_lineage.title,
                version=prev_lineage.current_version,
                committed_at=prev_lineage.updated_at,
                valid_from=prev_lineage.updated_at,
                summary=DiffSummary(),
            )

        # Load ALL current-truth (`tx_to = INF`) facts across active/staged/history for exact overlap
        all_live_facts: list[ChunkRecord] = []
        if prev_lineage:
            all_live_facts = await self.storage.get_live_facts_for_lineage(prev_lineage.lineage_id)

        overlapping_facts = [
            ch
            for ch in all_live_facts
            if intersect_valid(ch.valid_from, ch.valid_to, eff_valid_from, eff_valid_to) is not None
        ]
        # Parsing may reuse unchanged pages from the active document even when
        # the new revision is staged. The interval diff still decides what to write.
        can_skip_pages = (
            prev_lineage is not None
            and not prev_lineage.is_deleted
            and not model_changed
            and target_partition in {"chunks_active", "chunks_staged"}
        )
        prev_active_for_skip = (
            [chunk for chunk in all_live_facts if chunk.status == "CURRENT"]
            if can_skip_pages else []
        )

        # Stage 0 & 1: Layout-Aware Parse (Tall-Box XY-Cut + Sound Page Skip)
        t_parse = time.perf_counter()
        if ingest_commit is not None and file_path is not None:
            parsed, text_content = await self._parse_queued_file(
                ingest_commit, file_path, title,
                prev_lineage.page_fingerprints if can_skip_pages and prev_lineage else None,
                prev_active_for_skip,
            )
        elif parsed_override is not None:
            parsed = parsed_override
        elif file_path is not None:
            parsed, text_content = await asyncio.to_thread(
                self._parse_file,
                file_path, title,
                prev_lineage.page_fingerprints if can_skip_pages and prev_lineage else None,
                prev_active_for_skip,
            )
        elif text_content is not None:
            parsed = await asyncio.to_thread(
                self.parser.parse_text, text_content, title=title, source_format=source_format,
            )
        else:
            raise ValueError("Either file_path, text_content, or parsed_override must be provided.")
        _require_document_lease(document_lease_lost, external_id)

        if collection.formal_only:
            check_cover(parsed, text_content)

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
        # A visible chunk joins attributes through its own version. An attribute
        # change therefore closes the reused row and writes a new version that
        # copies the existing embedding instead of calling the model again.
        if attributes_changed and reused_pairs:
            interval_reuse_pairs.extend(reused_pairs)
            reused_pairs = []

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
        embeddable = [self.embedder.supports_input(item) for item in modal_inputs]
        miss_indices = [
            i for i, vec in enumerate(inserted_vectors) if vec is None and embeddable[i]
        ]

        item_counts: list[int] = []
        _require_document_lease(document_lease_lost, external_id)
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

            fresh_vecs = list(await measure_model_call(
                self.embedder.embed_items(unique_miss_inputs), self.embedder,
                "ingest.embed", unique_miss_inputs,
            ))
            item_counts.append(len(unique_miss_inputs))
            fresh_map = dict(zip(unique_miss_keys, fresh_vecs, strict=False))
            await self.storage.put_cached_embeddings(
                [(ck, model_fp, dim, vec) for ck, vec in fresh_map.items()]
            )
            for idx in miss_indices:
                inserted_vectors[idx] = fresh_map.get(unit_cache_keys[idx])

        timings.embed_ms = round((time.perf_counter() - t_embed) * 1000.0, 2)

        # Stage 4: Sound Two-Stage Evolution DAG Alignment
        t_align = time.perf_counter()
        if ingest_commit is not None:
            matched_1to1, dag_triples = await asyncio.to_thread(
                self._two_stage_evolution_align, inserted_units, inserted_vectors, expired_chunks,
            )
        else:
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
        snapshot_by_unit: dict[int, ChunkRecord] = {}
        for old_ch, unit in reused_pairs:
            snapshot_by_unit[id(unit)] = old_ch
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
            needs_embedding = reused_vec is None and self.embedder.supports_input(
                ModalInput(text=old_ch.text_content)
            )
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
                bbox=u.bbox,
                valid_from=eff_valid_from,
                valid_to=eff_valid_to,
                tx_from=now,
                status=status_for_new,  # type: ignore[arg-type]
                embed_status="PENDING" if needs_embedding else ("READY" if reused_vec is not None else "FAILED"),
                doc_title=title,
                external_id=external_id,
                embedding=reused_vec,
            )
            inserted_records.append(rec)
            snapshot_by_unit[id(u)] = rec
            if needs_embedding:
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
                    bbox=u.bbox,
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
            needs_embedding = reused_vec is None and self.embedder.supports_input(
                ModalInput(text=old_ch.text_content)
            )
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
                bbox=u.bbox,
                valid_from=eff_valid_from,
                valid_to=eff_valid_to,
                tx_from=now,
                status=status_for_new,  # type: ignore[arg-type]
                embed_status="PENDING" if needs_embedding else ("READY" if reused_vec is not None else "FAILED"),
                doc_title=title,
                external_id=external_id,
                embedding=reused_vec,
            )
            inserted_records.append(rec)
            snapshot_by_unit[id(u)] = rec
            if needs_embedding:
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
                embed_status="READY" if vec is not None else ("PENDING" if embeddable[ni] else "FAILED"),
                doc_title=title,
                external_id=external_id,
                embedding=vec,
                ocr_model=u.ocr_model,
                ocr_confidence=u.ocr_confidence,
                needs_visual_verification=u.needs_visual_verification,
            )
            inserted_records.append(rec)
            snapshot_by_unit[id(u)] = rec
            if vec is None and embeddable[ni]:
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

        version_snapshot_chunks = [snapshot_by_unit[id(unit)] for unit in parsed.units]
        # Build Anti-Black-Hole Multi-Prototype TOC Node Vectors (cached by anchor hash -> 0 embeds on unchanged!)
        has_any_pending = bool(pending_records) or any(
            ch.embed_status == "PENDING" for ch in version_snapshot_chunks
        )
        toc_vectors: list[TocNodeVector] = []
        if not has_any_pending:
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
                reuse_leaf_vectors=self.reuse_leaf_vectors,
                count_embedded_items=item_counts.append,
            )

        reused_total = len(reused_pairs) + len(interval_reuse_pairs)
        total_new = reused_total + len(shifted_pairs) + len(inserted_units)
        skipped_embed = reused_total + len(shifted_pairs) + (len(inserted_units) - len(miss_indices))
        reuse_ratio = round(skipped_embed / total_new, 4) if total_new > 0 else 0.0

        # Prepare transactional persistent embedding_jobs + TOC backfill marker
        metering = current_model_usage()
        usage_user_id = metering.user_id if metering else ""
        pending_job_specs: list[dict[str, Any]] = [
            {
                "chunk_id": rec.chunk_id,
                "anchor_id": rec.anchor_id,
                "generation": rec.generation,
                "exact_hash": rec.exact_hash,
                "embedding_spec": model_fp,
                "modality": rec.modality,
                "text_content": rec.text_content,
                "blob_uri": rec.blob_uri,
                "cache_key": ck,
                "is_staged": is_staged,
                "usage_user_id": usage_user_id,
            }
            for rec, ck in zip(pending_records, pending_keys, strict=True)
        ]
        toc_backfill_spec: dict[str, Any] | None = (
            {
                "embedding_spec": model_fp, "doc_title": title,
                "usage_user_id": usage_user_id,
            }
            if has_any_pending and parsed.toc_tree
            else None
        )

        # Stage 5: Atomic Three-Partition Bi-Temporal Commit with Optimistic Concurrency Guard
        t_commit = time.perf_counter()
        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        from deltarag.engine.term_dependencies import refresh

        summary = DiffSummary(
            page_plan=parsed.page_plan,
            term_refresh=refresh(overlapping_facts, version_snapshot_chunks)
            if self.lab.term_dependencies
            else {},
            publication_status="published" if collection.formal_only else None,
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
            embed_status="PENDING" if has_any_pending else "READY",
            timings=timings,
        )

        if ingest_commit is not None:
            ingest_commit.embedded_items = sum(item_counts)
            ingest_commit.reused_chunks = reused_total + len(shifted_pairs)
            ingest_commit.pending_embed_chunks = sum(
                chunk.embed_status == "PENDING" for chunk in version_snapshot_chunks
            )
            ingest_commit.failed_chunks = sum(
                chunk.embed_status == "FAILED" for chunk in version_snapshot_chunks
            )
        _require_document_lease(document_lease_lost, external_id)
        lineage, committed_ver = await self.storage.commit_delta(
            collection_id=collection.collection_id,
            external_id=external_id,
            title=title,
            source_format=parsed.source_format,
            page_fingerprints=(
                record_pdf_chunk_order(parsed.page_fingerprints, version_snapshot_chunks)
                if parsed.source_format == "pdf"
                else parsed.page_fingerprints
            ),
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
            expected_embedding=(collection.embed_provider, collection.embed_model, collection.embedding_dim),
            version_snapshot_chunks=version_snapshot_chunks,
            use_commit_time_as_valid_from=(valid_from is None),
            embedding_jobs=pending_job_specs or None,
            toc_backfill_spec=toc_backfill_spec,
            source_markdown=text_content,
            ingest_commit=ingest_commit,
            attributes=attributes,
            source_digest=source_digest,
        )
        timings.commit_ms = round((time.perf_counter() - t_commit) * 1000.0, 2)
        timings.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        summary.timings = timings

        # Dispatch immediate single-attempt LSM micro-batch worker (persistent queue handles retries/restart!)
        if pending_records:
            target_cids = [rec.chunk_id for rec in pending_records]
            task = asyncio.create_task(
                self.process_pending_embedding_jobs(
                    chunk_ids=target_cids,
                    batch_size=max(32, len(target_cids)),
                    max_batches=1,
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
                if await purge_unreferenced_blob(self.storage, self.cas, uri):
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
