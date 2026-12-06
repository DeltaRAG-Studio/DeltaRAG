"""Industry-standard retrieval evaluation over built-in datasets.

The harness follows the BEIR protocol: documents are indexed, each query is run through
the same retrieval path the product uses, and nDCG@k / MRR@k / Recall@k are computed from
graded qrels. Per-query traces are kept so the Studio page can visualise how a retrieval
actually resolved (which channels fired, what came back, and what was expected).

Comparison against public numbers is only offered for datasets that ship official qrels
*and* when the run used the full corpus. A sampled subset is explicitly not comparable.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import time
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from deltarag.engine.benchmark_datasets import (
    CORE_BASELINES,
    CORE_FINGERPRINT,
    PUBLISHED_BASELINES,
    list_datasets,
    load_dataset,
)
from deltarag.engine.benchmark_inputs import BenchmarkQuery, CustomBenchmarkDataset
from deltarag.engine.benchmark_metrics import (
    dataset_fingerprint,
    mrr_at_k,
    ndcg_at_k,
    percentile,
    recall_at_k,
)
from deltarag.engine.model_usage import model_usage_scope

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService
    from deltarag.models import CollectionInfo

logger = logging.getLogger(__name__)
BENCHMARK_TENANT = "__benchmark__"

class BenchmarkRunner:
    """Runs one benchmark at a time against a scratch or authorized collection."""

    def __init__(self, service: DeltaRAGService) -> None:
        self.service = service
        self._runs: dict[str, dict[str, Any]] = {}
        self._task: asyncio.Task[None] | None = None

    def get(self, run_id: str, tenant_id: str, user_id: str) -> dict[str, Any] | None:
        run = self._runs.get(run_id)
        if not run or run["tenant_id"] != tenant_id:
            return None
        if run["dataset"] in {"custom", "knowledge_base"} and run["user_id"] != user_id:
            return None
        return run

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def recent(self, tenant_id: str, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        runs = sorted(
            (run for run_id in self._runs if (run := self.get(run_id, tenant_id, user_id)) is not None),
            key=lambda run: run["created_at"], reverse=True,
        )
        return [{**self._public(run), "result": None} for run in runs[:limit]]

    @staticmethod
    def public_view(run: dict[str, Any]) -> dict[str, Any]:
        """Serialisable view of a run for API responses."""
        return BenchmarkRunner._public(run)

    @staticmethod
    def _public(run: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": run["run_id"],
            "dataset": run["dataset"],
            "collection": run.get("collection"),
            "mode": run["mode"],
            "status": run["status"],
            "progress": run["progress"],
            "created_at": run["created_at"],
            "finished_at": run.get("finished_at"),
            "error": run.get("error", ""),
            "result": run.get("result"),
        }

    async def start(
        self,
        *,
        dataset: str,
        mode: str = "sample",
        top_k: int = 10,
        tenant_id: str = "default",
        user_id: str = "",
        custom_dataset: CustomBenchmarkDataset | None = None,
        collection: str | None = None,
        queries: list[BenchmarkQuery] | None = None,
        latency_mode: str = "accurate",
        fusion_mode: str = "rrf",
    ) -> dict[str, Any]:
        if self._task and not self._task.done():
            raise RuntimeError("A benchmark run is already in progress. Wait for it to finish.")
        existing = None
        if dataset == "knowledge_base":
            if not collection or not queries:
                raise ValueError("A knowledge-base benchmark requires a collection and labeled queries.")
            existing = await self.service.storage.get_collection(collection)
            if existing is None or existing.tenant_id != tenant_id:
                raise ValueError("The selected knowledge base is not in this workspace.")
            if self._task and not self._task.done():
                raise RuntimeError("A benchmark run is already in progress. Wait for it to finish.")
        elif collection is not None or queries is not None:
            raise ValueError("Set dataset to knowledge_base to evaluate an existing collection.")
        available = {item["id"] for item in list_datasets() if item["available"]}
        if dataset == "custom" and custom_dataset is None:
            raise ValueError("A custom dataset requires documents and relevance judgments.")
        if dataset != "custom" and custom_dataset is not None:
            raise ValueError("Set dataset to custom to evaluate uploaded data.")
        if dataset not in {"custom", "knowledge_base"} and dataset not in available:
            raise ValueError(f"Dataset '{dataset}' is unknown or unavailable on this server.")
        if not 10 <= top_k <= 50:
            raise ValueError("top_k must be between 10 and 50 for metrics at rank 10.")
        run_id = uuid.uuid4().hex
        run: dict[str, Any] = {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "dataset": dataset,
            "collection": collection,
            "mode": mode,
            "status": "queued",
            "progress": {"phase": "queued", "done": 0, "total": 0},
            "created_at": datetime.now(UTC).isoformat(),
            "result": None,
            "top_k": top_k,
            "latency_mode": latency_mode,
            "fusion_mode": fusion_mode,
        }
        if len(self._runs) >= 64:
            del self._runs[next(iter(self._runs))]
        self._runs[run_id] = run
        self._task = asyncio.create_task(self._execute(run, custom_dataset, existing, queries))
        return self._public(run)

    async def _execute(
        self, run: dict[str, Any], custom_dataset: CustomBenchmarkDataset | None,
        existing: CollectionInfo | None, queries: list[BenchmarkQuery] | None,
    ) -> None:
        # Scratch data never joins a user's searchable workspace.
        with model_usage_scope(
            self.service.usage, run["tenant_id"], run["collection"] or "",
            user_id=run["user_id"], benchmark=True,
        ):
            await self._evaluate(run, custom_dataset, existing, queries)

    async def _evaluate(
        self, run: dict[str, Any], custom_dataset: CustomBenchmarkDataset | None,
        existing: CollectionInfo | None, judgments: list[BenchmarkQuery] | None,
    ) -> None:
        run["status"] = "running"
        started = time.perf_counter()
        collection = f"__bench_{run['run_id']}"
        try:
            if existing is not None:
                docs = await self.service.storage.list_lineages(existing.collection_id, include_deleted=False)
                ids = {doc.external_id for doc in docs}
                queries = [query.model_dump() for query in judgments or []]
                if any(set(item["qrels"]) - ids or not any(item["qrels"].values()) for item in queries):
                    run["error"] = (
                        "Each query needs a positive relevance judgment. "
                        "Use only active document IDs from the selected knowledge base."
                    )
                    return
            elif custom_dataset is not None:
                docs = [doc.model_dump() for doc in custom_dataset.documents]
                queries = [query.model_dump() for query in custom_dataset.queries]
            else:
                docs, queries = await asyncio.to_thread(load_dataset, run["dataset"], run["mode"])
            if existing is None:
                run["progress"] = {"phase": "indexing", "done": 0, "total": len(docs)}
                indexed = await self.service.ensure_collection(
                    collection, description=f"Benchmark run {run['run_id']}", tenant_id=BENCHMARK_TENANT
                )
                for idx, doc in enumerate(docs, start=1):
                    await self.service.upsert_text(
                        collection_name=collection,
                        external_id=doc["external_id"],
                        title=doc["title"],
                        text_content=doc["content"],
                        source_format="md",
                    )
                    run["progress"] = {"phase": "indexing", "done": idx, "total": len(docs)}

            engine = self.service.retrieval_for_collection(existing if existing is not None else indexed)
            rerank_enabled = run["latency_mode"] == "accurate" and engine.reranker.provider_name != "none"
            degraded_queries = 0
            run["progress"] = {"phase": "querying", "done": 0, "total": len(queries)}
            per_query: list[dict[str, Any]] = []
            ndcgs: list[float] = []
            mrrs: list[float] = []
            recalls_5: list[float] = []
            recalls_10: list[float] = []
            latencies: list[float] = []
            for idx, item in enumerate(queries, start=1):
                t0 = time.perf_counter()
                options = {
                    "query": item["query"], "top_k": 50,
                    "latency_mode": run["latency_mode"], "fusion_mode": run["fusion_mode"],
                }
                if existing is not None:
                    res = await engine.search(collection=existing, **options)
                else:
                    res = await self.service.search(collection_name=collection, **options)
                if res.result_status in {"degraded_empty", "not_ready"} or any(
                    item.severity == "warning" for item in res.degradations
                ):
                    degraded_queries += 1
                elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                unique_hits = {}
                for hit in res.hits:
                    unique_hits.setdefault(hit.chunk.external_id, hit)
                ranked = list(unique_hits)[:run["top_k"]]
                qrels = item["qrels"]
                ndcgs.append(ndcg_at_k(ranked, qrels, 10))
                mrrs.append(mrr_at_k(ranked, qrels, 10))
                recalls_5.append(recall_at_k(ranked, qrels, 5))
                recalls_10.append(recall_at_k(ranked, qrels, 10))
                latencies.append(elapsed)
                per_query.append(
                    {
                        "query": item["query"],
                        "expected": sorted(
                            {doc for doc, rel in qrels.items() if rel > 0}
                        ),
                        "retrieved": ranked,
                        "ndcg@10": round(ndcgs[-1], 4),
                        "mrr@10": round(mrrs[-1], 4),
                        "recall@5": round(recalls_5[-1], 4),
                        "latency_ms": elapsed,
                        "channels": res.channels.model_dump(),
                        "degradations": [d.model_dump() for d in res.degradations],
                        "hits": [
                            {
                                "external_id": hit.chunk.external_id,
                                "title": hit.chunk.doc_title,
                                "version": hit.chunk.version,
                                "section": hit.chunk.section_path,
                                "score": round(hit.final_score, 6),
                                "vector": hit.vector_score,
                                "lexical": hit.bm25_score,
                                "rerank": hit.rerank_score,
                                "tree_prior": hit.tree_prior_score,
                                "modality": hit.chunk.modality,
                            }
                            for hit in (unique_hits[doc_id] for doc_id in ranked)
                        ],
                    }
                )
                run["progress"] = {"phase": "querying", "done": idx, "total": len(queries)}

            metrics = {
                "ndcg@10": round(statistics.fmean(ndcgs), 4) if ndcgs else 0.0,
                "mrr@10": round(statistics.fmean(mrrs), 4) if mrrs else 0.0,
                "recall@5": round(statistics.fmean(recalls_5), 4) if recalls_5 else 0.0,
                "recall@10": round(statistics.fmean(recalls_10), 4) if recalls_10 else 0.0,
                "p50_latency_ms": percentile(latencies, 50),
                "p95_latency_ms": percentile(latencies, 95),
            }
            baselines = PUBLISHED_BASELINES.get(run["dataset"], [])
            if run["dataset"] == "deltarag_core" and dataset_fingerprint(docs, queries) == CORE_FINGERPRINT:
                baselines = CORE_BASELINES
            comparison_note = ""
            comparison_blocker = None
            if not baselines:
                comparison_note = "This dataset has no baseline for comparison."
            elif run["mode"] != "full":
                comparison_note = "Comparison is available for full runs."
            elif run["dataset"] in PUBLISHED_BASELINES:
                if degraded_queries:
                    comparison_blocker = "degraded"
                    comparison_note = "Published comparisons require a run without retrieval degradation."
                elif engine.embedder.provider_name == "mock" or (
                    rerank_enabled and engine.reranker.provider_name == "mock"
                ):
                    comparison_blocker = "mock"
                    comparison_note = "Published comparisons require real retrieval models."
            if comparison_note:
                baselines = []
            comparisons = []
            for baseline in baselines:
                metric = str(baseline["metric"])
                if metric in metrics:
                    comparisons.append(
                        {
                            **baseline,
                            "delta": round(metrics[metric] - float(baseline["value"]), 4),
                        }
                    )
            run["result"] = {
                "dataset": run["dataset"],
                "mode": run["mode"],
                "documents": len(docs),
                "queries": len(queries),
                "metrics": metrics,
                "per_query": per_query,
                "comparisons": comparisons,
                "comparable": bool(comparisons),
                "comparison_note": comparison_note,
                "comparison_blocker": comparison_blocker,
                "degraded_queries": degraded_queries,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "retrieval_config": {
                    "top_k": run["top_k"],
                    "chunk_candidates": 50,
                    "latency_mode": run["latency_mode"],
                    "fusion_mode": run["fusion_mode"],
                    "embedding_model": engine.embedder.model_name,
                    "embedding_provider": engine.embedder.provider_name,
                    "rerank_enabled": rerank_enabled,
                    "reranker_provider": engine.reranker.provider_name,
                    "reranker": engine.reranker.model_name,
                },
            }

        except Exception:  # reported to the caller
            logger.exception("Benchmark %s failed", run["run_id"])
            run["error"] = "Benchmark execution failed. See the server log for details."
        finally:
            if existing is None:
                try:
                    await self.service.delete_collection(collection)
                except Exception as exc:  # scratch cleanup must not mask the result
                    logger.warning("Failed to drop benchmark collection %s: %s", collection, exc)
            run["finished_at"] = datetime.now(UTC).isoformat()
            if run["result"] is not None:
                run["status"] = "completed"
                run["progress"] = {"phase": "completed", "done": len(queries), "total": len(queries)}
            else:
                run["status"] = "failed"
