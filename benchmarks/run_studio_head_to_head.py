"""Run the six Studio samples and compare retrieval that can execute offline.

DeltaRAG and a same-corpus BM25 baseline both see the Studio candidate pools.
LightRAG, WeKnora, and PageIndex are recorded as not executed when no LLM
endpoint is configured: their published pipelines call a generative model during
indexing or query navigation, so a local score would not be theirs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import statistics
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# isort: off
import deltarag.engine.service  # noqa: F401  # parser import cycle: load the service package first
# isort: on
from deltarag.config import DeltaRAGConfig
from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget
from deltarag.engine.public_samples import CATALOG, _asset, _load, _visual_page
from deltarag.engine.service import DeltaRAGService

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "benchmarks" / "runs"
_TOKEN = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.casefold())


class BM25Index:
    """Okapi BM25 over whole documents. This is the lexical half of a static RAG index."""

    def __init__(self, docs: list[dict[str, str]]) -> None:
        self.ids = [doc["external_id"] for doc in docs]
        self.docs = [_tokens(f"{doc.get('title', '')}\n{doc.get('text', '')}") for doc in docs]
        self.n = max(1, len(self.docs))
        self.avg = sum(len(doc) for doc in self.docs) / self.n
        self.df: dict[str, int] = {}
        for doc in self.docs:
            for token in set(doc):
                self.df[token] = self.df.get(token, 0) + 1

    def rank(self, query: str, k: int) -> list[str]:
        q = _tokens(query)
        scores: list[tuple[float, str]] = []
        for doc_id, doc in zip(self.ids, self.docs, strict=True):
            tf: dict[str, int] = {}
            for token in doc:
                tf[token] = tf.get(token, 0) + 1
            score = 0.0
            for token in q:
                freq = tf.get(token, 0)
                if freq == 0 or token not in self.df:
                    continue
                idf = math.log(1.0 + (self.n - self.df[token] + 0.5) / (self.df[token] + 0.5))
                score += idf * (freq * 2.5) / (freq + 1.5 * (1 - 0.75 + 0.75 * len(doc) / self.avg))
            scores.append((score, doc_id))
        scores.sort(key=lambda item: item[0], reverse=True)
        return [doc_id for score, doc_id in scores[:k] if score > 0]


def _qrels(cases: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for index, case in enumerate(cases):
        rel = {str(doc_id): int(score) for doc_id, score in (case.get("relevance") or {}).items()}
        out[str(index)] = rel
    return out


def _recall(ranked: list[str], qrel: dict[str, int], k: int) -> float:
    gold = {doc_id for doc_id, rel in qrel.items() if rel > 0}
    if not gold:
        return 0.0
    return len(gold & set(ranked[:k])) / len(gold)


def _mrr(ranked: list[str], qrel: dict[str, int], k: int) -> float:
    for index, doc_id in enumerate(ranked[:k], start=1):
        if qrel.get(doc_id, 0) > 0:
            return 1.0 / index
    return 0.0


def _dcg(values: list[float]) -> float:
    return sum((2.0**rel - 1.0) / math.log2(index + 2.0) for index, rel in enumerate(values))


def _ndcg(ranked: list[str], qrel: dict[str, int], k: int) -> float:
    actual = [float(qrel.get(doc_id, 0)) for doc_id in ranked[:k]]
    ideal = sorted((float(rel) for rel in qrel.values() if rel > 0), reverse=True)[:k]
    idcg = _dcg(ideal)
    if idcg <= 0:
        return 0.0
    return _dcg(actual) / idcg


def _mean(values: list[float]) -> float:
    return round(statistics.mean(values) * 100.0, 2) if values else 0.0


def _summarize(rankings: dict[str, list[str]], qrels: dict[str, dict[str, int]], lats: list[float]) -> dict[str, float]:
    recall, mrr, ndcg, chains = [], [], [], []
    for qid, ranked in rankings.items():
        qrel = qrels.get(qid, {})
        if not any(rel > 0 for rel in qrel.values()):
            continue
        recall.append(_recall(ranked, qrel, 5))
        mrr.append(_mrr(ranked, qrel, 5))
        ndcg.append(_ndcg(ranked, qrel, 5))
        gold = {doc_id for doc_id, rel in qrel.items() if rel > 0}
        chains.append(1.0 if gold and gold <= set(ranked[:5]) else 0.0)
    ordered = sorted(lats) or [0.0]
    return {
        "queries": float(len(recall)),
        "recall_5": _mean(recall),
        "mrr_5": _mean(mrr),
        "ndcg_5": _mean(ndcg),
        "all_evidence_5": _mean(chains),
        "p50_ms": round(statistics.median(ordered), 1),
    }


def _ids(hits: list[Any]) -> list[str]:
    found: list[str] = []
    for hit in hits:
        ext = hit.chunk.external_id
        if ext and ext not in found:
            found.append(ext)
    return found


def _service(work: Path, name: str) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(work / f"{name}.db")
    cfg.storage.cas_dir = str(work / f"{name}-blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    cfg.parser.ocr_fallback = "off"
    return DeltaRAGService(cfg)


async def _eval_catalog(name: str, work: Path) -> dict[str, Any]:
    data = _load(name)
    if data is None:
        return {"dataset": name, "status": "missing"}
    cases = data["cases"]
    docs = data["documents"]
    service = _service(work, name)
    await service.start()
    started = time.perf_counter()
    llm_tokens = 0
    try:
        for doc in docs:
            if doc.get("kind") == "visual":
                receipt = await service.upsert_parsed(
                    collection_name=name,
                    external_id=doc["external_id"],
                    title=doc["title"],
                    parsed=_visual_page(doc, _asset(doc["asset"])),
                )
            elif doc.get("kind") == "pdf":
                receipt = await service.upsert_file(
                    collection_name=name,
                    external_id=doc["external_id"],
                    title=doc["title"],
                    file_path=_asset(doc["asset"]),
                    valid_from=datetime.fromisoformat(doc["valid_from"]).replace(tzinfo=UTC),
                )
            else:
                receipt = await service.upsert_text(
                    collection_name=name,
                    external_id=doc["external_id"],
                    title=doc["title"],
                    text_content=f"# {doc['title']}\n\n{doc.get('text', '')}\n",
                )
            llm_tokens += receipt.summary.llm_tokens_used
        ingest_ms = (time.perf_counter() - started) * 1000.0
        qrels = _qrels(cases)
        hybrid: dict[str, list[str]] = {}
        lexical: dict[str, list[str]] = {}
        hopped: dict[str, list[str]] = {}
        hybrid_lats: list[float] = []
        lexical_lats: list[float] = []
        hop_lats: list[float] = []
        hop_calls = 0
        bm25 = BM25Index(
            [
                {
                    "external_id": doc["external_id"],
                    "title": doc.get("title", ""),
                    "text": doc.get("text", ""),
                }
                for doc in docs
                if doc.get("kind") not in {"visual", "pdf"}
            ]
        )
        retriever = BudgetedTwoHopRetriever(service.search, latency_mode="fast", rerank_enabled=False)
        for index, case in enumerate(cases):
            query = str(case["query"])
            t0 = time.perf_counter()
            response = await service.search(
                collection_name=name,
                query=query,
                latency_mode="fast",
                top_k=5,
            )
            hybrid_lats.append((time.perf_counter() - t0) * 1000.0)
            hybrid[str(index)] = _ids(response.hits)
            t1 = time.perf_counter()
            lexical[str(index)] = bm25.rank(query, 5)
            lexical_lats.append((time.perf_counter() - t1) * 1000.0)
            if name == "hotpotqa_distractor":
                t2 = time.perf_counter()
                two = await retriever.retrieve(
                    collections=[name],
                    query=query,
                    budget=HopBudget(hop1_top_k=4, hop2_top_k=4, max_bridges=2, total_top_k=6),
                )
                hop_lats.append(two.stats.total_ms or (time.perf_counter() - t2) * 1000.0)
                hopped[str(index)] = _ids(two.hits)
                hop_calls += two.stats.retrieval_calls
        result: dict[str, Any] = {
            "dataset": name,
            "title": CATALOG[name][0],
            "documents": len(docs),
            "queries": len(cases),
            "ingest_ms": round(ingest_ms, 1),
            "llm_tokens": llm_tokens,
            "deltarag": _summarize(hybrid, qrels, hybrid_lats),
            "bm25": _summarize(lexical, qrels, lexical_lats),
        }
        if hopped:
            result["deltarag_two_hop"] = _summarize(hopped, qrels, hop_lats)
            result["two_hop_retrieval_calls"] = hop_calls
        return result
    finally:
        await service.stop()


async def _eval_fips(work: Path) -> dict[str, Any]:
    data = _load("nist_fips203")
    if data is None:
        return {"dataset": "nist_fips203", "status": "missing"}
    service = _service(work, "nist_fips203")
    await service.start()
    receipts = []
    llm_tokens = 0
    try:
        for doc in data["documents"]:
            started = time.perf_counter()
            receipt = await service.upsert_file(
                collection_name="nist_fips203",
                external_id=doc["external_id"],
                title=doc["title"],
                file_path=_asset(doc["asset"]),
                valid_from=datetime.fromisoformat(doc["valid_from"]).replace(tzinfo=UTC),
            )
            llm_tokens += receipt.summary.llm_tokens_used
            receipts.append(
                {
                    "version": receipt.version,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
                    "pages_total": receipt.summary.pages_total,
                    "pages_skipped": receipt.summary.pages_skipped,
                    "reuse_ratio": receipt.summary.reuse_ratio,
                    "llm_tokens": receipt.summary.llm_tokens_used,
                }
            )
        case = data["cases"][0]
        at_time = datetime.fromisoformat(case["at_time"])
        pit = await service.search(
            collection_name="nist_fips203",
            query=case["query"],
            temporal_mode="point_in_time",
            at_time=at_time,
            top_k=5,
            latency_mode="fast",
        )
        latest = await service.search(
            collection_name="nist_fips203",
            query=case["query"],
            top_k=5,
            latency_mode="fast",
        )
        before = await service.search(
            collection_name="nist_fips203",
            query=case["query"],
            temporal_mode="point_in_time",
            at_time=datetime(2020, 1, 1, tzinfo=UTC),
            top_k=5,
            latency_mode="fast",
        )
        pit_versions = sorted({hit.chunk.version for hit in pit.hits})
        latest_versions = sorted({hit.chunk.version for hit in latest.hits})
        return {
            "dataset": "nist_fips203",
            "title": CATALOG["nist_fips203"][0],
            "documents": 1,
            "versions": len(receipts),
            "llm_tokens": llm_tokens,
            "commits": receipts,
            "point_in_time_versions": pit_versions,
            "latest_versions": latest_versions,
            "pit_hits": len(pit.hits),
            "history_isolated": pit_versions == [1] and 2 in latest_versions,
            "pre_publication_hits": len(before.hits),
        }
    finally:
        await service.stop()


def _print_row(name: str, system: str, metrics: dict[str, float] | None, note: str) -> None:
    if metrics is None:
        print(f"{name:22} {system:22} {'—':>8} {'—':>8} {'—':>8} {'—':>8}  {note}")
        return
    print(
        f"{name:22} {system:22} {metrics['recall_5']:8.2f} {metrics['mrr_5']:8.2f} "
        f"{metrics['ndcg_5']:8.2f} {metrics['all_evidence_5']:8.2f}  {note}"
    )


async def _run(selected: list[str]) -> dict[str, Any]:
    work = Path(tempfile.mkdtemp(prefix="deltarag-studio-"))
    results = []
    for name in selected:
        print(f"running {name} ...", flush=True)
        if name == "nist_fips203":
            results.append(await _eval_fips(work))
        else:
            results.append(await _eval_catalog(name, work))
    report = {
        "embedder": "mock-vl-1024",
        "reranker": "none",
        "llm_endpoint": None,
        "not_executed": [
            {
                "system": "LightRAG",
                "reason": "Indexing extracts entities with a generative model. No API key or Ollama model is configured.",
            },
            {
                "system": "WeKnora",
                "reason": "The LLM-wiki service is not installed in this workspace.",
            },
            {
                "system": "PageIndex",
                "reason": "Query-time tree navigation calls a generative model. No model endpoint is configured.",
            },
        ],
        "results": results,
    }
    RUNS.mkdir(parents=True, exist_ok=True)
    out = RUNS / "studio_head_to_head.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"{'dataset':22} {'system':22} {'R@5':>8} {'MRR@5':>8} {'nDCG@5':>8} {'All@5':>8}  note")
    for item in results:
        if item.get("status") == "missing":
            print(f"{item['dataset']:22} missing")
            continue
        if "deltarag" in item:
            _print_row(item["dataset"], "DeltaRAG hybrid", item["deltarag"], f"ingest {item['ingest_ms']} ms, llm_tokens {item['llm_tokens']}")
            _print_row("", "BM25 same corpus", item["bm25"], "static lexical baseline")
            if "deltarag_two_hop" in item:
                _print_row("", "DeltaRAG two-hop", item["deltarag_two_hop"], f"retrieval_calls {item['two_hop_retrieval_calls']}")
        else:
            print(
                f"{item['dataset']:22} {'DeltaRAG temporal':22} "
                f"PIT versions {item.get('point_in_time_versions')} latest {item.get('latest_versions')} "
                f"pre-publication hits {item.get('pre_publication_hits')} "
                f"history_isolated {item.get('history_isolated')}"
            )
            for commit in item.get("commits") or []:
                print(
                    f"{'':22} v{commit['version']}: {commit['elapsed_ms']} ms, "
                    f"pages {commit['pages_skipped']}/{commit['pages_total']} skipped, "
                    f"reuse {commit['reuse_ratio']}, llm_tokens {commit['llm_tokens']}"
                )
    print()
    print("not executed on this slice:")
    for skipped in report["not_executed"]:
        print(f"  {skipped['system']}: {skipped['reason']}")
    print(f"wrote {out}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the six Studio samples")
    parser.add_argument(
        "--datasets",
        nargs="*",
        default=[
            "beir_scifact",
            "beir_nfcorpus",
            "beir_fiqa",
            "hotpotqa_distractor",
            "vidore_tatdqa",
            "nist_fips203",
        ],
        choices=list(CATALOG),
    )
    args = parser.parse_args()
    asyncio.run(_run(args.datasets))


if __name__ == "__main__":
    main()
