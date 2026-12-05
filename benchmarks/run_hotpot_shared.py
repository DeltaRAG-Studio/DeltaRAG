"""Compare non-graph two-hop policies on a shared HotpotQA passage corpus."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sqlite3
import time
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from public_text_embeddings import MiniLMEmbedder
from run_multihop_hotpotqa import (
    HotpotExample,
    RunSummary,
    aggregate_scores,
    load_hotpot_examples,
    score_support,
)

from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget, SearchCall
from deltarag.models import ChunkRecord, SearchHit, SearchResponse


class SharedPassageIndex:
    """Every call searches the entire frozen passage collection with BM25 and cosine RRF."""

    def __init__(self, documents: list[tuple[str, str]], embedder: MiniLMEmbedder) -> None:
        self.embedder = embedder
        self.ft = sqlite3.connect(":memory:")
        self.ft.execute("CREATE VIRTUAL TABLE passages USING fts5(title, body)")
        self.ft.executemany(
            "INSERT INTO passages(rowid, title, body) VALUES(?, ?, ?)",
            ((i + 1, title, body) for i, (title, body) in enumerate(documents)),
        )
        self.vectors = np.concatenate(
            [
                embedder.encode(
                    [f"{title}. {body}" for title, body in documents[start : start + 64]]
                )
                for start in range(0, len(documents), 64)
            ]
        )
        now = datetime.now(UTC)
        self.chunks = [
            ChunkRecord(
                chunk_id=str(i),
                collection_id="hotpot-shared",
                lineage_id=str(i),
                anchor_id=str(i),
                version=1,
                modality="text",
                exact_hash=str(i),
                section_path=title,
                text_content=body,
                doc_title=title,
                valid_from=now,
            )
            for i, (title, body) in enumerate(documents)
        ]

    async def search(
        self, *, collection_name: str, query: str, top_k: int, **kwargs
    ) -> SearchResponse:
        assert collection_name == "hotpot-shared" and not kwargs.get("lineage_ids")
        recall = min(len(self.chunks), max(20, top_k * 3))
        vector_scores = self.vectors @ self.embedder.encode([query])[0]
        dense = np.argsort(-vector_scores, kind="stable")[:recall]
        tokens = sorted(set(re.findall(r"[a-zA-Z0-9]+", query.casefold())))
        sparse = (
            self.ft.execute(
                "SELECT rowid FROM passages WHERE passages MATCH ? "
                "ORDER BY bm25(passages), rowid LIMIT ?",
                (" OR ".join(f'"{token}"' for token in tokens), recall),
            ).fetchall()
            if tokens
            else []
        )
        scores: dict[int, float] = defaultdict(float)
        for ranking in (dense, [row[0] - 1 for row in sparse]):
            for rank, idx in enumerate(ranking, 1):
                scores[int(idx)] += 1.0 / (60 + rank)
        best = sorted(scores, key=lambda idx: (-scores[idx], idx))[:top_k]
        return SearchResponse(
            collection=collection_name,
            query=query,
            temporal_mode="latest",
            latency_mode="fast",
            tree_boost_enabled=False,
            hits=[
                SearchHit(
                    chunk=self.chunks[idx],
                    rrf_score=scores[idx],
                    final_score=scores[idx],
                    context_envelope="",
                )
                for idx in best
            ],
        )


async def run(args: argparse.Namespace) -> None:
    population = load_hotpot_examples(args.validation)
    if not population or args.samples < 1:
        raise ValueError("The validation file and requested sample count must be nonempty")
    background = [example for path in args.background for example in load_hotpot_examples(path)]
    unique = set()
    for example in population + background:
        unique.update(example.documents.items())
    documents = sorted(unique)
    if not documents:
        raise ValueError("The corpus cannot be empty")
    sample = [
        population[i]
        for i in np.linspace(0, len(population) - 1, min(args.samples, len(population)), dtype=int)
    ]
    index = SharedPassageIndex(documents, MiniLMEmbedder(args.model, args.tokenizer))
    print(
        f"Indexed {len(documents)} distinct passages. Evaluating {len(sample)} questions.",
        flush=True,
    )
    metrics, details = await compare_on_shared_index(sample, index.search)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "validation_questions": len(population),
                "background_questions": len(background),
                "passages": len(documents),
                "titles": len({title for title, _ in documents}),
                "corpus_sha256": hashlib.sha256(json.dumps(documents).encode()).hexdigest(),
                "questions": len(sample),
                "metrics": metrics,
                "cases": details,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    print(json.dumps(metrics, indent=2))


async def compare_on_shared_index(
    sample: list[HotpotExample],
    search: SearchCall,
    *,
    dense: bool = True,
    plans: dict[str, HopBudget] | None = None,
) -> tuple[dict, list]:
    if not sample or not all(
        example.facts and all(fact.sentence for fact in example.facts) for example in sample
    ):
        raise ValueError("Each evaluated question needs all original supporting sentences")
    requests: list[str] = []

    async def traced_search(**kwargs):
        requests.append(kwargs["query"])
        return await search(**kwargs)

    retriever = BudgetedTwoHopRetriever(traced_search)
    plans = plans or {
        "single": HopBudget(hop1_top_k=6, max_bridges=0, total_top_k=6),
        "always_follow": HopBudget(hop1_top_k=6, hop2_top_k=6, max_bridges=1, total_top_k=6),
        "on_demand": HopBudget(
            hop1_top_k=6, hop2_top_k=6, max_bridges=1, total_top_k=6, followup_mode="on_demand"
        ),
        "rewrite": HopBudget(
            hop1_top_k=6, hop2_top_k=6, max_bridges=1, total_top_k=6, followup_mode="rewrite"
        ),
    }
    results = {mode: [] for mode in plans}
    details = []
    for i, example in enumerate(sample):
        row = {"id": example.question_id}
        names = list(plans)
        for mode in names[i % len(names) :] + names[: i % len(names)]:
            requests.clear()
            started = time.perf_counter()
            outcome = await retriever.retrieve(
                collections=["hotpot-shared"], query=example.question, budget=plans[mode]
            )
            ms = (time.perf_counter() - started) * 1000
            score = score_support(outcome.hits, example.facts)
            results[mode].append((score, ms, outcome.stats.retrieval_calls))
            row[mode] = {
                "score": asdict(score),
                "bridges": outcome.bridges,
                "titles": [hit.chunk.doc_title for hit in outcome.hits],
                "latency_ms": ms,
                "retrieval_calls": outcome.stats.retrieval_calls,
                "followup_reason": outcome.followup_reason,
                "followup_reformulated": any(query != example.question for query in requests[1:]),
            }
        details.append(row)
    metrics = {}
    for mode, rows in results.items():
        scores, ms, calls = zip(*rows)
        result = RunSummary(
            mode, aggregate_scores(list(scores)), list(ms), sum(calls), sum(calls) if dense else 0
        )
        completes = [bool(score.all_supporting_recall) for score in scores]
        base = [bool(score.all_supporting_recall) for score, _, _ in results["single"]]
        metrics[mode] = result.as_dict() | {
            "complete": sum(completes),
            "complete_support_titles": sum(score.doc_recall == 1.0 for score in scores),
            "gain": sum(not old and new for old, new in zip(base, completes)),
            "loss": sum(old and not new for old, new in zip(base, completes)),
            "followups": sum(calls) - len(sample),
        }
    return metrics, details


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("validation", type=Path)
    cli.add_argument("--background", type=Path, nargs="*", default=[])
    cli.add_argument("--samples", type=int, default=120)
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--tokenizer", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    asyncio.run(run(cli.parse_args()))
