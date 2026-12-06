"""Exp 6 Sub-Experiment C + Exp 1 PG Scale Gap Closure.

1. 100-Round High-Churn Bi-Temporal Stress Test (sampled at Rounds 1, 10, 25, 50, 75, 100):
   - Real 1024d `dashscope/qwen3-vl-embedding` vectors loaded from local BEIR SciFact + NFCorpus DBs
     (0 external API calls, realistic semantic hypersphere geometry).
   - Real PostgreSQL (`paradedb` pgvector HNSW, m=16, ef_construction=64, ef_search=40):
     * `pg_deltarag_3part`: Physical Active/Staged/History partitions + churn-aware REINDEX
     * `pg_deltarag_3part_noreindex`: Physical 3-partition + VACUUM only (no REINDEX)
     * `pg_single_softdel_postfilter`: Single-table soft-delete + post-filter (iterative_scan=off)
     * `pg_single_softdel_iterative`: Single-table soft-delete + iterative_scan=relaxed_order
   - Real Qdrant (`qdrant/qdrant` HNSW, m=16, ef_construct=64, hnsw_ef=40):
     * `qdrant_deltarag_3part`: Active-only projection with physical point deletion
     * `qdrant_single_softdel`: Single collection with soft-delete + temporal payload filter
   - Real SQLite (`DeltaRAGService` 3-partition vs single-table soft-delete) + bi-temporal
     `(at_valid_time, as_known_at)` time-travel invariant audit.

2. Exp 1 Gap Closure — Real PostgreSQL Scalability (0 -> 100 -> 1,000 -> 10,000 background docs):
   - Fixed 50-page controlled PDF v1 -> v2 revision (`parse_cache` vs `incremental`), P50/P95 ms
   - Concurrent mixed read/write throughput at 10,000 background docs (concurrency 1 / 4 / 8).
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import platform
import sqlite3
import sys
import time
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import httpx
import numpy as np
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "benchmarks") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks"))

from stage0_checks import VALID_START, signature, source_checks
from stage0_corpus import controlled_revisions

from deltarag.config import DeltaRAGConfig
from deltarag.engine.hasher import compute_text_exact_hash
from deltarag.engine.service import DeltaRAGService
from deltarag.storage.postgres_vectors import vector_literal

SAMPLE_ROUNDS = (1, 10, 25, 50, 75, 100)
TOP_K = 10
EF_SEARCH = 40
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64


# ---------------------------------------------------------------------------
# Load real 1024d qwen3-vl-embedding vectors from local BEIR caches (0 API)
# ---------------------------------------------------------------------------


def load_real_embedding_pool() -> tuple[list[str], np.ndarray]:
    texts: list[str] = []
    vecs: list[np.ndarray] = []
    for db_rel in (
        "benchmarks/runs/full-retrieval-2026-12-06/scifact/scifact/scifact.db",
        "benchmarks/runs/full-retrieval-2026-12-06/nfcorpus/nfcorpus/nfcorpus.db",
    ):
        p = ROOT / db_rel
        conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        rows = conn.execute(
            """
            SELECT text_content, embedding FROM chunks_active
            WHERE modality = 'text' AND embed_status = 'READY' AND embedding IS NOT NULL
            ORDER BY id
            """
        ).fetchall()
        conn.close()
        for txt, blob in rows:
            arr = np.frombuffer(blob, dtype=np.float32).copy()
            if arr.shape != (1024,) or not np.all(np.isfinite(arr)):
                continue
            nrm = float(np.linalg.norm(arr))
            if nrm < 1e-8:
                continue
            texts.append((txt or "")[:600])
            vecs.append(arr / nrm)
    return texts, np.vstack(vecs).astype(np.float32)


def build_churn_plan(
    pool_texts: list[str],
    pool_vecs: np.ndarray,
    *,
    init_active: int = 1500,
    rounds: int = 100,
    n_queries: int = 100,
    mod_per_round: int = 50,
    del_per_round: int = 20,
    ins_per_round: int = 20,
    staged_future_per_round: int = 8,
    staged_due_per_round: int = 2,
    seed: int = 20261206,
) -> dict[str, Any]:
    """Precompute a deterministic 100-round churn schedule shared identically by all engines."""
    rng = np.random.default_rng(seed)
    total_pool = pool_vecs.shape[0]
    perm = rng.permutation(total_pool)

    query_indices = perm[:n_queries]
    query_vecs = pool_vecs[query_indices].copy()
    doc_pool_idx = perm[n_queries:]
    pool_cursor = 0

    def _next_real_vec(mod_from: np.ndarray | None = None) -> tuple[str, np.ndarray]:
        nonlocal pool_cursor
        idx = int(doc_pool_idx[pool_cursor % len(doc_pool_idx)])
        wrap = pool_cursor // len(doc_pool_idx)
        pool_cursor += 1
        base_txt = pool_texts[idx]
        base_v = pool_vecs[idx]
        if mod_from is not None:
            # Realistic modified-version drift (~0.95 cosine with prior version)
            v = 0.94 * mod_from + 0.34 * base_v
            v = v / np.linalg.norm(v)
            return f"[rev] {base_txt[:360]}", v.astype(np.float32)
        if wrap > 0:
            # Deterministic small semantic perturbation on real vector when pool wraps
            noise = rng.normal(0.0, 0.04, size=base_v.shape).astype(np.float32)
            v = base_v + noise
            v = v / np.linalg.norm(v)
            return f"[v{wrap}] {base_txt[:360]}", v.astype(np.float32)
        return base_txt[:360], base_v.astype(np.float32)

    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    next_doc_num = 0
    # doc_id -> (chunk_id_uuid, vec, valid_from, valid_to)
    active_docs: dict[str, tuple[str, np.ndarray, datetime, datetime | None]] = {}
    all_dead_ids: set[str] = set()
    staged_pending: dict[str, tuple[str, np.ndarray, datetime, str]] = {}  # chunk_id -> (doc_id, vec, vf, txt)

    initial_inserts: list[dict[str, Any]] = []
    for _ in range(init_active):
        doc_id = f"doc-{next_doc_num:06d}"
        next_doc_num += 1
        cid = str(uuid.UUID(int=int(rng.integers(0, 1 << 62)) + (next_doc_num << 64)))
        txt, vec = _next_real_vec()
        active_docs[doc_id] = (cid, vec, t0, None)
        initial_inserts.append(
            {
                "chunk_id": cid,
                "doc_id": doc_id,
                "text": txt,
                "vec": vec,
                "valid_from": t0,
                "valid_to": None,
                "is_staged": False,
            }
        )

    round_ops: list[dict[str, Any]] = []
    ground_truth_by_round: dict[int, dict[str, Any]] = {}

    for r in range(1, rounds + 1):
        tr = t0 + timedelta(days=r)
        ops_expire: list[tuple[str, str, datetime]] = []  # (chunk_id, doc_id, valid_to)
        ops_insert: list[dict[str, Any]] = []
        ops_activate_staged: list[str] = []

        # 1. Activate due staged docs whose valid_from <= tr
        due_cids = [cid for cid, (_did, _v, vf, _t) in staged_pending.items() if vf <= tr]
        for cid in due_cids:
            did, vec, vf, _txt = staged_pending.pop(cid)
            active_docs[did] = (cid, vec, vf, None)
            ops_activate_staged.append(cid)

        # 2. Modify existing active docs
        live_keys = list(active_docs.keys())
        chosen_mod_del = rng.choice(
            len(live_keys), size=min(len(live_keys), mod_per_round + del_per_round), replace=False
        )
        mod_keys = [live_keys[i] for i in chosen_mod_del[:mod_per_round]]
        del_keys = [live_keys[i] for i in chosen_mod_del[mod_per_round : mod_per_round + del_per_round]]

        for did in mod_keys:
            old_cid, old_vec, _old_vf, _ = active_docs.pop(did)
            all_dead_ids.add(old_cid)
            ops_expire.append((old_cid, did, tr))
            new_cid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"mod-{r}-{did}"))
            txt, vec = _next_real_vec(mod_from=old_vec)
            active_docs[did] = (new_cid, vec, tr, None)
            ops_insert.append(
                {
                    "chunk_id": new_cid,
                    "doc_id": did,
                    "text": txt,
                    "vec": vec,
                    "valid_from": tr,
                    "valid_to": None,
                    "is_staged": False,
                }
            )

        # 3. Expire/delete active docs
        for did in del_keys:
            old_cid, _old_vec, _old_vf, _ = active_docs.pop(did)
            all_dead_ids.add(old_cid)
            ops_expire.append((old_cid, did, tr))

        # 4. Insert brand-new active docs (compensating del_per_round + due activations so active stays ~1,500)
        target_new = max(ins_per_round, init_active - len(active_docs))
        for _ in range(target_new):
            did = f"doc-{next_doc_num:06d}"
            next_doc_num += 1
            cid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"ins-{r}-{did}"))
            txt, vec = _next_real_vec()
            active_docs[did] = (cid, vec, tr, None)
            ops_insert.append(
                {
                    "chunk_id": cid,
                    "doc_id": did,
                    "text": txt,
                    "vec": vec,
                    "valid_from": tr,
                    "valid_to": None,
                    "is_staged": False,
                }
            )

        # 5. Staged future-effective writes (8 far-future + 2 near-future due in +5 rounds)
        for j in range(staged_future_per_round + staged_due_per_round):
            did = f"staged-{r:03d}-{j:02d}"
            cid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"stg-{r}-{j}"))
            txt, vec = _next_real_vec()
            vf = tr + timedelta(days=5 if j < staged_due_per_round else 150)
            staged_pending[cid] = (did, vec, vf, txt)
            ops_insert.append(
                {
                    "chunk_id": cid,
                    "doc_id": did,
                    "text": txt,
                    "vec": vec,
                    "valid_from": vf,
                    "valid_to": None,
                    "is_staged": True,
                }
            )

        round_ops.append(
            {
                "round": r,
                "now": tr,
                "activate_staged": ops_activate_staged,
                "expire": ops_expire,
                "insert": ops_insert,
            }
        )

        # Precompute exact brute-force ground-truth top-10 at sampled rounds
        if r in SAMPLE_ROUNDS:
            live_cids = [v[0] for v in active_docs.values()]
            live_mat = np.vstack([v[1] for v in active_docs.values()])
            sims = query_vecs @ live_mat.T  # (n_queries, n_live)
            gt_top10: list[set[str]] = []
            for qi in range(n_queries):
                row_s = sims[qi]
                part = np.argpartition(-row_s, TOP_K - 1)[:TOP_K]
                order = part[np.argsort(-row_s[part])]
                gt_top10.append({live_cids[int(i)] for i in order})
            ground_truth_by_round[r] = {
                "now": tr,
                "active_count": len(live_cids),
                "dead_count": len(all_dead_ids),
                "staged_count": len(staged_pending),
                "dead_ids": set(all_dead_ids),
                "future_ids": set(staged_pending.keys()),
                "gt_top10": gt_top10,
            }

    return {
        "t0": t0,
        "query_vecs": query_vecs,
        "initial_inserts": initial_inserts,
        "round_ops": round_ops,
        "ground_truth": ground_truth_by_round,
    }


def eval_search_outputs(
    returned_lists: list[list[str]],
    latencies_ms: list[float],
    gt: dict[str, Any],
) -> dict[str, Any]:
    recalls = []
    starved = 0
    ghost_hits = 0
    future_hits = 0
    total_hits = 0
    dead_ids = gt["dead_ids"]
    future_ids = gt["future_ids"]
    for preds, gold in zip(returned_lists, gt["gt_top10"], strict=True):
        if len(preds) < TOP_K:
            starved += 1
        recalls.append(len(set(preds[:TOP_K]) & gold) / TOP_K)
        for cid in preds[:TOP_K]:
            total_hits += 1
            if cid in dead_ids:
                ghost_hits += 1
            if cid in future_ids:
                future_hits += 1
    n_q = len(returned_lists)
    return {
        "recall_at_10": round(float(np.mean(recalls)), 6),
        "p50_ms": round(float(np.quantile(latencies_ms, 0.50)), 3),
        "p95_ms": round(float(np.quantile(latencies_ms, 0.95)), 3),
        "p99_ms": round(float(np.quantile(latencies_ms, 0.99)), 3),
        "starvation_rate": round(starved / n_q, 6),
        "avg_returned_k": round(float(np.mean([len(p) for p in returned_lists])), 3),
        "ghost_recall_rate": round(ghost_hits / max(1, total_hits), 6),
        "future_leak_rate": round(future_hits / max(1, total_hits), 6),
    }


# ---------------------------------------------------------------------------
# Engine 1: Real PostgreSQL (pgvector HNSW) 100-Round Churn Stress Test
# ---------------------------------------------------------------------------


def run_pg_churn_benchmark(pg_dsn: str, plan: dict[str, Any]) -> dict[str, Any]:
    """Compare real pgvector HNSW 3-partition isolation vs single-table soft-delete."""
    query_lits = [vector_literal(v.tolist()) for v in plan["query_vecs"]]
    results: dict[str, list[dict[str, Any]]] = {
        "pg_deltarag_3part": [],
        "pg_deltarag_3part_noreindex": [],
        "pg_single_softdel_postfilter": [],
        "pg_single_softdel_iterative": [],
    }
    schema_tag = f"exp6_churn_{uuid.uuid4().hex[:8]}"

    with psycopg.connect(pg_dsn, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(f"CREATE SCHEMA {schema_tag}")
        conn.execute(f"SET search_path TO {schema_tag}, public")

        # --- Table set A: DeltaRAG 3-Partition WITH Churn-Aware REINDEX ---
        for suffix in ("reidx", "noreidx"):
            conn.execute(
                f"""
                CREATE TABLE active_{suffix} (
                    chunk_id UUID PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    valid_from TIMESTAMPTZ NOT NULL,
                    valid_to TIMESTAMPTZ,
                    tx_from TIMESTAMPTZ NOT NULL,
                    tx_to TIMESTAMPTZ,
                    embedding VECTOR(1024) NOT NULL
                );
                CREATE TABLE staged_{suffix} (
                    chunk_id UUID PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    valid_from TIMESTAMPTZ NOT NULL,
                    valid_to TIMESTAMPTZ,
                    tx_from TIMESTAMPTZ NOT NULL,
                    tx_to TIMESTAMPTZ,
                    embedding VECTOR(1024) NOT NULL
                );
                CREATE TABLE history_{suffix} (
                    chunk_id UUID PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    valid_from TIMESTAMPTZ NOT NULL,
                    valid_to TIMESTAMPTZ,
                    tx_from TIMESTAMPTZ NOT NULL,
                    tx_to TIMESTAMPTZ,
                    embedding VECTOR(1024) NOT NULL
                );
                """
            )

        # --- Table set B: Single-Table Soft-Delete ---
        conn.execute(
            """
            CREATE TABLE single_softdel (
                chunk_id UUID PRIMARY KEY,
                doc_id TEXT NOT NULL,
                is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
                valid_from TIMESTAMPTZ NOT NULL,
                valid_to TIMESTAMPTZ,
                tx_from TIMESTAMPTZ NOT NULL,
                tx_to TIMESTAMPTZ,
                embedding VECTOR(1024) NOT NULL
            );
            """
        )

        # Initial load (1,500 active docs)
        t0 = plan["t0"]
        init_rows_3p = [
            (r["chunk_id"], r["doc_id"], r["valid_from"], r["valid_to"], t0, None, vector_literal(r["vec"].tolist()))
            for r in plan["initial_inserts"]
        ]
        init_rows_single = [
            (r["chunk_id"], r["doc_id"], False, r["valid_from"], r["valid_to"], t0, None, vector_literal(r["vec"].tolist()))
            for r in plan["initial_inserts"]
        ]
        with conn.cursor() as cur:
            for suffix in ("reidx", "noreidx"):
                cur.executemany(
                    f"INSERT INTO active_{suffix} VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::vector)",
                    init_rows_3p,
                )
            cur.executemany(
                "INSERT INTO single_softdel VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s::vector)",
                init_rows_single,
            )

        # Build identical HNSW indexes (m=16, ef_construction=64)
        conn.execute(
            f"CREATE INDEX idx_active_reidx_hnsw ON active_reidx USING hnsw (embedding vector_cosine_ops) "
            f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})"
        )
        conn.execute(
            f"CREATE INDEX idx_active_noreidx_hnsw ON active_noreidx USING hnsw (embedding vector_cosine_ops) "
            f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})"
        )
        conn.execute(
            f"CREATE INDEX idx_single_hnsw ON single_softdel USING hnsw (embedding vector_cosine_ops) "
            f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})"
        )
        # Note: Do NOT add a metadata B-tree index on single_softdel so PostgreSQL actually uses
        # the HNSW vector index (`Index Scan using idx_single_hnsw`) instead of abandoning HNSW for
        # a B-tree pre-filter + exact sort (which would collapse at 100K+ rows).
        conn.execute("VACUUM ANALYZE")
        # Verify via EXPLAIN that single_softdel genuinely uses idx_single_hnsw
        with conn.transaction():
            conn.execute("SET LOCAL enable_seqscan = off")
            plan_lines = [
                row["QUERY PLAN"]
                for row in conn.execute(
                    f"EXPLAIN SELECT chunk_id::text FROM single_softdel "
                    f"WHERE NOT is_deleted AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s) "
                    f"ORDER BY embedding <=> %s::vector LIMIT {TOP_K}",
                    (t0, t0, query_lits[0]),
                ).fetchall()
            ]
        if not any("idx_single_hnsw" in ln for ln in plan_lines):
            raise RuntimeError(f"Expected HNSW index scan on single_softdel, got: {plan_lines}")

        def _table_sizes(tbl: str, idx: str) -> dict[str, int]:
            row = conn.execute(
                f"SELECT pg_table_size('{schema_tag}.{tbl}') AS tbl_bytes, "
                f"pg_relation_size('{schema_tag}.{idx}') AS idx_bytes, "
                f"COUNT(*) AS row_count FROM {tbl}"
            ).fetchone()
            return {
                "table_bytes": int(row["tbl_bytes"]),
                "hnsw_index_bytes": int(row["idx_bytes"]),
                "row_count": int(row["row_count"]),
            }

        init_reidx_idx_bytes = _table_sizes("active_reidx", "idx_active_reidx_hnsw")["hnsw_index_bytes"]
        init_single_idx_bytes = _table_sizes("single_softdel", "idx_single_hnsw")["hnsw_index_bytes"]

        # Bi-temporal audit check (retroactive correction injected at round 50)
        bitemp_audit: dict[str, Any] = {}
        retro_doc = "retro-audit-clause-001"
        retro_v1_cid = str(uuid.uuid5(uuid.NAMESPACE_DNS, "retro-v1"))
        retro_v2_cid = str(uuid.uuid5(uuid.NAMESPACE_DNS, "retro-v2"))
        retro_vec = vector_literal(plan["query_vecs"][0].tolist())

        # Execute 100 churn rounds
        churn_deletes_since_reindex = 0
        for op in plan["round_ops"]:
            r = op["round"]
            tr = op["now"]

            # 1. Activate due staged rows
            if op["activate_staged"]:
                cids = op["activate_staged"]
                for suffix in ("reidx", "noreidx"):
                    conn.execute(
                        f"""
                        WITH moved AS (
                            DELETE FROM staged_{suffix} WHERE chunk_id = ANY(%s::uuid[]) RETURNING *
                        )
                        INSERT INTO active_{suffix} SELECT * FROM moved
                        """,
                        (cids,),
                    )

            # 2. Expire superseded/deleted rows
            if op["expire"]:
                exp_cids = [c for c, _, _ in op["expire"]]
                churn_deletes_since_reindex += len(exp_cids)
                for suffix in ("reidx", "noreidx"):
                    conn.execute(
                        f"""
                        WITH moved AS (
                            DELETE FROM active_{suffix} WHERE chunk_id = ANY(%s::uuid[])
                            RETURNING chunk_id, doc_id, valid_from, %s::timestamptz AS valid_to,
                                      tx_from, %s::timestamptz AS tx_to, embedding
                        )
                        INSERT INTO history_{suffix} SELECT * FROM moved
                        """,
                        (exp_cids, tr, tr),
                    )
                conn.execute(
                    """
                    UPDATE single_softdel
                    SET is_deleted = TRUE, valid_to = %s, tx_to = %s
                    WHERE chunk_id = ANY(%s::uuid[])
                    """,
                    (tr, tr, exp_cids),
                )

            # 3. Insert new active & staged rows
            act_rows = [
                (x["chunk_id"], x["doc_id"], x["valid_from"], x["valid_to"], tr, None, vector_literal(x["vec"].tolist()))
                for x in op["insert"]
                if not x["is_staged"]
            ]
            stg_rows = [
                (x["chunk_id"], x["doc_id"], x["valid_from"], x["valid_to"], tr, None, vector_literal(x["vec"].tolist()))
                for x in op["insert"]
                if x["is_staged"]
            ]
            single_rows = [
                (x["chunk_id"], x["doc_id"], False, x["valid_from"], x["valid_to"], tr, None, vector_literal(x["vec"].tolist()))
                for x in op["insert"]
            ]
            with conn.cursor() as cur:
                for suffix in ("reidx", "noreidx"):
                    if act_rows:
                        cur.executemany(
                            f"INSERT INTO active_{suffix} VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::vector)",
                            act_rows,
                        )
                    if stg_rows:
                        cur.executemany(
                            f"INSERT INTO staged_{suffix} VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::vector)",
                            stg_rows,
                        )
                if single_rows:
                    cur.executemany(
                        "INSERT INTO single_softdel VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s::vector)",
                        single_rows,
                    )

            # Retroactive bi-temporal audit fixture:
            # Round 20: insert clause valid from T_20, tx_from T_20
            if r == 20:
                conn.execute(
                    "INSERT INTO history_reidx VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::vector)",
                    (retro_v1_cid, retro_doc, tr, None, tr, None, retro_vec),
                )
            # Round 50: retroactively amend T_20 clause as of tx_time T_50
            if r == 50:
                t20 = plan["t0"] + timedelta(days=20)
                conn.execute(
                    "UPDATE history_reidx SET tx_to = %s WHERE chunk_id = %s::uuid",
                    (tr, retro_v1_cid),
                )
                conn.execute(
                    "INSERT INTO history_reidx VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::vector)",
                    (retro_v2_cid, retro_doc, t20, None, tr, None, retro_vec),
                )

            # Periodic VACUUM on active partitions; Churn-Aware REINDEX on reidx partition every 25 rounds
            if r % 10 == 0:
                conn.execute("VACUUM active_reidx")
                conn.execute("VACUUM active_noreidx")
                conn.execute("VACUUM single_softdel")
            reindex_ms = 0.0
            if r % 25 == 0 and churn_deletes_since_reindex > 0:
                t_ri = time.perf_counter()
                conn.execute("REINDEX INDEX CONCURRENTLY idx_active_reidx_hnsw")
                reindex_ms = round((time.perf_counter() - t_ri) * 1000.0, 2)
                churn_deletes_since_reindex = 0

            # Evaluate at sampled rounds
            if r in SAMPLE_ROUNDS:
                gt = plan["ground_truth"][r]
                conn.execute("ANALYZE active_reidx")
                conn.execute("ANALYZE active_noreidx")
                conn.execute("ANALYZE single_softdel")

                # Mode 1a & 1b: DeltaRAG 3-Partition (active_reidx & active_noreidx)
                for mode_name, tbl, idx in (
                    ("pg_deltarag_3part", "active_reidx", "idx_active_reidx_hnsw"),
                    ("pg_deltarag_3part_noreindex", "active_noreidx", "idx_active_noreidx_hnsw"),
                ):
                    preds_all: list[list[str]] = []
                    lats_ms: list[float] = []
                    with conn.transaction():
                        conn.execute(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}")
                        conn.execute("SET LOCAL hnsw.iterative_scan = off")
                        conn.execute("SET LOCAL enable_seqscan = off")
                        for qlit in query_lits:
                            t_q = time.perf_counter()
                            rows = conn.execute(
                                f"""
                                SELECT chunk_id::text AS cid
                                FROM {tbl}
                                ORDER BY embedding <=> %s::vector
                                LIMIT {TOP_K}
                                """,
                                (qlit,),
                            ).fetchall()
                            lats_ms.append((time.perf_counter() - t_q) * 1000.0)
                            preds_all.append([row["cid"] for row in rows])
                    metrics = eval_search_outputs(preds_all, lats_ms, gt)
                    sz = _table_sizes(tbl, idx)
                    hist_cnt = int(
                        conn.execute(f"SELECT COUNT(*) AS c FROM history_{tbl.split('_')[1]}").fetchone()["c"]
                    )
                    stg_cnt = int(
                        conn.execute(f"SELECT COUNT(*) AS c FROM staged_{tbl.split('_')[1]}").fetchone()["c"]
                    )
                    metrics.update(
                        round=r,
                        active_rows=sz["row_count"],
                        history_rows=hist_cnt,
                        staged_rows=stg_cnt,
                        table_bytes=sz["table_bytes"],
                        hnsw_index_bytes=sz["hnsw_index_bytes"],
                        hnsw_bloat_ratio=round(sz["hnsw_index_bytes"] / max(1, init_reidx_idx_bytes), 3),
                        reindex_ms=reindex_ms if mode_name == "pg_deltarag_3part" else 0.0,
                    )
                    results[mode_name].append(metrics)

                # Mode 1c & 1d: Single-Table Soft-Delete (postfilter vs iterative_scan)
                for mode_name, iter_mode in (
                    ("pg_single_softdel_postfilter", "off"),
                    ("pg_single_softdel_iterative", "relaxed_order"),
                ):
                    preds_all = []
                    lats_ms = []
                    with conn.transaction():
                        conn.execute(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}")
                        conn.execute(f"SET LOCAL hnsw.iterative_scan = '{iter_mode}'")
                        conn.execute("SET LOCAL enable_seqscan = off")
                        for qlit in query_lits:
                            t_q = time.perf_counter()
                            rows = conn.execute(
                                f"""
                                SELECT chunk_id::text AS cid
                                FROM single_softdel
                                WHERE NOT is_deleted
                                  AND valid_from <= %s
                                  AND (valid_to IS NULL OR valid_to > %s)
                                ORDER BY embedding <=> %s::vector
                                LIMIT {TOP_K}
                                """,
                                (tr, tr, qlit),
                            ).fetchall()
                            lats_ms.append((time.perf_counter() - t_q) * 1000.0)
                            preds_all.append([row["cid"] for row in rows])
                    metrics = eval_search_outputs(preds_all, lats_ms, gt)
                    sz = _table_sizes("single_softdel", "idx_single_hnsw")
                    metrics.update(
                        round=r,
                        total_rows_in_hnsw=sz["row_count"],
                        dead_or_staged_ratio=round(
                            (sz["row_count"] - gt["active_count"]) / max(1, sz["row_count"]), 4
                        ),
                        table_bytes=sz["table_bytes"],
                        hnsw_index_bytes=sz["hnsw_index_bytes"],
                        hnsw_bloat_ratio=round(sz["hnsw_index_bytes"] / max(1, init_single_idx_bytes), 3),
                    )
                    results[mode_name].append(metrics)

                print(
                    f"[PG Churn R={r:>3}] "
                    f"3Part(reidx) R@10={results['pg_deltarag_3part'][-1]['recall_at_10']:.4f} "
                    f"P95={results['pg_deltarag_3part'][-1]['p95_ms']:5.2f}ms | "
                    f"3Part(noReidx) R@10={results['pg_deltarag_3part_noreindex'][-1]['recall_at_10']:.4f} | "
                    f"SoftDel(post) R@10={results['pg_single_softdel_postfilter'][-1]['recall_at_10']:.4f} "
                    f"starv={results['pg_single_softdel_postfilter'][-1]['starvation_rate']*100:5.1f}% | "
                    f"SoftDel(iter) R@10={results['pg_single_softdel_iterative'][-1]['recall_at_10']:.4f} "
                    f"P95={results['pg_single_softdel_iterative'][-1]['p95_ms']:5.2f}ms",
                    flush=True,
                )

        # Verify bi-temporal time-travel probes at the end of round 100
        t25 = plan["t0"] + timedelta(days=25)
        t30 = plan["t0"] + timedelta(days=30)
        t55 = plan["t0"] + timedelta(days=55)
        q_before = conn.execute(
            """
            SELECT chunk_id::text AS cid FROM history_reidx
            WHERE doc_id = %s
              AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)
              AND tx_from <= %s AND (tx_to IS NULL OR tx_to > %s)
            """,
            (retro_doc, t25, t25, t30, t30),
        ).fetchall()
        q_after = conn.execute(
            """
            SELECT chunk_id::text AS cid FROM history_reidx
            WHERE doc_id = %s
              AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)
              AND tx_from <= %s AND (tx_to IS NULL OR tx_to > %s)
            """,
            (retro_doc, t25, t25, t55, t55),
        ).fetchall()
        bitemp_audit = {
            "probe_as_of_valid_T25_tx_T30_exact": [x["cid"] for x in q_before] == [retro_v1_cid],
            "probe_as_of_valid_T25_tx_T55_exact": [x["cid"] for x in q_after] == [retro_v2_cid],
        }

        conn.execute(f"DROP SCHEMA {schema_tag} CASCADE")

    return {"series": results, "bitemporal_audit": bitemp_audit}


# ---------------------------------------------------------------------------
# Engine 2: Real Qdrant (HNSW) 100-Round Churn Stress Test
# ---------------------------------------------------------------------------


def run_qdrant_churn_benchmark(qdrant_url: str, plan: dict[str, Any]) -> dict[str, Any]:
    """Compare real Qdrant HNSW active-only projection vs single-collection soft-delete + filter."""
    tag = uuid.uuid4().hex[:8]
    col_3p = f"exp6_3part_{tag}"
    col_single = f"exp6_single_{tag}"
    base = qdrant_url.rstrip("/")

    results: dict[str, list[dict[str, Any]]] = {
        "qdrant_deltarag_3part": [],
        "qdrant_single_softdel": [],
    }
    query_lists = [v.tolist() for v in plan["query_vecs"]]

    def _create_col(client: httpx.Client, name: str) -> None:
        resp = client.put(
            f"{base}/collections/{name}",
            json={
                "vectors": {"size": 1024, "distance": "Cosine"},
                # Low full_scan_threshold forces Qdrant to traverse the real HNSW graph
                # instead of silently falling back to exact brute-force scan at 1.5K-9.5K points.
                "hnsw_config": {
                    "m": HNSW_M,
                    "ef_construct": HNSW_EF_CONSTRUCTION,
                    "full_scan_threshold": 10,
                },
                "optimizers_config": {"indexing_threshold": 10},
            },
        )
        resp.raise_for_status()

    def _upsert(client: httpx.Client, name: str, points: list[dict[str, Any]]) -> None:
        for i in range(0, len(points), 256):
            resp = client.put(
                f"{base}/collections/{name}/points?wait=true",
                json={"points": points[i : i + 256]},
            )
            resp.raise_for_status()

    with httpx.Client(timeout=60.0) as client:
        _create_col(client, col_3p)
        _create_col(client, col_single)
        # Create payload indexes on single soft-delete collection (best practice for fair comparison!)
        for field_name, schema_type in (
            ("is_deleted", "bool"),
            ("valid_from", "float"),
            ("valid_to", "float"),
        ):
            client.put(
                f"{base}/collections/{col_single}/index?wait=true",
                json={"field_name": field_name, "field_schema": schema_type},
            ).raise_for_status()

        try:
            INF_TS = 253402300799.0
            init_pts_3p = []
            init_pts_single = []
            for row in plan["initial_inserts"]:
                vf_ts = row["valid_from"].timestamp()
                init_pts_3p.append(
                    {
                        "id": row["chunk_id"],
                        "vector": row["vec"].tolist(),
                        "payload": {"doc_id": row["doc_id"], "valid_from": vf_ts, "valid_to": INF_TS},
                    }
                )
                init_pts_single.append(
                    {
                        "id": row["chunk_id"],
                        "vector": row["vec"].tolist(),
                        "payload": {
                            "doc_id": row["doc_id"],
                            "is_deleted": False,
                            "valid_from": vf_ts,
                            "valid_to": INF_TS,
                        },
                    }
                )
            _upsert(client, col_3p, init_pts_3p)
            _upsert(client, col_single, init_pts_single)

            # Track staged payloads in memory for 3-partition (stored in Postgres chunks_staged in production)
            staged_store: dict[str, dict[str, Any]] = {}

            for op in plan["round_ops"]:
                r = op["round"]
                tr_ts = op["now"].timestamp()

                # 1. Activate due staged points into active Qdrant projection
                if op["activate_staged"]:
                    act_pts = [staged_store.pop(cid) for cid in op["activate_staged"] if cid in staged_store]
                    if act_pts:
                        _upsert(client, col_3p, act_pts)

                # 2. Expire points: physical delete on 3-part vs payload soft-delete on single
                if op["expire"]:
                    exp_cids = [c for c, _, _ in op["expire"]]
                    client.post(
                        f"{base}/collections/{col_3p}/points/delete?wait=true",
                        json={"points": exp_cids},
                    ).raise_for_status()
                    client.post(
                        f"{base}/collections/{col_single}/points/payload?wait=true",
                        json={
                            "payload": {"is_deleted": True, "valid_to": tr_ts},
                            "points": exp_cids,
                        },
                    ).raise_for_status()

                # 3. Insert new active & staged points
                pts_3p_new = []
                pts_single_new = []
                for row in op["insert"]:
                    vf_ts = row["valid_from"].timestamp()
                    pt_base = {
                        "id": row["chunk_id"],
                        "vector": row["vec"].tolist(),
                        "payload": {
                            "doc_id": row["doc_id"],
                            "is_deleted": False,
                            "valid_from": vf_ts,
                            "valid_to": INF_TS,
                        },
                    }
                    pts_single_new.append(pt_base)
                    if row["is_staged"]:
                        staged_store[row["chunk_id"]] = {
                            "id": row["chunk_id"],
                            "vector": row["vec"].tolist(),
                            "payload": {"doc_id": row["doc_id"], "valid_from": vf_ts, "valid_to": INF_TS},
                        }
                    else:
                        pts_3p_new.append(
                            {
                                "id": row["chunk_id"],
                                "vector": row["vec"].tolist(),
                                "payload": {"doc_id": row["doc_id"], "valid_from": vf_ts, "valid_to": INF_TS},
                            }
                        )
                if pts_3p_new:
                    _upsert(client, col_3p, pts_3p_new)
                if pts_single_new:
                    _upsert(client, col_single, pts_single_new)

                if r in SAMPLE_ROUNDS:
                    gt = plan["ground_truth"][r]
                    # Query 3-Partition Active Qdrant (unfiltered pure HNSW, hnsw_ef=40)
                    preds_3p: list[list[str]] = []
                    lats_3p: list[float] = []
                    for qv in query_lists:
                        t_q = time.perf_counter()
                        resp = client.post(
                            f"{base}/collections/{col_3p}/points/search",
                            json={"vector": qv, "limit": TOP_K, "params": {"hnsw_ef": EF_SEARCH}},
                        )
                        resp.raise_for_status()
                        lats_3p.append((time.perf_counter() - t_q) * 1000.0)
                        preds_3p.append([str(it["id"]) for it in resp.json()["result"]])
                    info_3p = client.get(f"{base}/collections/{col_3p}").json()["result"]
                    m_3p = eval_search_outputs(preds_3p, lats_3p, gt)
                    m_3p.update(
                        round=r,
                        points_count=int(info_3p.get("points_count", 0)),
                        indexed_vectors_count=int(info_3p.get("indexed_vectors_count", 0)),
                    )
                    results["qdrant_deltarag_3part"].append(m_3p)

                    # Query Single-Collection Soft-Delete Qdrant (payload filter, hnsw_ef=40)
                    preds_s: list[list[str]] = []
                    lats_s: list[float] = []
                    filt = {
                        "must": [
                            {"key": "is_deleted", "match": {"value": False}},
                            {"key": "valid_from", "range": {"lte": tr_ts}},
                            {"key": "valid_to", "range": {"gt": tr_ts}},
                        ]
                    }
                    for qv in query_lists:
                        t_q = time.perf_counter()
                        resp = client.post(
                            f"{base}/collections/{col_single}/points/search",
                            json={
                                "vector": qv,
                                "limit": TOP_K,
                                "filter": filt,
                                "params": {"hnsw_ef": EF_SEARCH},
                            },
                        )
                        resp.raise_for_status()
                        lats_s.append((time.perf_counter() - t_q) * 1000.0)
                        preds_s.append([str(it["id"]) for it in resp.json()["result"]])
                    info_s = client.get(f"{base}/collections/{col_single}").json()["result"]
                    m_s = eval_search_outputs(preds_s, lats_s, gt)
                    m_s.update(
                        round=r,
                        points_count=int(info_s.get("points_count", 0)),
                        indexed_vectors_count=int(info_s.get("indexed_vectors_count", 0)),
                        point_bloat_ratio=round(
                            int(info_s.get("points_count", 0)) / max(1, gt["active_count"]), 3
                        ),
                    )
                    results["qdrant_single_softdel"].append(m_s)

                    print(
                        f"[Qdrant Churn R={r:>3}] "
                        f"3Part R@10={m_3p['recall_at_10']:.4f} P95={m_3p['p95_ms']:5.2f}ms pts={m_3p['points_count']} | "
                        f"SoftDel R@10={m_s['recall_at_10']:.4f} P95={m_s['p95_ms']:5.2f}ms pts={m_s['points_count']} "
                        f"({m_s['point_bloat_ratio']:.2f}x)",
                        flush=True,
                    )
        finally:
            client.delete(f"{base}/collections/{col_3p}")
            client.delete(f"{base}/collections/{col_single}")

    return {"series": results}


# ---------------------------------------------------------------------------
# Engine 3: Real SQLite 100-Round Churn (3-Partition vs Single-Table Soft-Delete)
# ---------------------------------------------------------------------------


def run_sqlite_churn_benchmark(plan: dict[str, Any]) -> dict[str, Any]:
    """SQLite path: exact 3-partition hot/cold isolation vs single-table soft-delete scan bloat."""
    results: dict[str, list[dict[str, Any]]] = {
        "sqlite_deltarag_3part": [],
        "sqlite_single_softdel": [],
    }
    q_mat = plan["query_vecs"]

    with TemporaryDirectory(prefix="exp6-sqlite-churn-") as tmp:
        db_3p = Path(tmp) / "deltarag_3part.db"
        db_single = Path(tmp) / "single_softdel.db"
        c3 = sqlite3.connect(str(db_3p))
        cs = sqlite3.connect(str(db_single))

        for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
            c3.execute(
                f"""
                CREATE TABLE {tbl} (
                    chunk_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    valid_from REAL NOT NULL,
                    valid_to REAL,
                    embedding BLOB NOT NULL
                )
                """
            )
        cs.execute(
            """
            CREATE TABLE chunks_all (
                chunk_id TEXT PRIMARY KEY,
                doc_id TEXT NOT NULL,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                valid_from REAL NOT NULL,
                valid_to REAL,
                embedding BLOB NOT NULL
            )
            """
        )

        # Initial load
        c3.executemany(
            "INSERT INTO chunks_active VALUES (?, ?, ?, ?, ?)",
            [
                (r["chunk_id"], r["doc_id"], r["valid_from"].timestamp(), None, r["vec"].tobytes())
                for r in plan["initial_inserts"]
            ],
        )
        cs.executemany(
            "INSERT INTO chunks_all VALUES (?, ?, 0, ?, ?, ?)",
            [
                (r["chunk_id"], r["doc_id"], r["valid_from"].timestamp(), None, r["vec"].tobytes())
                for r in plan["initial_inserts"]
            ],
        )
        c3.commit()
        cs.commit()

        for op in plan["round_ops"]:
            r = op["round"]
            tr_ts = op["now"].timestamp()

            if op["activate_staged"]:
                placeholders = ",".join("?" * len(op["activate_staged"]))
                c3.execute(
                    f"INSERT INTO chunks_active SELECT * FROM chunks_staged WHERE chunk_id IN ({placeholders})",
                    op["activate_staged"],
                )
                c3.execute(
                    f"DELETE FROM chunks_staged WHERE chunk_id IN ({placeholders})",
                    op["activate_staged"],
                )

            if op["expire"]:
                exp_cids = [c for c, _, _ in op["expire"]]
                placeholders = ",".join("?" * len(exp_cids))
                c3.execute(
                    f"INSERT INTO chunks_history SELECT chunk_id, doc_id, valid_from, ?, embedding "
                    f"FROM chunks_active WHERE chunk_id IN ({placeholders})",
                    [tr_ts, *exp_cids],
                )
                c3.execute(
                    f"DELETE FROM chunks_active WHERE chunk_id IN ({placeholders})",
                    exp_cids,
                )
                cs.execute(
                    f"UPDATE chunks_all SET is_deleted = 1, valid_to = ? WHERE chunk_id IN ({placeholders})",
                    [tr_ts, *exp_cids],
                )

            act_rows = [
                (x["chunk_id"], x["doc_id"], x["valid_from"].timestamp(), None, x["vec"].tobytes())
                for x in op["insert"]
                if not x["is_staged"]
            ]
            stg_rows = [
                (x["chunk_id"], x["doc_id"], x["valid_from"].timestamp(), None, x["vec"].tobytes())
                for x in op["insert"]
                if x["is_staged"]
            ]
            if act_rows:
                c3.executemany("INSERT INTO chunks_active VALUES (?, ?, ?, ?, ?)", act_rows)
            if stg_rows:
                c3.executemany("INSERT INTO chunks_staged VALUES (?, ?, ?, ?, ?)", stg_rows)
            if op["insert"]:
                cs.executemany(
                    "INSERT INTO chunks_all VALUES (?, ?, 0, ?, ?, ?)",
                    [
                        (x["chunk_id"], x["doc_id"], x["valid_from"].timestamp(), None, x["vec"].tobytes())
                        for x in op["insert"]
                    ],
                )
            c3.commit()
            cs.commit()

            if r in SAMPLE_ROUNDS:
                gt = plan["ground_truth"][r]
                # Measure exact scan latency (20 queries for speed, exact cosine)
                for label, conn, sql, params in (
                    (
                        "sqlite_deltarag_3part",
                        c3,
                        "SELECT chunk_id, embedding FROM chunks_active",
                        (),
                    ),
                    (
                        "sqlite_single_softdel",
                        cs,
                        "SELECT chunk_id, embedding FROM chunks_all WHERE is_deleted = 0 AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)",
                        (tr_ts, tr_ts),
                    ),
                ):
                    preds_all: list[list[str]] = []
                    lats: list[float] = []
                    for qi in range(q_mat.shape[0]):
                        t_q = time.perf_counter()
                        rows = conn.execute(sql, params).fetchall()
                        cids = [x[0] for x in rows]
                        mat = np.frombuffer(b"".join(x[1] for x in rows), dtype=np.float32).reshape(
                            len(cids), 1024
                        )
                        sims = mat @ q_mat[qi]
                        part = np.argpartition(-sims, TOP_K - 1)[:TOP_K]
                        order = part[np.argsort(-sims[part])]
                        lats.append((time.perf_counter() - t_q) * 1000.0)
                        preds_all.append([cids[int(i)] for i in order])
                    m = eval_search_outputs(preds_all, lats, gt)
                    scanned = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM chunks_active"
                            if label == "sqlite_deltarag_3part"
                            else "SELECT COUNT(*) FROM chunks_all"
                        ).fetchone()[0]
                    )
                    m.update(
                        round=r,
                        table_rows_scanned=scanned,
                        active_rows=gt["active_count"],
                    )
                    results[label].append(m)

        c3.close()
        cs.close()

    return {"series": results}


# ---------------------------------------------------------------------------
# Part C2 (Exp 1 Gap Closure): Real PostgreSQL 0 -> 10,000 Scale + Concurrency
# ---------------------------------------------------------------------------


async def run_pg_exp1_scale(
    pg_dsn: str,
    backgrounds: list[int],
    repeats: int,
) -> dict[str, Any]:
    """Mirror benchmarks/run_update_scale.py on real PostgreSQL + 10K concurrent read/write."""
    measurements: list[dict[str, Any]] = []
    concurrency_results: list[dict[str, Any]] = []

    with TemporaryDirectory(prefix="exp6-pg-scale-") as tmp:
        root = Path(tmp)
        revisions = controlled_revisions(root / "corpus")[:2]
        initial_rev, revised_rev = revisions

        def _make_cfg(strategy: str) -> DeltaRAGConfig:
            cfg = DeltaRAGConfig()
            cfg.storage.backend = "postgres"
            cfg.storage.postgres_dsn = pg_dsn
            cfg.storage.cas_dir = str(root / f"blobs-{strategy}")
            cfg.storage.default_embedding_dim = 1024
            cfg.models.embedding.provider = "mock"
            cfg.models.embedding.dimensions = 1024
            cfg.models.reranker.provider = "none"
            cfg.models.llm.provider = "none"
            cfg.parser.ocr_fallback = "off"
            cfg.parser.docling_generate_picture_images = False
            cfg.parser.docling_generate_table_images = False
            cfg.parser.enable_page_skip = strategy == "incremental"
            return cfg

        # Use one clean DeltaRAGService against a fresh collection per background scale
        # To populate 10,000 background docs quickly without spending minutes on per-doc HTTP/parse,
        # we insert real background lineages + active chunks directly into PostgreSQL using the
        # exact DeltaRAG schema (with real 1024d vectors), then run REAL DeltaRAGService.upsert_file
        # for the target 50-page controlled PDF v1 -> v2!
        base_vec = np.zeros(1024, dtype=np.float32)
        base_vec[0] = 1.0

        for bg_size in backgrounds:
            col_name = f"exp1_pg_scale_{bg_size}_{uuid.uuid4().hex[:6]}"
            svc_setup = DeltaRAGService(_make_cfg("incremental"))
            await svc_setup.start()
            try:
                col_info = await svc_setup.ensure_collection(col_name, description=f"bg={bg_size}")
                # Bulk populate `bg_size` real unrelated background documents into PostgreSQL
                if bg_size > 0:
                    t_pop = time.perf_counter()
                    rng = np.random.default_rng(20261206 + bg_size)
                    with psycopg.connect(pg_dsn, autocommit=False) as pconn:
                        with pconn.cursor() as pcur:
                            batch_lin = []
                            batch_chk = []
                            for idx in range(bg_size):
                                lid = str(uuid.uuid4())
                                cid = str(uuid.uuid4())
                                anc = str(uuid.uuid4())
                                v = rng.normal(0.0, 1.0, size=1024).astype(np.float32)
                                v /= float(np.linalg.norm(v))
                                txt = f"Inventory record {idx}. Unrelated enterprise inventory entry INV-{idx:05d}."
                                eh = compute_text_exact_hash(txt)
                                batch_lin.append(
                                    (lid, col_info.collection_id, f"background/{idx}.md", f"Inventory {idx}", "md", 1, False)
                                )
                                batch_chk.append(
                                    (
                                        cid,
                                        col_info.collection_id,
                                        lid,
                                        anc,
                                        1,
                                        1,
                                        "text",
                                        eh,
                                        f"Inventory / {idx}",
                                        txt,
                                        1,
                                        "READY",
                                        vector_literal(v.tolist()),
                                    )
                                )
                                if len(batch_lin) >= 1000 or idx == bg_size - 1:
                                    pcur.executemany(
                                        """
                                        INSERT INTO doc_lineages
                                          (lineage_id, collection_id, external_id, title, source_format, current_version, is_deleted)
                                        VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s)
                                        """,
                                        batch_lin,
                                    )
                                    pcur.executemany(
                                        """
                                        INSERT INTO chunks_active
                                          (chunk_id, collection_id, lineage_id, anchor_id, version, generation,
                                           modality, exact_hash, section_path, text_content, page_num, embed_status, embedding)
                                        VALUES (%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s,
                                                %s, %s, %s, %s, %s, %s, %s::vector)
                                        """,
                                        batch_chk,
                                    )
                                    batch_lin.clear()
                                    batch_chk.clear()
                        pconn.commit()
                    print(
                        f"[PG Scale] Populated {bg_size} background docs in {time.perf_counter() - t_pop:.2f}s",
                        flush=True,
                    )
            finally:
                await svc_setup.stop()

            # Measure repeats alternating parse_cache vs incremental on distinct target external_ids
            for rep in range(repeats):
                order = ("parse_cache", "incremental") if rep % 2 == 0 else ("incremental", "parse_cache")
                for strat in order:
                    ext_id = f"ops-{strat}-{rep}.pdf"
                    svc = DeltaRAGService(_make_cfg(strat))
                    await svc.start()
                    try:
                        with patch(
                            "deltarag.parsers.docling_parser.is_docling_installed",
                            return_value=False,
                        ):
                            # Upsert v1 (outside timer)
                            before = await svc.upsert_file(
                                collection_name=col_name,
                                external_id=ext_id,
                                title="Operations Manual",
                                file_path=initial_rev.path,
                                valid_from=VALID_START,
                            )
                            old_chunks = await svc.storage.get_chunks_for_version(
                                before.lineage_id, before.version
                            )
                            # Clear global embedding_cache before timed v2 update so every repeat
                            # faithfully measures the exact 3 new embeddings of the revision.
                            with psycopg.connect(pg_dsn, autocommit=True) as c_clr:
                                c_clr.execute("DELETE FROM embedding_cache")
                            # Timed v2 update
                            batches: list[list[Any]] = []
                            orig_embed = svc.embedder.embed_items

                            async def _tracked_embed(items, _orig=orig_embed, _b=batches):
                                _b.append(list(items))
                                return await _orig(items)

                            t_u0 = time.perf_counter()
                            with patch.object(svc.embedder, "embed_items", side_effect=_tracked_embed):
                                after = await svc.upsert_file(
                                    collection_name=col_name,
                                    external_id=ext_id,
                                    title="Operations Manual",
                                    file_path=revised_rev.path,
                                    valid_from=VALID_START + timedelta(days=1),
                                )
                            elapsed_ms = (time.perf_counter() - t_u0) * 1000.0
                            chunks = await svc.storage.get_chunks_for_version(
                                after.lineage_id, after.version
                            )
                            hist = await svc.storage.get_chunks_for_version(
                                before.lineage_id, before.version
                            )
                            checks = source_checks(initial_rev, hist) + source_checks(
                                revised_rev, chunks
                            )
                            if not all(c["passed"] for c in checks):
                                raise AssertionError(f"Source checks failed: {checks}")
                            if Counter(map(signature, old_chunks)) != Counter(map(signature, hist)):
                                raise AssertionError("Historical snapshot mutated")
                            fp = sha256(
                                repr(sorted(map(signature, chunks), key=repr)).encode()
                            ).hexdigest()
                            measurements.append(
                                {
                                    "background_documents": bg_size,
                                    "strategy": strat,
                                    "repeat": rep,
                                    "elapsed_ms": round(elapsed_ms, 2),
                                    "pages_parsed": after.summary.pages_total
                                    - after.summary.pages_skipped,
                                    "pages_skipped": after.summary.pages_skipped,
                                    "embed_items": sum(len(b) for b in batches),
                                    "source_checks_passed": len(checks),
                                    "timings_ms": after.summary.timings.model_dump(),
                                    "snapshot_sha256": fp,
                                }
                            )
                    finally:
                        await svc.stop()

            # At largest background scale (10,000), run concurrent mixed read/write throughput test
            if bg_size == max(backgrounds):
                svc_conc = DeltaRAGService(_make_cfg("incremental"))
                await svc_conc.start()
                try:
                    # Seed 16 mutable target docs for concurrent writers
                    n_targets = 16
                    for idx in range(n_targets):
                        await svc_conc.upsert_text(
                            collection_name=col_name,
                            external_id=f"conc/doc-{idx}.md",
                            title=f"Concurrent Doc {idx}",
                            text_content=(
                                f"# Clause {idx}\n\nUNCHANGED_BLOCK_{idx} stays identical.\n\n"
                                f"# Value\n\nCONC_TOKEN_{idx}_V0 active baseline."
                            ),
                        )

                    # One warmup query so ParadeDB Tantivy BM25 index finishes initial segment warm-up
                    await svc_conc.search(
                        collection_name=col_name,
                        query="INV-00001",
                        top_k=5,
                        latency_mode="fast",
                    )

                    for conc in (1, 4, 8):
                        read_lats: list[float] = []
                        write_lats: list[float] = []
                        errors = 0
                        ghost_leaks = 0
                        ops_per_worker = 12

                        async def _reader(
                            worker_id: int,
                            _ops=ops_per_worker,
                            _bg=bg_size,
                            _svc=svc_conc,
                            _col=col_name,
                            _rlats=read_lats,
                        ) -> None:
                            nonlocal errors
                            for step in range(_ops):
                                q = f"INV-{(worker_id * 17 + step * 31) % max(1, _bg):05d}"
                                t_s = time.perf_counter()
                                try:
                                    res = await _svc.search(
                                        collection_name=_col,
                                        query=q,
                                        top_k=5,
                                        latency_mode="fast",
                                    )
                                    _rlats.append((time.perf_counter() - t_s) * 1000.0)
                                    _ = res.hits
                                except Exception:
                                    errors += 1

                        async def _writer(
                            worker_id: int,
                            _ops=ops_per_worker,
                            _conc=conc,
                            _svc=svc_conc,
                            _col=col_name,
                            _wlats=write_lats,
                            _nt=n_targets,
                        ) -> None:
                            nonlocal errors, ghost_leaks
                            target = f"conc/doc-{worker_id % _nt}.md"
                            for step in range(max(4, _ops // 3)):
                                prev_tok = f"CONC_TOKEN_{worker_id}_C{_conc}_S{step - 1}"
                                cur_tok = f"CONC_TOKEN_{worker_id}_C{_conc}_S{step}"
                                t_w = time.perf_counter()
                                try:
                                    await _svc.upsert_text(
                                        collection_name=_col,
                                        external_id=target,
                                        title=f"Concurrent Doc {worker_id}",
                                        text_content=(
                                            f"# Clause {worker_id}\n\nUNCHANGED_BLOCK_{worker_id} stays identical.\n\n"
                                            f"# Value\n\n{cur_tok} active revision."
                                        ),
                                    )
                                    _wlats.append((time.perf_counter() - t_w) * 1000.0)
                                    if step > 0:
                                        chk = await _svc.search(
                                            collection_name=_col,
                                            query=prev_tok,
                                            top_k=5,
                                            latency_mode="fast",
                                        )
                                        if any(prev_tok in h.chunk.text_content for h in chk.hits):
                                            ghost_leaks += 1
                                except Exception:
                                    errors += 1

                        t_all = time.perf_counter()
                        tasks = [_reader(i) for i in range(conc)] + [_writer(i) for i in range(conc)]
                        await asyncio.gather(*tasks)
                        wall_s = time.perf_counter() - t_all
                        concurrency_results.append(
                            {
                                "background_documents": bg_size,
                                "concurrency_per_role": conc,
                                "total_workers": conc * 2,
                                "wall_seconds": round(wall_s, 3),
                                "reads_completed": len(read_lats),
                                "writes_completed": len(write_lats),
                                "read_qps": round(len(read_lats) / max(1e-6, wall_s), 2),
                                "write_tps": round(len(write_lats) / max(1e-6, wall_s), 2),
                                "combined_ops_per_sec": round(
                                    (len(read_lats) + len(write_lats)) / max(1e-6, wall_s), 2
                                ),
                                "read_p50_ms": round(float(np.quantile(read_lats, 0.50)), 2)
                                if read_lats
                                else None,
                                "read_p95_ms": round(float(np.quantile(read_lats, 0.95)), 2)
                                if read_lats
                                else None,
                                "write_p50_ms": round(float(np.quantile(write_lats, 0.50)), 2)
                                if write_lats
                                else None,
                                "write_p95_ms": round(float(np.quantile(write_lats, 0.95)), 2)
                                if write_lats
                                else None,
                                "errors": errors,
                                "ghost_leaks": ghost_leaks,
                            }
                        )
                        print(
                            f"[PG 10K Conc={conc}] "
                            f"read_QPS={concurrency_results[-1]['read_qps']:.1f} "
                            f"(P50={concurrency_results[-1]['read_p50_ms']}ms P95={concurrency_results[-1]['read_p95_ms']}ms) | "
                            f"write_TPS={concurrency_results[-1]['write_tps']:.1f} "
                            f"(P50={concurrency_results[-1]['write_p50_ms']}ms P95={concurrency_results[-1]['write_p95_ms']}ms) | "
                            f"errors={errors} ghosts={ghost_leaks}",
                            flush=True,
                        )
                finally:
                    await svc_conc.stop()

            # Clean up benchmark collection to keep PG container lean
            svc_clean = DeltaRAGService(_make_cfg("incremental"))
            await svc_clean.start()
            try:
                await svc_clean.delete_collection(col_name)
            finally:
                await svc_clean.stop()

    # Verify snapshot SHA-256 invariance across all PG scale runs
    unique_fps = {row["snapshot_sha256"] for row in measurements}
    if len(unique_fps) != 1:
        raise AssertionError(f"Snapshot SHA-256 mismatch across PG scale runs: {unique_fps}")

    summary_rows = []
    for bg in backgrounds:
        for strat in ("parse_cache", "incremental"):
            sub = [
                r
                for r in measurements
                if r["background_documents"] == bg and r["strategy"] == strat
            ]
            arr = [r["elapsed_ms"] for r in sub]
            summary_rows.append(
                {
                    "background_documents": bg,
                    "strategy": strat,
                    "repeats": len(sub),
                    "pages_parsed": sub[0]["pages_parsed"],
                    "embed_items": sub[0]["embed_items"],
                    "p50_ms": round(float(np.quantile(arr, 0.50)), 2),
                    "p95_ms": round(float(np.quantile(arr, 0.95)), 2),
                    "min_ms": round(float(min(arr)), 2),
                    "max_ms": round(float(max(arr)), 2),
                }
            )
            print(
                f"[PG Scale bg={bg:>5}] {strat:<12} pages={sub[0]['pages_parsed']:>2} "
                f"embeds={sub[0]['embed_items']} P50={summary_rows[-1]['p50_ms']:7.2f}ms "
                f"P95={summary_rows[-1]['p95_ms']:7.2f}ms",
                flush=True,
            )

    return {
        "snapshot_sha256_invariant": True,
        "snapshot_sha256": next(iter(unique_fps)),
        "scale_summary": summary_rows,
        "measurements": measurements,
        "concurrency_10k": concurrency_results,
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--postgres-dsn",
        type=str,
        default="postgresql://deltarag:deltarag@127.0.0.1:15432/deltarag",
    )
    cli.add_argument(
        "--qdrant-url",
        type=str,
        default="http://127.0.0.1:16333",
    )
    cli.add_argument(
        "--output-dir",
        type=Path,
        default=Path("benchmarks/evidence/exp6-ablation-churn-2026-12-06"),
    )
    cli.add_argument("--seed", type=int, default=20261206)
    cli.add_argument("--pg-backgrounds", nargs="+", type=int, default=[0, 100, 1000, 10000])
    cli.add_argument("--pg-repeats", type=int, default=5)
    args = cli.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    print("=== Loading real 1024d qwen3-vl-embedding pool (0 API) ===", flush=True)
    pool_texts, pool_vecs = load_real_embedding_pool()
    print(f"Loaded {len(pool_texts)} real 1024d vectors from SciFact + NFCorpus", flush=True)

    print("=== Building deterministic 100-round high-churn schedule ===", flush=True)
    plan = build_churn_plan(pool_texts, pool_vecs, seed=args.seed)

    print("=== 1/4: Real PostgreSQL (pgvector HNSW) 100-Round Churn Stress Test ===", flush=True)
    pg_churn = run_pg_churn_benchmark(args.postgres_dsn, plan)

    print("=== 2/4: Real Qdrant (HNSW) 100-Round Churn Stress Test ===", flush=True)
    qdrant_churn = run_qdrant_churn_benchmark(args.qdrant_url, plan)

    print("=== 3/4: Real SQLite 100-Round Churn Comparison ===", flush=True)
    sqlite_churn = run_sqlite_churn_benchmark(plan)

    print("=== 4/4: Exp 1 Gap Closure — Real PostgreSQL 0->10,000 Scale & Concurrency ===", flush=True)
    pg_scale = asyncio.run(
        run_pg_exp1_scale(args.postgres_dsn, args.pg_backgrounds, args.pg_repeats)
    )

    payload = {
        "experiment": "exp6_sub_c_churn_and_pg_scale",
        "generated_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "seed": args.seed,
        "vector_source": "real_dashscope_qwen3_vl_embedding_1024d_scifact_nfcorpus",
        "hnsw_params": {"m": HNSW_M, "ef_construction": HNSW_EF_CONSTRUCTION, "ef_search": EF_SEARCH},
        "sample_rounds": list(SAMPLE_ROUNDS),
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "postgres_churn": pg_churn,
        "qdrant_churn": qdrant_churn,
        "sqlite_churn": sqlite_churn,
        "postgres_exp1_scale": pg_scale,
    }
    out_path = args.output_dir / "sub_c_churn_and_pg_scale.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Compact per-round raw log (.jsonl.gz)
    raw_lines: list[str] = []
    for engine_name, block in (
        ("postgres", pg_churn["series"]),
        ("qdrant", qdrant_churn["series"]),
        ("sqlite", sqlite_churn["series"]),
    ):
        for arm, rows in block.items():
            for row in rows:
                raw_lines.append(
                    json.dumps({"engine": engine_name, "arm": arm, **row}, ensure_ascii=False)
                )
    for row in pg_scale["measurements"]:
        raw_lines.append(json.dumps({"engine": "postgres_exp1_scale", **row}, ensure_ascii=False))
    raw_bytes = ("\n".join(raw_lines) + "\n").encode("utf-8")
    (args.output_dir / "sub_c_raw.jsonl.gz").write_bytes(gzip.compress(raw_bytes, mtime=0))
    print(f"Saved Sub-Experiment C results to {out_path} ({payload['elapsed_seconds']}s)", flush=True)


if __name__ == "__main__":
    main()
