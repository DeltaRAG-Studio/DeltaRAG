"""Run the HotpotQA FullWiki dev protocol over a complete BEIR Lucene index."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from run_hotpot_shared import compare_on_shared_index
from run_multihop_hotpotqa import load_hotpot_examples, score_support

from deltarag.engine.multihop import HopBudget
from deltarag.models import ChunkRecord, SearchHit, SearchResponse

FULLWIKI_DOCUMENTS = 5_233_329
CHAIN_CONTROL = HopBudget(
    hop1_top_k=20,
    hop2_top_k=20,
    max_bridges=1,
    total_top_k=6,
    followup_mode="rewrite",
    merge_mode="pooled",
    force_followup=True,
)
CHAIN_PLANS = {
    "single": HopBudget(hop1_top_k=20, max_bridges=0, total_top_k=6),
    "control": CHAIN_CONTROL,
    "joint": replace(CHAIN_CONTROL, merge_mode="joint"),
    "gap": replace(CHAIN_CONTROL, followup_mode="gap"),
    "gap_and_joint": replace(CHAIN_CONTROL, followup_mode="gap", merge_mode="joint"),
}
FIXED_JOINT = replace(
    CHAIN_CONTROL, followup_mode="joint_gap", merge_mode="joint", evidence_gate="calibrated"
)
ADAPTIVE_PLANS = {
    "single": CHAIN_PLANS["single"],
    "fixed": FIXED_JOINT,
    "adaptive": replace(
        FIXED_JOINT, force_followup=False, stop_on_supported_pair=True, evidence_gate="calibrated"
    ),
}
CALIBRATION_PLANS = {
    "single": ADAPTIVE_PLANS["single"],
    "fixed": ADAPTIVE_PLANS["fixed"],
    "legacy": replace(ADAPTIVE_PLANS["adaptive"], evidence_gate="legacy"),
    "adaptive": ADAPTIVE_PLANS["adaptive"],
}
STRUCTURED_PLANS = {
    "single": ADAPTIVE_PLANS["single"],
    "fixed": FIXED_JOINT,
    "current": ADAPTIVE_PLANS["adaptive"],
    "adaptive": replace(ADAPTIVE_PLANS["adaptive"], evidence_gate="structured"),
}

ROLE_ALIAS_PLANS = STRUCTURED_PLANS | {
    "current": STRUCTURED_PLANS["adaptive"],
    "adaptive": replace(STRUCTURED_PLANS["adaptive"], evidence_gate="role_alias"),
}

BRIDGE_REQUIREMENT_PLANS = ROLE_ALIAS_PLANS | {
    "current": ROLE_ALIAS_PLANS["adaptive"],
    "adaptive": replace(ROLE_ALIAS_PLANS["adaptive"], evidence_gate="bridge_requirements"),
}


class FullWikiIndex:
    def __init__(self, process: asyncio.subprocess.Process, documents: int) -> None:
        self.process = process
        self.documents = documents
        if self.documents != FULLWIKI_DOCUMENTS:
            raise ValueError(f"Expected {FULLWIKI_DOCUMENTS} documents, got {self.documents}")
        self.now = datetime.now(UTC)

    @staticmethod
    async def read(process: asyncio.subprocess.Process):
        line = await process.stdout.readline()
        if not line:
            raise RuntimeError(f"Lucene process stopped ({await process.wait()})")
        return json.loads(line)

    async def search(
        self, *, collection_name: str, query: str, top_k: int, **kwargs
    ) -> SearchResponse:
        if collection_name != "hotpot-shared" or kwargs.get("lineage_ids"):
            raise ValueError("FullWiki evaluation requires the entire corpus on every search")
        request = json.dumps({"query": query, "top_k": top_k}) + "\n"
        self.process.stdin.write(request.encode())
        await self.process.stdin.drain()
        hits = []
        for doc in await self.read(self.process):
            idx, title = doc["_id"], doc["title"]
            hits.append(
                SearchHit(
                    chunk=ChunkRecord(
                        chunk_id=idx,
                        collection_id=collection_name,
                        lineage_id=idx,
                        anchor_id=idx,
                        version=1,
                        modality="text",
                        exact_hash=idx,
                        section_path=title,
                        text_content=doc["text"],
                        doc_title=title,
                        valid_from=self.now,
                    ),
                    bm25_score=doc["score"],
                    rrf_score=0.0,
                    final_score=doc["score"],
                    context_envelope="",
                )
            )
        return SearchResponse(
            collection=collection_name,
            query=query,
            temporal_mode="latest",
            latency_mode="fast",
            tree_boost_enabled=False,
            hits=hits,
        )


async def run(args: argparse.Namespace) -> None:
    population = [row for path in args.fullwiki for row in load_hotpot_examples(path)]
    gold = {row.question_id: row for row in load_hotpot_examples(args.gold)}
    if (
        not population
        or args.samples < 1
        or not 0 <= args.offset < len(population)
        or len({row.question_id for row in population}) != len(population)
    ):
        raise ValueError(
            "A unique, nonempty FullWiki dev question set and positive sample count are required"
        )
    sample = []
    count = min(args.samples, len(population) - args.offset)
    for i in np.linspace(args.offset, len(population) - 1, count, dtype=int):
        source = population[i]
        annotated = gold[source.question_id]
        if source.question != annotated.question or [f.title for f in source.facts] != [
            f.title for f in annotated.facts
        ]:
            raise ValueError(f"Gold annotation mismatch for {source.question_id}")
        sample.append(annotated)
    plans = CHAIN_PLANS if args.chain_comparison else None
    if args.adaptive_holdout:
        plans = ADAPTIVE_PLANS
    if args.gate_calibration:
        plans = CALIBRATION_PLANS
    if args.structured_holdout:
        plans = STRUCTURED_PLANS
    if args.role_alias_holdout:
        plans = ROLE_ALIAS_PLANS
    if args.bridge_requirements_holdout:
        plans = BRIDGE_REQUIREMENT_PLANS
    java = Path(__file__).with_name("HotpotLucene.java")
    process = await asyncio.create_subprocess_exec(
        "java",
        "-cp",
        str(args.anserini),
        str(java),
        str(args.index),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=1024 * 1024,
    )
    try:
        index = FullWikiIndex(process, (await FullWikiIndex.read(process))["documents"])
        print(
            f"Loaded {index.documents} passages for {len(sample)} FullWiki dev questions",
            flush=True,
        )
        metrics, cases = await compare_on_shared_index(
            sample, index.search, dense=False, plans=plans
        )
        if plans and any(
            metrics[mode]["retrieval_calls"] != 2 * len(sample)
            for mode, plan in plans.items()
            if plan.force_followup
        ):
            raise RuntimeError(
                "An equal-budget comparison arm did not make two searches per question"
            )
        if (
            args.adaptive_holdout
            or args.gate_calibration
            or args.structured_holdout
            or args.role_alias_holdout
            or args.bridge_requirements_holdout
        ) and any(row["adaptive"]["retrieval_calls"] not in {1, 2} for row in cases):
            raise RuntimeError("Adaptive retrieval must make one or two searches per question")
        for example, record in zip(sample, cases, strict=True):
            response = await index.search(
                collection_name="hotpot-shared", query=example.question, top_k=20
            )
            score = score_support(response.hits, example.facts)
            record["single_at_20"] = {
                "all_titles": score.doc_recall == 1,
                "all_sentences": score.all_supporting_recall == 1,
            }
    finally:
        process.stdin.close()
        await process.wait()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "corpus": "beir-v1.0.0-hotpotqa.flat",
                "documents": index.documents,
                "retriever": "Anserini BM25 k1=0.9 b=0.4",
                "validation_pool": len(population),
                "validation_offset": args.offset,
                "questions": len(sample),
                "plans": {mode: asdict(plan) for mode, plan in plans.items()} if plans else None,
                "metrics": metrics,
                "single_diagnostic_at_20": {
                    key: sum(row["single_at_20"][key] for row in cases)
                    for key in ("all_titles", "all_sentences")
                },
                "cases": cases,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fullwiki", type=Path, nargs="+", required=True)
    cli.add_argument("--gold", type=Path, required=True)
    cli.add_argument("--index", type=Path, required=True)
    cli.add_argument("--anserini", type=Path, required=True)
    cli.add_argument("--samples", type=int, default=120)
    cli.add_argument("--offset", type=int, default=0)
    experiment = cli.add_mutually_exclusive_group()
    experiment.add_argument("--chain-comparison", action="store_true")
    experiment.add_argument("--adaptive-holdout", action="store_true")
    experiment.add_argument("--gate-calibration", action="store_true")
    experiment.add_argument("--structured-holdout", action="store_true")
    experiment.add_argument("--role-alias-holdout", action="store_true")
    experiment.add_argument("--bridge-requirements-holdout", action="store_true")
    cli.add_argument("--output", type=Path, required=True)
    asyncio.run(run(cli.parse_args()))
