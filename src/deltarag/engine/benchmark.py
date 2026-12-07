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
from deltarag.engine.benchmark_research import is_recorded_study
from deltarag.engine.model_usage import model_usage_scope
from deltarag.storage.tenant_context import tenant_scope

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
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._task: asyncio.Task[None] | None = None

    def subscribe(
        self, run_id: str, tenant_id: str, user_id: str
    ) -> tuple[dict[str, Any], asyncio.Queue[dict[str, Any]]] | None:
        run = self.get(run_id, tenant_id, user_id)
        if run is None:
            return None
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(run_id, set()).add(queue)
        return self._public(run), queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(run_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(run_id, None)

    def _publish(self, run: dict[str, Any], event_type: str, payload: dict[str, Any]) -> None:
        subs = self._subscribers.get(run["run_id"])
        if not subs:
            return
        message = {"type": event_type, "data": payload}
        for queue in list(subs):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(message)
                except asyncio.QueueEmpty:
                    pass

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
        return [{**self._public(run), "result": None, "live": None} for run in runs[:limit]]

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
            "live": run.get("live"),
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
        if is_recorded_study(dataset):
            raise ValueError("Recorded research evidence cannot be launched as a benchmark run.")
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
        data_tenant = existing.tenant_id if existing else BENCHMARK_TENANT
        with tenant_scope(data_tenant), model_usage_scope(
            self.service.usage, run["tenant_id"], run["collection"] or "",
            user_id=run["user_id"], benchmark=True,
        ):
            await self._evaluate(run, custom_dataset, existing, queries)

    @staticmethod
    def _init_live(run: dict[str, Any]) -> dict[str, Any]:
        return {
            "stage": "queued",
            "active_item": "",
            "active_index": 0,
            "docs_total": 0,
            "docs_done": 0,
            "queries_total": 0,
            "queries_done": 0,
            "started_at": datetime.now(UTC).isoformat(),
            "elapsed_ms": 0.0,
            "indexing": {
                "skipped": False,
                "chunks_total": 0,
                "chunks_reused": 0,
                "chunks_inserted": 0,
                "avg_parse_ms": 0.0,
                "avg_diff_ms": 0.0,
                "avg_embed_ms": 0.0,
                "avg_commit_ms": 0.0,
                "recent_docs": [],
            },
            "querying": {
                "running_ndcg10": 0.0,
                "running_mrr10": 0.0,
                "running_recall5": 0.0,
                "running_recall10": 0.0,
                "avg_embed_ms": 0.0,
                "avg_tree_prior_ms": 0.0,
                "avg_recall_ms": 0.0,
                "avg_rerank_ms": 0.0,
                "avg_total_ms": 0.0,
                "channel_totals": {
                    "dense_text": 0,
                    "dense_visual": 0,
                    "lexical": 0,
                    "tree": 0,
                },
                "latest_trace": None,
                "recent_traces": [],
            },
            "retrieval_config": {
                "top_k": run["top_k"],
                "latency_mode": run["latency_mode"],
                "fusion_mode": run["fusion_mode"],
            },
            "events": [],
        }

    @staticmethod
    def _append_event(live: dict[str, Any], kind: str, message: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        evt = {
            "ts": datetime.now(UTC).isoformat(),
            "kind": kind,
            "message": message,
            "meta": meta or {},
        }
        events = live["events"]
        events.append(evt)
        if len(events) > 50:
            del events[: len(events) - 50]
        return evt

    async def _evaluate(
        self, run: dict[str, Any], custom_dataset: CustomBenchmarkDataset | None,
        existing: CollectionInfo | None, judgments: list[BenchmarkQuery] | None,
    ) -> None:
        run["status"] = "running"
        started = time.perf_counter()
        live = self._init_live(run)
        live["stage"] = "loading"
        run["live"] = live
        self._append_event(live, "stage", f"Loading dataset '{run['dataset']}' ({run['mode']})")
        self._publish(run, "snapshot", self._public(run))

        collection = f"__bench_{run['run_id']}"
        queries: list[dict[str, Any]] = []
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

            live["docs_total"] = len(docs)
            live["queries_total"] = len(queries)

            idx_parse_ms: list[float] = []
            idx_diff_ms: list[float] = []
            idx_embed_ms: list[float] = []
            idx_commit_ms: list[float] = []

            if existing is None:
                live["stage"] = "indexing"
                run["progress"] = {"phase": "indexing", "done": 0, "total": len(docs)}
                self._append_event(
                    live,
                    "stage",
                    f"Indexing {len(docs)} documents into scratch collection",
                    {"docs_total": len(docs)},
                )
                self._publish(run, "stage", {"progress": run["progress"], "live": live})
                indexed = await self.service.ensure_collection(
                    collection, description=f"Benchmark run {run['run_id']}", tenant_id=BENCHMARK_TENANT
                )
                for idx, doc in enumerate(docs, start=1):
                    doc_title = str(doc.get("title") or doc["external_id"])
                    live["active_item"] = doc_title
                    live["active_index"] = idx
                    receipt = await self.service.upsert_text(
                        collection_name=collection,
                        external_id=doc["external_id"],
                        title=doc_title,
                        text_content=doc["content"],
                        source_format="md",
                    )
                    summary = receipt.summary
                    timings = summary.timings
                    idx_parse_ms.append(float(timings.parse_ms))
                    idx_diff_ms.append(float(timings.diff_ms))
                    idx_embed_ms.append(float(timings.embed_ms))
                    idx_commit_ms.append(float(timings.commit_ms))

                    idx_stats = live["indexing"]
                    idx_stats["chunks_total"] += int(summary.total_new_units)
                    idx_stats["chunks_reused"] += int(summary.reused)
                    idx_stats["chunks_inserted"] += int(summary.inserted)
                    idx_stats["avg_parse_ms"] = round(statistics.fmean(idx_parse_ms), 2)
                    idx_stats["avg_diff_ms"] = round(statistics.fmean(idx_diff_ms), 2)
                    idx_stats["avg_embed_ms"] = round(statistics.fmean(idx_embed_ms), 2)
                    idx_stats["avg_commit_ms"] = round(statistics.fmean(idx_commit_ms), 2)

                    doc_event = {
                        "index": idx,
                        "external_id": doc["external_id"],
                        "title": doc_title,
                        "chunks": int(summary.total_new_units),
                        "reused": int(summary.reused),
                        "inserted": int(summary.inserted),
                        "reuse_ratio": round(float(summary.reuse_ratio), 4),
                        "timings": {
                            "parse_ms": round(float(timings.parse_ms), 2),
                            "diff_ms": round(float(timings.diff_ms), 2),
                            "embed_ms": round(float(timings.embed_ms), 2),
                            "commit_ms": round(float(timings.commit_ms), 2),
                            "total_ms": round(float(timings.total_ms), 2),
                        },
                    }
                    recent_docs = idx_stats["recent_docs"]
                    recent_docs.append(doc_event)
                    if len(recent_docs) > 15:
                        del recent_docs[: len(recent_docs) - 15]

                    live["docs_done"] = idx
                    live["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
                    run["progress"] = {"phase": "indexing", "done": idx, "total": len(docs)}
                    if idx <= 10 or idx % 5 == 0 or idx == len(docs):
                        self._append_event(
                            live,
                            "doc_indexed",
                            f"[{idx}/{len(docs)}] {doc_title}",
                            {
                                "chunks": doc_event["chunks"],
                                "reused": doc_event["reused"],
                                "total_ms": doc_event["timings"]["total_ms"],
                            },
                        )
                    self._publish(run, "doc_indexed", {"progress": run["progress"], "live": live})
            else:
                live["indexing"]["skipped"] = True
                live["docs_done"] = len(docs)

            engine = self.service.retrieval_for_collection(existing if existing is not None else indexed)
            rerank_enabled = run["latency_mode"] == "accurate" and engine.reranker.provider_name != "none"
            retrieval_cfg = {
                "top_k": run["top_k"],
                "chunk_candidates": 50,
                "latency_mode": run["latency_mode"],
                "fusion_mode": run["fusion_mode"],
                "embedding_model": engine.embedder.model_name,
                "embedding_provider": engine.embedder.provider_name,
                "rerank_enabled": rerank_enabled,
                "reranker_provider": engine.reranker.provider_name,
                "reranker": engine.reranker.model_name,
            }
            live["retrieval_config"] = retrieval_cfg
            live["stage"] = "querying"
            degraded_queries = 0
            run["progress"] = {"phase": "querying", "done": 0, "total": len(queries)}
            self._append_event(
                live,
                "stage",
                f"Evaluating {len(queries)} queries ({retrieval_cfg['embedding_model']} · {run['fusion_mode'].upper()})",
                {"queries_total": len(queries), "rerank_enabled": rerank_enabled},
            )
            self._publish(run, "stage", {"progress": run["progress"], "live": live})

            per_query: list[dict[str, Any]] = []
            ndcgs: list[float] = []
            mrrs: list[float] = []
            recalls_5: list[float] = []
            recalls_10: list[float] = []
            latencies: list[float] = []
            q_embed_ms: list[float] = []
            q_tree_ms: list[float] = []
            q_recall_ms: list[float] = []
            q_rerank_ms: list[float] = []
            for idx, item in enumerate(queries, start=1):
                live["active_item"] = item["query"]
                live["active_index"] = idx
                self._publish(
                    run,
                    "query_started",
                    {
                        "index": idx,
                        "total": len(queries),
                        "query": item["query"],
                        "progress": run["progress"],
                    },
                )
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
                    d.severity == "warning" for d in res.degradations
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

                timings_dump = res.timings.model_dump()
                q_embed_ms.append(float(res.timings.embed_ms))
                q_tree_ms.append(float(res.timings.tree_prior_ms))
                q_recall_ms.append(float(res.timings.recall_ms))
                q_rerank_ms.append(float(res.timings.rerank_ms))

                trace = {
                    "index": idx,
                    "query": item["query"],
                    "expected": sorted(
                        {doc for doc, rel in qrels.items() if rel > 0}
                    ),
                    "retrieved": ranked,
                    "ndcg@10": round(ndcgs[-1], 4),
                    "mrr@10": round(mrrs[-1], 4),
                    "recall@5": round(recalls_5[-1], 4),
                    "latency_ms": elapsed,
                    "timings": timings_dump,
                    "fused_candidates": len(res.hits),
                    "unique_docs": len(unique_hits),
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
                            "visual": hit.visual_score,
                            "lexical": hit.bm25_score,
                            "rrf": round(hit.rrf_score, 6),
                            "rerank": hit.rerank_score,
                            "tree_prior": hit.tree_prior_score,
                            "modality": hit.chunk.modality,
                            "snippet": (hit.chunk.text_content or "").strip()[:180],
                        }
                        for hit in (unique_hits[doc_id] for doc_id in ranked)
                    ],
                }
                per_query.append(trace)

                q_stats = live["querying"]
                q_stats["running_ndcg10"] = round(statistics.fmean(ndcgs), 4)
                q_stats["running_mrr10"] = round(statistics.fmean(mrrs), 4)
                q_stats["running_recall5"] = round(statistics.fmean(recalls_5), 4)
                q_stats["running_recall10"] = round(statistics.fmean(recalls_10), 4)
                q_stats["avg_embed_ms"] = round(statistics.fmean(q_embed_ms), 2)
                q_stats["avg_tree_prior_ms"] = round(statistics.fmean(q_tree_ms), 2)
                q_stats["avg_recall_ms"] = round(statistics.fmean(q_recall_ms), 2)
                q_stats["avg_rerank_ms"] = round(statistics.fmean(q_rerank_ms), 2)
                q_stats["avg_total_ms"] = round(statistics.fmean(latencies), 2)
                q_stats["channel_totals"]["dense_text"] += int(res.channels.dense_text)
                q_stats["channel_totals"]["dense_visual"] += int(res.channels.dense_visual)
                q_stats["channel_totals"]["lexical"] += int(res.channels.lexical)
                q_stats["channel_totals"]["tree"] += int(res.channels.tree)
                q_stats["latest_trace"] = trace
                recent_traces = q_stats["recent_traces"]
                recent_traces.append(trace)
                if len(recent_traces) > 40:
                    del recent_traces[: len(recent_traces) - 40]

                live["queries_done"] = idx
                live["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
                run["progress"] = {"phase": "querying", "done": idx, "total": len(queries)}
                self._append_event(
                    live,
                    "query_completed",
                    f"Q#{idx} · nDCG {trace['ndcg@10']:.2f} · {elapsed:.0f}ms",
                    {
                        "index": idx,
                        "ndcg10": trace["ndcg@10"],
                        "mrr10": trace["mrr@10"],
                        "latency_ms": elapsed,
                        "channels": trace["channels"],
                    },
                )
                self._publish(run, "query_completed", {"progress": run["progress"], "live": live})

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
                "retrieval_config": retrieval_cfg,
                "indexing_summary": {
                    "skipped": live["indexing"]["skipped"],
                    "chunks_total": live["indexing"]["chunks_total"],
                    "chunks_reused": live["indexing"]["chunks_reused"],
                    "chunks_inserted": live["indexing"]["chunks_inserted"],
                    "avg_parse_ms": live["indexing"]["avg_parse_ms"],
                    "avg_diff_ms": live["indexing"]["avg_diff_ms"],
                    "avg_embed_ms": live["indexing"]["avg_embed_ms"],
                    "avg_commit_ms": live["indexing"]["avg_commit_ms"],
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
            live["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
            live["active_item"] = ""
            if run["result"] is not None:
                run["status"] = "completed"
                live["stage"] = "completed"
                run["progress"] = {"phase": "completed", "done": len(queries), "total": len(queries)}
                self._append_event(
                    live,
                    "completed",
                    f"Completed · nDCG@10 {run['result']['metrics']['ndcg@10']:.4f}",
                )
                self._publish(run, "completed", self._public(run))
            else:
                run["status"] = "failed"
                live["stage"] = "failed"
                self._append_event(live, "failed", run.get("error") or "Benchmark failed")
                self._publish(run, "failed", self._public(run))
