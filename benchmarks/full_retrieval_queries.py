"""Evaluate paired retrieval arms against the same index and PoTAS candidates."""

import asyncio
import json
import time
from datetime import UTC, datetime

import httpx
from run_benchmarks import dedupe_doc_ids

from deltarag.engine.model_usage import measure_model_call, model_usage_scope
from deltarag.providers.base import ModalInput

TOP_K = 10


async def evaluate_query(svc, collection, query, qrels, visual):
    start = time.perf_counter()
    now = datetime.now(UTC)
    engine = svc.retrieval_for_collection(collection)
    modal_query = ModalInput(text=query)
    arms = {}
    degradations = []

    async def finalize(mode, ranked):
        start_final = time.perf_counter()
        pairs, model_ms = await engine._rerank_and_finalize(
            ranked=[row.copy() for row in ranked],
            modal_query=modal_query,
            temporal_mode="latest",
            latency_mode=mode,
            top_k=TOP_K,
            degradations=degradations,
        )
        hits = [hit for _, hit in pairs]
        if degradations or (
            mode == "accurate"
            and (
                len(hits) != min(TOP_K, len(ranked))
                or any(hit.rerank_score is None for hit in hits)
            )
        ):
            raise RuntimeError(f"Query ranking incomplete ({mode}): {degradations}")
        return dedupe_doc_ids(hits), (time.perf_counter() - start_final) * 1000, model_ms

    with model_usage_scope(svc.usage, collection.tenant_id, collection.name):
        started_embed = time.perf_counter()
        qvec = await measure_model_call(
            engine.embedder.embed_query(modal_query), engine.embedder, "search.embed", [modal_query]
        )
        embed_ms = round((time.perf_counter() - started_embed) * 1000, 2)
        if len(qvec) != collection.embedding_dim:
            raise RuntimeError("Unexpected query embedding dimension")

        async def recall(fusion):
            ranked, tree_ms, recall_ms = await engine._recall_and_fuse_collection(
                collection=collection,
                query=query,
                q_vec=qvec,
                temporal_mode="latest",
                fusion_mode=fusion,
                tree_boost_enabled=False,
                at_time=None,
                at_tx_time=None,
                top_k=TOP_K,
                lineage_ids=None,
                now=now,
                skip_staged_activation=True,
                degradations=degradations,
            )
            return ranked, embed_ms + tree_ms + recall_ms

        if not visual:
            t0 = time.perf_counter()
            bm25 = await svc.storage.bm25_search_active(collection.collection_id, query, TOP_K)
            arms["bm25"] = {
                "ranking": dedupe_doc_ids(bm25),
                "ms": round((time.perf_counter() - t0) * 1000, 2),
            }
            t0 = time.perf_counter()
            dense = await svc.storage.vector_search_active(
                collection.collection_id,
                qvec,
                TOP_K,
                modality="text",
            )
            arms["dense"] = {
                "ranking": dedupe_doc_ids(dense),
                "ms": round(embed_ms + (time.perf_counter() - t0) * 1000, 2),
            }
            rrf, shared_ms = await recall("rrf")
            ranking, final_ms, _ = await finalize("fast", rrf)
            arms["rrf"] = {"ranking": ranking, "ms": round(shared_ms + final_ms, 2)}

        potas, shared_ms = await recall("potas")
        if not potas:
            raise RuntimeError("PoTAS returned no candidates despite the full dense index")
        rerank_pool = engine._reserve_visual_candidates(potas, max(TOP_K, engine.rerank_candidates))
        for arm, mode in (("potas", "fast"), ("potas_rerank", "accurate")):
            ranking, final_ms, rerank_ms = await finalize(mode, potas)
            arms[arm] = {"ranking": ranking, "ms": round(shared_ms + final_ms, 2)}
            if mode == "accurate":
                arms[arm]["rerank_ms"] = rerank_ms
    return {
        "qrels": qrels,
        "arms": arms,
        "shared_potas_candidates": [row["chunk"].external_id for row in rerank_pool],
        "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
    }


async def run_queries(svc, collection, queries, qrels, visual, args):
    path = args.output / "per_query.jsonl"
    old_ids = (
        [json.loads(line)["query_id"] for line in path.read_text().splitlines()]
        if path.exists()
        else []
    )
    if len(set(old_ids)) != len(old_ids) or not set(old_ids) <= queries.keys():
        raise ValueError("Invalid per-query checkpoint")
    done = set(old_ids)
    pending = [key for key in queries if key not in done]
    completed = len(old_ids)
    print(f"[{args.dataset}] evaluating {len(pending):,} remaining queries", flush=True)
    with path.open("a", encoding="utf-8", buffering=1) as out:
        work = iter(pending)

        async def evaluate():
            nonlocal completed
            for key in work:
                try:
                    result = await evaluate_query(svc, collection, queries[key], qrels[key], visual)
                except httpx.HTTPStatusError as exc:
                    try:
                        code = exc.response.json().get("code")
                    except (ValueError, AttributeError):
                        code = None
                    status = exc.response.status_code
                    raise RuntimeError(
                        f"{key}: model endpoint HTTP {status} ({code or 'no code'})"
                    ) from exc
                except RuntimeError as exc:
                    raise RuntimeError(f"{key}: {exc}") from exc
                out.write(json.dumps({"query_id": key, **result}, separators=(",", ":")) + "\n")
                completed += 1
                if completed % 50 == 0 or completed == len(queries):
                    print(f"[{args.dataset}] evaluated {completed:,}/{len(queries):,}", flush=True)

        async with asyncio.TaskGroup() as group:
            for _ in range(min(args.parallel, len(pending))):
                group.create_task(evaluate())
