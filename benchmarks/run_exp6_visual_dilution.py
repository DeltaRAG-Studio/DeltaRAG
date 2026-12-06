"""Exp 6 Sub-Experiment B: Visual Candidate Reservation under High Text Dilution.

Directly tests the open hypothesis from Exp 3 (`formal-docling`, ~1,209 units, reserve gain 0.00pp):
When large volumes of pure-text background chunks (0 / 2,000 / 10,000 / 25,000 from public BEIR
SciFact + NFCorpus + FiQA, all embedded with real `dashscope/qwen3-vl-embedding` 1024d) dilute
the 9 frozen Exp 3 PDFs (1,037 text + 172 visual_region), does modality-stratified visual
reservation (`reserve=1` vs `reserve=0`) rescue visual recall under:
  1. PoTAS upper-tail calibration (`fusion_mode="potas"`), and
  2. Naive RRF (`fusion_mode="rrf"`),
both without rerank (`rerank=0`) and with real `dashscope/qwen3-vl-rerank` (`rerank=1`)?
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import math
import platform
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "benchmarks") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks"))

from multimodal_e2e_corpus import image_input, load_manifest
from multimodal_e2e_meter import BudgetMeter, benchmark_config, meter_scope
from multimodal_e2e_prepare import load_views
from multimodal_e2e_run import MODES, TOP_K, citation
from summarize_full_retrieval import bootstrap_differences
from summarize_multimodal_e2e import DRAWS, SEED, overlap, query_scores

from deltarag.engine.hasher import (
    compute_text_exact_hash,
    compute_visual_exact_hash,
    normalize_text,
)
from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.models import ChunkRecord, CollectionInfo
from deltarag.providers.base import ModalInput
from deltarag.providers.dashscope import (
    DashScopeMultimodalEmbedder,
    DashScopeMultimodalReranker,
)
from deltarag.storage.cas import LocalCAS

_BM25_TOK_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")
DILUTION_LEVELS = (0, 2000, 10000, 25000)
BUDGET = 8
RECALL_TOP_K = 20  # matches multimodal_e2e_run.py (recall_k = max(20*3, 12, 20) = 60)


# ---------------------------------------------------------------------------
# Resumable SQLite vector & rerank cache (isolated from ./data/deltarag.db)
# ---------------------------------------------------------------------------


class EvalCache:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS embed_cache (
                cache_key TEXT PRIMARY KEY,
                vec BLOB NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rerank_cache (
                cache_key TEXT PRIMARY KEY,
                scores_json TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def get_embeddings(self, keys: list[str]) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        chunk_sz = 900
        for i in range(0, len(keys), chunk_sz):
            batch = keys[i : i + chunk_sz]
            placeholders = ",".join("?" * len(batch))
            cur = self.conn.execute(
                f"SELECT cache_key, vec FROM embed_cache WHERE cache_key IN ({placeholders})",
                batch,
            )
            for k, blob in cur.fetchall():
                out[k] = np.frombuffer(blob, dtype=np.float32).copy()
        return out

    def put_embeddings(self, pairs: list[tuple[str, np.ndarray]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO embed_cache (cache_key, vec) VALUES (?, ?)",
            [(k, np.asarray(v, dtype=np.float32).tobytes()) for k, v in pairs],
        )
        self.conn.commit()

    def get_rerank(self, key: str) -> list[float] | None:
        row = self.conn.execute(
            "SELECT scores_json FROM rerank_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put_rerank(self, key: str, scores: list[float]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO rerank_cache (cache_key, scores_json) VALUES (?, ?)",
            (key, json.dumps(scores)),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


# ---------------------------------------------------------------------------
# Exact in-memory StorageBackend adapter for TemporalRetrievalEngine
# (mathematically identical to SQLiteStorage._cosine_search_rows & _bm25_score_rows)
# ---------------------------------------------------------------------------


class ExactMemStorage:
    """Implements the exact recall contract used by TemporalRetrievalEngine._recall_and_fuse_collection."""

    def __init__(self, chunks: list[ChunkRecord], vectors: np.ndarray) -> None:
        self.chunks = chunks
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        safe_norms = np.where(norms > 1e-12, norms, 1.0)
        normed = (vectors / safe_norms).astype(np.float32)

        self.text_idx = np.array(
            [i for i, c in enumerate(chunks) if c.modality == "text"], dtype=np.int32
        )
        self.vis_idx = np.array(
            [i for i, c in enumerate(chunks) if c.modality == "visual_region"], dtype=np.int32
        )
        self.text_mat = normed[self.text_idx] if len(self.text_idx) else np.zeros((0, 1024), np.float32)
        self.vis_mat = normed[self.vis_idx] if len(self.vis_idx) else np.zeros((0, 1024), np.float32)

        # Build exact inverted index matching deltarag.storage.sqlite._bm25_score_rows
        self.n_docs = len(chunks)
        self.doc_lens = np.zeros(self.n_docs, dtype=np.float32)
        self.inv: dict[str, list[tuple[int, int]]] = defaultdict(list)
        total_len = 0
        for idx, ch in enumerate(chunks):
            txt = f"{ch.section_path or ''} {ch.text_content or ''}"
            toks = _BM25_TOK_RE.findall(txt.lower())
            self.doc_lens[idx] = len(toks)
            total_len += len(toks)
            tf = Counter(toks)
            for t, cnt in tf.items():
                self.inv[t].append((idx, cnt))
        self.avgdl = total_len / max(1, self.n_docs)

    async def activate_due_staged(self, now: datetime) -> int:
        return 0

    async def vector_search_active(
        self,
        collection_id: str,
        query_vec: list[float],
        top_k: int = 20,
        *,
        modality: str | None = None,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        q = np.asarray(query_vec, dtype=np.float32)
        qn = float(np.linalg.norm(q))
        if qn < 1e-12:
            return []
        q = q / qn
        if modality == "text":
            mat, idx_map = self.text_mat, self.text_idx
        elif modality == "visual_region":
            mat, idx_map = self.vis_mat, self.vis_idx
        else:
            raise ValueError(f"Unsupported modality={modality}")
        if mat.shape[0] == 0:
            return []
        sims = mat @ q
        k = min(top_k, sims.shape[0])
        if k < sims.shape[0]:
            part = np.argpartition(-sims, k - 1)[:k]
            order = part[np.argsort(-sims[part], kind="stable")]
        else:
            order = np.argsort(-sims, kind="stable")
        return [(self.chunks[int(idx_map[i])], round(float(sims[i]), 6)) for i in order]

    async def bm25_search_active(
        self,
        collection_id: str,
        query_text: str,
        top_k: int = 20,
        *,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        q_toks = _BM25_TOK_RE.findall(query_text.lower())
        if not q_toks:
            return []
        k1 = 1.5
        b = 0.75
        scores: dict[int, float] = defaultdict(float)
        # Note: _bm25_score_rows iterates over q_toks (with duplicates if any), matching sqlite.py
        for qt in q_toks:
            postings = self.inv.get(qt)
            if not postings:
                continue
            df = len(postings)
            idf = math.log((self.n_docs - df + 0.5) / (df + 0.5) + 1.0)
            for idx, tf in postings:
                dl = float(self.doc_lens[idx])
                denom = tf + k1 * (1.0 - b + b * dl / self.avgdl)
                scores[idx] += idf * (tf * (k1 + 1.0)) / denom
        ranked = sorted(
            ((idx, sc) for idx, sc in scores.items() if sc > 0.0),
            key=lambda x: x[1],
            reverse=True,
        )[:top_k]
        return [(self.chunks[idx], round(float(sc), 6)) for idx, sc in ranked]


# ---------------------------------------------------------------------------
# Data loaders: Exp 3 frozen Docling region views + BEIR background pool
# ---------------------------------------------------------------------------


def load_exp3_docling_region_chunks(
    manifest: dict[str, Any], native_cache: Path, cas: LocalCAS
) -> tuple[list[ChunkRecord], list[ModalInput], list[str]]:
    by_sha: dict[str, Path] = {}
    for p in sorted(native_cache.glob("*.json.gz")):
        raw = json.loads(gzip.decompress(p.read_bytes()))
        if raw.get("backend") == "docling":
            by_sha[raw["source_sha256"]] = p

    now = datetime(2026, 12, 6, tzinfo=UTC)
    chunks: list[ChunkRecord] = []
    inputs: list[ModalInput] = []
    cache_keys: list[str] = []

    for doc in manifest["documents"]:
        doc_id = doc["id"]
        first, last = doc["first"], doc["last"]
        cache_path = by_sha.get(doc["sha256"])
        if cache_path is None:
            raise FileNotFoundError(f"Missing Docling native-cache for {doc_id}")
        views = load_views(cache_path)
        region_view = views["region"]
        units = [u for u in region_view.units if first <= (u.page_num or 0) <= last]
        for idx, u in enumerate(units):
            blob_uri = None
            if u.modality == "visual_region" and u.image_bytes:
                blob_uri, _, _ = cas.put_bytes(u.image_bytes, ext=".png")
            if u.modality == "visual_region" and u.image_bytes:
                eh = compute_visual_exact_hash(u.image_bytes, u.text_content)
            else:
                eh = u.exact_hash or compute_text_exact_hash(u.text_content)
            cid = f"exp3:{doc_id}:{idx:04d}"
            ch = ChunkRecord(
                chunk_id=cid,
                collection_id="exp6-subb",
                lineage_id=f"lin:{doc_id}",
                anchor_id=f"anc:{cid}",
                version=1,
                modality=u.modality,
                exact_hash=eh,
                section_path=u.section_path,
                text_content=u.text_content,
                blob_uri=blob_uri,
                page_num=u.page_num,
                bbox=u.bbox,
                valid_from=now,
                embed_status="READY",
                doc_title=doc_id,
                external_id=doc_id,
            )
            chunks.append(ch)
            inputs.append(
                ModalInput(
                    text=u.text_content,
                    image_bytes=u.image_bytes if u.modality == "visual_region" else None,
                )
            )
            cache_keys.append(f"unit:qwen3-vl-embedding:1024:{u.modality}:{eh}")

    n_text = sum(c.modality == "text" for c in chunks)
    n_vis = sum(c.modality == "visual_region" for c in chunks)
    if (n_text, n_vis) != (1037, 172):
        raise RuntimeError(f"Expected (1037, 172) Exp 3 Docling units, got ({n_text}, {n_vis})")
    return chunks, inputs, cache_keys


def load_cached_beir_db(db_path: Path, source_tag: str) -> tuple[list[ChunkRecord], np.ndarray]:
    now = datetime(2026, 12, 6, tzinfo=UTC)
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    rows = conn.execute(
        """
        SELECT c.chunk_id, c.exact_hash, c.section_path, c.text_content, c.embedding,
               l.external_id, l.title
        FROM chunks_active c
        JOIN doc_lineages l ON c.lineage_id = l.lineage_id
        WHERE c.modality = 'text' AND c.embed_status = 'READY' AND c.embedding IS NOT NULL
        ORDER BY c.id
        """
    ).fetchall()
    conn.close()
    chunks: list[ChunkRecord] = []
    vecs: list[np.ndarray] = []
    for idx, (cid, eh, sp, txt, blob, ext_id, title) in enumerate(rows):
        arr = np.frombuffer(blob, dtype=np.float32).copy()
        if arr.shape != (1024,) or not np.all(np.isfinite(arr)):
            continue
        chunks.append(
            ChunkRecord(
                chunk_id=f"bg:{source_tag}:{idx:05d}:{cid[:8]}",
                collection_id="exp6-subb",
                lineage_id=f"bg-lin:{source_tag}:{ext_id}",
                anchor_id=f"bg-anc:{source_tag}:{idx:05d}",
                version=1,
                modality="text",
                exact_hash=eh,
                section_path=sp or "",
                text_content=txt or "",
                page_num=1,
                valid_from=now,
                embed_status="READY",
                doc_title=title or ext_id,
                external_id=f"bg/{source_tag}/{ext_id}",
            )
        )
        vecs.append(arr)
    return chunks, np.vstack(vecs)


def load_fiqa_passages(needed: int) -> tuple[list[ChunkRecord], list[ModalInput], list[str]]:
    now = datetime(2026, 12, 6, tzinfo=UTC)
    fiqa_path = ROOT / "benchmarks/datasets/fiqa/corpus.jsonl"
    chunks: list[ChunkRecord] = []
    inputs: list[ModalInput] = []
    keys: list[str] = []
    with fiqa_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if len(chunks) >= needed:
                break
            row = json.loads(line)
            doc_id = str(row["_id"])
            title = (row.get("title") or "").strip()
            body = (row.get("text") or "").strip()
            txt = normalize_text(f"{title}\n{body}" if title else body)[:1600]
            if len(txt) < 30:
                continue
            eh = compute_text_exact_hash(txt)
            idx = len(chunks)
            chunks.append(
                ChunkRecord(
                    chunk_id=f"bg:fiqa:{idx:05d}",
                    collection_id="exp6-subb",
                    lineage_id=f"bg-lin:fiqa:{doc_id}",
                    anchor_id=f"bg-anc:fiqa:{idx:05d}",
                    version=1,
                    modality="text",
                    exact_hash=eh,
                    section_path=f"FiQA / {doc_id}",
                    text_content=txt,
                    page_num=1,
                    valid_from=now,
                    embed_status="READY",
                    doc_title=f"FiQA {doc_id}",
                    external_id=f"bg/fiqa/{doc_id}",
                )
            )
            inputs.append(ModalInput(text=txt))
            keys.append(f"bg:fiqa:qwen3-vl-embedding:1024:{eh}")
    if len(chunks) < needed:
        raise RuntimeError(f"Insufficient FiQA passages: got {len(chunks)}, needed {needed}")
    return chunks, inputs, keys


# ---------------------------------------------------------------------------
# Concurrent DashScope embedding & deduplicated reranking
# ---------------------------------------------------------------------------


async def embed_with_cache(
    embedder: DashScopeMultimodalEmbedder,
    cache: EvalCache,
    keys: list[str],
    inputs: list[ModalInput],
    *,
    scope_prefix: str,
    concurrency: int = 10,
) -> np.ndarray:
    existing = cache.get_embeddings(keys)
    missing_indices = [i for i, k in enumerate(keys) if k not in existing]
    if missing_indices:
        print(
            f"[embed:{scope_prefix}] cache_hit={len(keys) - len(missing_indices)} "
            f"to_embed={len(missing_indices)} (concurrency={concurrency})",
            flush=True,
        )
        sem = asyncio.Semaphore(concurrency)
        pending_flush: list[tuple[str, np.ndarray]] = []
        flush_lock = asyncio.Lock()
        done_cnt = 0
        t0 = time.perf_counter()

        async def _worker(idx: int) -> None:
            nonlocal done_cnt
            key = keys[idx]
            item = inputs[idx]
            async with sem:
                tok = meter_scope.set(f"{scope_prefix}:{idx}")
                try:
                    vec = await embedder._embed_single(item)
                finally:
                    meter_scope.reset(tok)
            arr = np.asarray(vec, dtype=np.float32)
            async with flush_lock:
                existing[key] = arr
                pending_flush.append((key, arr))
                done_cnt += 1
                if len(pending_flush) >= 200:
                    cache.put_embeddings(pending_flush)
                    pending_flush.clear()
                if done_cnt % 1000 == 0 or done_cnt == len(missing_indices):
                    rate = done_cnt / max(0.01, time.perf_counter() - t0)
                    print(
                        f"  [{scope_prefix}] {done_cnt}/{len(missing_indices)} ({rate:.1f} req/s)",
                        flush=True,
                    )

        await asyncio.gather(*(_worker(i) for i in missing_indices))
        if pending_flush:
            cache.put_embeddings(pending_flush)
            pending_flush.clear()
    else:
        print(f"[embed:{scope_prefix}] 100% cache hit ({len(keys)} items)", flush=True)

    return np.vstack([existing[k] for k in keys])


async def rerank_pool_cached(
    reranker: DashScopeMultimodalReranker,
    cas: LocalCAS,
    cache: EvalCache,
    query_id: str,
    modal_query: ModalInput,
    pool: list[dict[str, Any]],
    sem: asyncio.Semaphore,
    stats: dict[str, int],
) -> list[dict[str, Any]]:
    if not pool:
        return []
    pool_ids = [item["chunk"].chunk_id for item in pool]
    rkey = sha256(
        json.dumps({"q": query_id, "pool": pool_ids}, separators=(",", ":")).encode()
    ).hexdigest()
    cached_scores = cache.get_rerank(rkey)
    if cached_scores is not None:
        stats["cache_hits"] += 1
        scores = cached_scores
    else:
        stats["api_calls"] += 1
        docs = []
        for item in pool:
            ch = item["chunk"]
            data = (
                cas.read_bytes(ch.blob_uri)
                if ch.modality == "visual_region" and ch.blob_uri
                else None
            )
            docs.append(ModalInput(text=ch.text_content, image_bytes=data))
        sub_queries = ([ModalInput(text=modal_query.text)] if modal_query.text else []) + (
            [ModalInput(image_bytes=modal_query.image_bytes)] if modal_query.image_bytes else []
        )
        scores = [0.0] * len(pool)
        async with sem:
            tok = meter_scope.set(f"rerank:{query_id}")
            try:
                for sub_q in sub_queries:
                    res = await reranker.rerank(sub_q, docs, top_n=len(docs))
                    if sorted(r.index for r in res) != list(range(len(docs))):
                        raise RuntimeError("Incomplete reranker permutation")
                    for rank, r_item in enumerate(res, 1):
                        scores[r_item.index] += (
                            r_item.score if len(sub_queries) == 1 else 1.0 / (60.0 + rank)
                        )
            finally:
                meter_scope.reset(tok)
        cache.put_rerank(rkey, scores)

    ranked_idx = sorted(range(len(pool)), key=lambda i: (-scores[i], i))
    return [pool[i] | {"final_score": scores[i]} for i in ranked_idx]


def is_gold_visual_chunk(ch: ChunkRecord, group: dict[str, Any], mode: str) -> bool:
    if ch.modality != "visual_region" or ch.bbox is None:
        return False
    labels = [group]
    if mode == "image_to_image":
        labels += [group | extra for extra in group.get("image_additional_relevance", [])]
    box = ch.bbox.model_dump()
    for g in labels:
        if (
            ch.external_id == g["document"]
            and ch.page_num == g["page"]
            and overlap(box, g["bbox"]) >= 0.5
        ):
            return True
    return False


class RetryAwareBudgetMeter(BudgetMeter):
    """Releases reservation on unbilled HTTP 429 rate-limit retries while preserving strict ceiling."""

    async def after(self, response) -> None:
        if response.status_code == 429:
            row, reserve, started = response.request.extensions["deltarag_eval_meter"]
            row.update(
                status=429, elapsed_ms=round((time.perf_counter() - started) * 1000, 3)
            )
            self.reserved_cny = max(0.0, self.reserved_cny - reserve)
            self.archive("response", row)
            return
        await super().after(response)


async def run_sub_b(args: argparse.Namespace) -> None:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(args.manifest, args.data, "formal")
    cache = EvalCache(args.cache_db)

    work_dir = args.cache_db.parent / "runtime"
    work_dir.mkdir(parents=True, exist_ok=True)
    cfg = benchmark_config(work_dir, args.settings_db)
    cas = LocalCAS(work_dir / "blobs")
    embedder = DashScopeMultimodalEmbedder(cfg.models.embedding)
    reranker = DashScopeMultimodalReranker(cfg.models.reranker)
    meter = RetryAwareBudgetMeter(
        limit_cny=args.budget_cny,
        ledger=args.output_dir / "sub_b_provider_requests.jsonl",
    )
    meter.attach(embedder)
    meter.attach(reranker)

    try:
        # 1. Load frozen Exp 3 Docling region view (1,037 text + 172 visual)
        exp3_chunks, exp3_inputs, exp3_keys = load_exp3_docling_region_chunks(
            manifest, args.native_cache, cas
        )
        exp3_vecs = await embed_with_cache(
            embedder,
            cache,
            exp3_keys,
            exp3_inputs,
            scope_prefix="exp3_unit",
            concurrency=args.embed_concurrency,
        )

        # 2. Load 216 frozen queries & embed once
        query_specs: list[tuple[str, dict[str, Any], str, str, ModalInput, str]] = []
        for group in manifest["groups"]:
            img_bytes = image_input(args.data, group["image"])
            img_sha = sha256(img_bytes).hexdigest()[:16]
            for mode in MODES:
                qid = f"{group['id']}:{mode}"
                q_text = (
                    ""
                    if mode == "image_to_image"
                    else group["joint" if mode == "image_and_text" else "text"]
                )
                sel_img = img_bytes if mode != "text_to_image" else None
                modal = ModalInput(text=q_text, image_bytes=sel_img)
                q_key = (
                    f"query:qwen3-vl-embedding:1024:{mode}:"
                    f"{sha256(q_text.encode()).hexdigest()[:16]}:{img_sha if sel_img else 'none'}"
                )
                query_specs.append((qid, group, mode, q_text, modal, q_key))

        q_vecs = await embed_with_cache(
            embedder,
            cache,
            [s[5] for s in query_specs],
            [s[4] for s in query_specs],
            scope_prefix="exp3_query",
            concurrency=args.embed_concurrency,
        )

        # 3. Assemble 25,000 real background text chunks (SciFact + NFCorpus cached + FiQA)
        max_dilution = max(args.dilutions)
        bg_chunks: list[ChunkRecord] = []
        bg_vec_parts: list[np.ndarray] = []
        bg_sources: dict[str, int] = {}

        if max_dilution > 0:
            sf_chunks, sf_vecs = load_cached_beir_db(
                ROOT / "benchmarks/runs/full-retrieval-2026-12-06/scifact/scifact/scifact.db",
                "scifact",
            )
            bg_chunks.extend(sf_chunks)
            bg_vec_parts.append(sf_vecs)
            bg_sources["scifact_cached"] = len(sf_chunks)

            nf_chunks, nf_vecs = load_cached_beir_db(
                ROOT / "benchmarks/runs/full-retrieval-2026-12-06/nfcorpus/nfcorpus/nfcorpus.db",
                "nfcorpus",
            )
            bg_chunks.extend(nf_chunks)
            bg_vec_parts.append(nf_vecs)
            bg_sources["nfcorpus_cached"] = len(nf_chunks)

            remaining = max(0, max_dilution - len(bg_chunks))
            if remaining > 0:
                fiqa_chunks, fiqa_inputs, fiqa_keys = load_fiqa_passages(remaining)
                fiqa_vecs = await embed_with_cache(
                    embedder,
                    cache,
                    fiqa_keys,
                    fiqa_inputs,
                    scope_prefix="bg_fiqa",
                    concurrency=args.embed_concurrency,
                )
                bg_chunks.extend(fiqa_chunks)
                bg_vec_parts.append(fiqa_vecs)
                bg_sources["fiqa_embedded"] = len(fiqa_chunks)

        all_bg_vecs = np.vstack(bg_vec_parts) if bg_vec_parts else np.zeros((0, 1024), np.float32)

        # 4. Run dilution ladder
        collection = CollectionInfo(
            collection_id="exp6-subb",
            name="exp6-subb",
            embed_provider="dashscope",
            embed_model="qwen3-vl-embedding",
            embedding_dim=1024,
            created_at=datetime(2026, 12, 6, tzinfo=UTC),
        )
        now = datetime(2026, 12, 6, tzinfo=UTC)
        rerank_sem = asyncio.Semaphore(args.rerank_concurrency)
        rerank_stats = {"api_calls": 0, "cache_hits": 0}
        per_query_rows: list[dict[str, Any]] = []

        families = {doc["id"]: doc["family"] for doc in manifest["documents"]}
        ordered_qids = sorted(s[0] for s in query_specs)
        qid_to_group = {s[0]: s[1] for s in query_specs}
        _, boot_groups = np.unique(
            [families[qid_to_group[q]["document"]] for q in ordered_qids],
            return_inverse=True,
        )

        ladder_summary: dict[str, Any] = {}

        for dil in args.dilutions:
            t_dil = time.perf_counter()
            cur_chunks = exp3_chunks + bg_chunks[:dil]
            cur_vecs = (
                np.vstack([exp3_vecs, all_bg_vecs[:dil]]) if dil > 0 else exp3_vecs
            )
            storage = ExactMemStorage(cur_chunks, cur_vecs)
            engine = TemporalRetrievalEngine(
                storage=storage,  # type: ignore[arg-type]
                cas=cas,
                embedder=embedder,
                reranker=reranker,
                rerank_candidates=12,
            )

            # Collect per-arm scores: arm_key -> {qid: scores_list}
            arm_scores: dict[str, dict[str, list[float]]] = defaultdict(dict)
            arm_diag: dict[str, dict[str, Any]] = defaultdict(
                lambda: {
                    "reserve_triggered": 0,
                    "visual_in_top8_before": [],
                    "visual_in_top8_after": [],
                    "gold_visual_in_top8_before": 0,
                    "gold_visual_in_top8_after": 0,
                    "gold_visual_in_fused": 0,
                    "gold_visual_ranks": [],
                }
            )

            async def _eval_one_query(
                q_idx: int,
                _engine=engine,
                _dil=dil,
                _arm_diag=arm_diag,
                _arm_scores=arm_scores,
            ) -> list[dict[str, Any]]:
                qid, group, mode, q_text, modal, _ = query_specs[q_idx]
                q_vec = q_vecs[q_idx].tolist()
                local_rows: list[dict[str, Any]] = []

                for fusion in ("potas", "rrf"):
                    t_rec = time.perf_counter()
                    ranked, _, _ = await _engine._recall_and_fuse_collection(
                        collection=collection,
                        query=q_text,
                        q_vec=q_vec,
                        temporal_mode="latest",
                        fusion_mode=fusion,
                        tree_boost_enabled=False,
                        at_time=None,
                        at_tx_time=None,
                        top_k=RECALL_TOP_K,
                        lineage_ids=None,
                        now=now,
                        skip_staged_activation=True,
                    )
                    recall_ms = (time.perf_counter() - t_rec) * 1000.0

                    pool_r0 = ranked[:BUDGET]
                    pool_r1 = _engine._reserve_visual_candidates(ranked, BUDGET)

                    ids_r0 = [it["chunk"].chunk_id for it in pool_r0]
                    ids_r1 = [it["chunk"].chunk_id for it in pool_r1]
                    triggered = ids_r0 != ids_r1
                    vis_before = sum(it["chunk"].modality == "visual_region" for it in pool_r0)
                    vis_after = sum(it["chunk"].modality == "visual_region" for it in pool_r1)
                    gold_rank = next(
                        (
                            r
                            for r, it in enumerate(ranked, 1)
                            if is_gold_visual_chunk(it["chunk"], group, mode)
                        ),
                        None,
                    )
                    gold_in_r0 = any(is_gold_visual_chunk(it["chunk"], group, mode) for it in pool_r0)
                    gold_in_r1 = any(is_gold_visual_chunk(it["chunk"], group, mode) for it in pool_r1)

                    diag = _arm_diag[fusion]
                    diag["reserve_triggered"] += int(triggered)
                    diag["visual_in_top8_before"].append(vis_before)
                    diag["visual_in_top8_after"].append(vis_after)
                    diag["gold_visual_in_top8_before"] += int(gold_in_r0)
                    diag["gold_visual_in_top8_after"] += int(gold_in_r1)
                    if gold_rank is not None:
                        diag["gold_visual_in_fused"] += 1
                        diag["gold_visual_ranks"].append(gold_rank)

                    for reserve_flag, pool in ((0, pool_r0), (1, pool_r1)):
                        # Without rerank (rerank=0)
                        arm0 = f"{fusion}:r{reserve_flag}:rr0"
                        row0 = {
                            "dilution": _dil,
                            "query_id": qid,
                            "group_id": group["id"],
                            "mode": mode,
                            "arm": arm0,
                            "reserve_triggered": triggered if reserve_flag else False,
                            "vis_in_top8": vis_after if reserve_flag else vis_before,
                            "gold_visual_fused_rank": gold_rank,
                            "hits": [citation(it) for it in pool[:TOP_K]],
                            "wall_ms_shared_recall": round(recall_ms, 3),
                            "wall_ms_arm_stage": 0.0,
                        }
                        _arm_scores[arm0][qid] = query_scores(row0, group)
                        local_rows.append(row0)

                        # With rerank (rerank=1)
                        if not args.skip_rerank:
                            t_rr = time.perf_counter()
                            reranked = await rerank_pool_cached(
                                reranker, cas, cache, qid, modal, pool, rerank_sem, rerank_stats
                            )
                            rr_ms = (time.perf_counter() - t_rr) * 1000.0
                            arm1 = f"{fusion}:r{reserve_flag}:rr1"
                            row1 = {
                                "dilution": _dil,
                                "query_id": qid,
                                "group_id": group["id"],
                                "mode": mode,
                                "arm": arm1,
                                "reserve_triggered": triggered if reserve_flag else False,
                                "vis_in_top8": vis_after if reserve_flag else vis_before,
                                "gold_visual_fused_rank": gold_rank,
                                "hits": [citation(it) for it in reranked[:TOP_K]],
                                "wall_ms_shared_recall": round(recall_ms, 3),
                                "wall_ms_arm_stage": round(rr_ms, 3),
                            }
                            _arm_scores[arm1][qid] = query_scores(row1, group)
                            local_rows.append(row1)
                return local_rows

            nested = await asyncio.gather(*(_eval_one_query(i) for i in range(len(query_specs))))
            for sub_rows in nested:
                per_query_rows.extend(sub_rows)

            # Summarize metrics + paired 9-doc-cluster Bootstrap 95% CI
            metric_names = (
                "page_recall_at_4",
                "page_recall_at_1",
                "region_citation_hit_at_4",
                "region_ndcg_at_4",
                "page_ndcg_at_4",
                "region_recall_at_4",
            )
            by_arm = {
                arm: np.array([rows[q] for q in ordered_qids], dtype=np.float64)
                for arm, rows in arm_scores.items()
            }
            pairs = [
                ("potas:r1:rr0", "potas:r0:rr0"),
                ("rrf:r1:rr0", "rrf:r0:rr0"),
                ("potas:r0:rr0", "rrf:r0:rr0"),
                ("potas:r1:rr0", "rrf:r1:rr0"),
            ]
            if not args.skip_rerank:
                pairs.extend(
                    [
                        ("potas:r1:rr1", "potas:r0:rr1"),
                        ("rrf:r1:rr1", "rrf:r0:rr1"),
                        ("potas:r0:rr1", "rrf:r0:rr1"),
                        ("potas:r1:rr1", "rrf:r1:rr1"),
                    ]
                )

            diff_tensor = np.stack(
                [by_arm[t][:, :-1] - by_arm[c][:, :-1] for t, c in pairs], axis=1
            )
            ci_low, ci_high = bootstrap_differences(diff_tensor, boot_groups, draws=DRAWS)
            paired_out = []
            for p_idx, (t, c) in enumerate(pairs):
                paired_out.append(
                    {
                        "treatment": t,
                        "control": c,
                        "metrics": {
                            m: {
                                "diff": round(float(diff_tensor[:, p_idx, m_i].mean()), 6),
                                "ci95": [
                                    round(float(ci_low[p_idx, m_i]), 6),
                                    round(float(ci_high[p_idx, m_i]), 6),
                                ],
                            }
                            for m_i, m in enumerate(metric_names)
                        },
                    }
                )

            by_mode_out: dict[str, dict[str, dict[str, float]]] = {}
            for mode in MODES:
                mask = np.array([q.endswith(f":{mode}") for q in ordered_qids])
                by_mode_out[mode] = {
                    arm: {
                        m: round(float(arr[mask, i].mean()), 6)
                        for i, m in enumerate(metric_names)
                    }
                    for arm, arr in by_arm.items()
                }

            diag_summary = {}
            for fusion, d in arm_diag.items():
                ranks = d["gold_visual_ranks"]
                diag_summary[fusion] = {
                    "reserve_trigger_count": d["reserve_triggered"],
                    "reserve_trigger_rate": round(d["reserve_triggered"] / len(ordered_qids), 6),
                    "avg_visual_in_top8_before": round(float(np.mean(d["visual_in_top8_before"])), 3),
                    "avg_visual_in_top8_after": round(float(np.mean(d["visual_in_top8_after"])), 3),
                    "gold_visual_in_top8_before": d["gold_visual_in_top8_before"],
                    "gold_visual_in_top8_after": d["gold_visual_in_top8_after"],
                    "gold_visual_rescued_by_reserve": (
                        d["gold_visual_in_top8_after"] - d["gold_visual_in_top8_before"]
                    ),
                    "gold_visual_in_fused_pool": d["gold_visual_in_fused"],
                    "gold_visual_median_fused_rank": float(np.median(ranks)) if ranks else None,
                    "gold_visual_p90_fused_rank": float(np.quantile(ranks, 0.90)) if ranks else None,
                }

            ladder_summary[str(dil)] = {
                "background_text_chunks": dil,
                "total_chunks": len(cur_chunks),
                "text_chunks": len(cur_chunks) - 172,
                "visual_chunks": 172,
                "visual_share": round(172 / len(cur_chunks), 6),
                "text_to_visual_ratio": round((len(cur_chunks) - 172) / 172, 2),
                "arms": {
                    arm: {
                        m: round(float(arr[:, i].mean()), 6)
                        for i, m in enumerate(metric_names)
                    }
                    for arm, arr in by_arm.items()
                },
                "by_mode": by_mode_out,
                "paired_bootstrap_ci95": paired_out,
                "diagnostics": diag_summary,
                "elapsed_s": round(time.perf_counter() - t_dil, 2),
            }
            print(
                f"[Sub-B dil={dil:>5} | vis={172/len(cur_chunks)*100:5.2f}%] "
                f"PoTAS trig={diag_summary['potas']['reserve_trigger_count']:>3}/216 "
                f"(rescued={diag_summary['potas']['gold_visual_rescued_by_reserve']:+d}) "
                f"| RRF trig={diag_summary['rrf']['reserve_trigger_count']:>3}/216 "
                f"(rescued={diag_summary['rrf']['gold_visual_rescued_by_reserve']:+d}) "
                f"| rerank_api={rerank_stats['api_calls']} cache={rerank_stats['cache_hits']}",
                flush=True,
            )

        billing = meter.report()
        billing_summary = {
            k: v for k, v in billing.items() if k != "requests"
        } | {"total_http_requests": len(billing["requests"])}

        report = {
            "experiment": "exp6_sub_b_visual_dilution",
            "generated_at": datetime.now(UTC).isoformat(),
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "seed": SEED,
            "bootstrap_draws": DRAWS,
            "bootstrap_groups": int(boot_groups.max() + 1),
            "queries": len(ordered_qids),
            "budget": BUDGET,
            "background_sources": bg_sources,
            "rerank_enabled": not args.skip_rerank,
            "rerank_dedup_stats": rerank_stats,
            "billing_summary": billing_summary,
            "dilutions": ladder_summary,
        }
        out_path = args.output_dir / "sub_b_visual_dilution.json"
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (args.output_dir / "sub_b_billing.json").write_text(
            json.dumps(billing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        raw_bytes = (
            "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in per_query_rows)
            + "\n"
        ).encode("utf-8")
        (args.output_dir / "sub_b_per_query.jsonl.gz").write_bytes(gzip.compress(raw_bytes, mtime=0))
        print(
            f"Saved Sub-Experiment B to {out_path} | "
            f"est_cny={billing_summary['estimated_cny_at_published_beijing_rates']:.4f} | "
            f"upper_cny={billing_summary['charged_cny_upper_from_usage']:.4f}",
            flush=True,
        )
    finally:
        await embedder.close()
        await reranker.close()
        cache.close()


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--manifest",
        type=Path,
        default=Path("benchmarks/fixtures/multimodal-e2e-frozen.json"),
    )
    cli.add_argument(
        "--data",
        type=Path,
        default=Path("benchmarks/datasets/multimodal-e2e"),
    )
    cli.add_argument(
        "--native-cache",
        type=Path,
        default=Path("benchmarks/runs/multimodal-e2e-2026-12-06/native-cache"),
    )
    cli.add_argument(
        "--settings-db",
        type=Path,
        default=Path("data/deltarag.db"),
    )
    cli.add_argument(
        "--cache-db",
        type=Path,
        default=Path("benchmarks/runs/exp6-subb-cache/cache.db"),
    )
    cli.add_argument(
        "--output-dir",
        type=Path,
        default=Path("benchmarks/evidence/exp6-ablation-churn-2026-12-06"),
    )
    cli.add_argument(
        "--dilutions",
        nargs="+",
        type=int,
        default=list(DILUTION_LEVELS),
    )
    cli.add_argument("--budget-cny", type=float, default=19.5)
    cli.add_argument("--embed-concurrency", type=int, default=10)
    cli.add_argument("--rerank-concurrency", type=int, default=8)
    cli.add_argument("--skip-rerank", action="store_true")
    args = cli.parse_args()
    asyncio.run(run_sub_b(args))


if __name__ == "__main__":
    main()
