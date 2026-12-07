"""Paired fused-candidate budget diagnostic on the frozen QASPER holdout.

One factor: rank-input width 8 (product default) versus 20. Parser, embedder,
reranker, fusion, and known-document scope stay put. Budget 20 is the widest
value that keeps the known-document recall depth unchanged, so a matching fused
ranking means the contrast is truncation only. No reranker runs. The window hit
is an upper bound on Recall@5, not a measured rerank gain.

Thresholds below are the adoption gate. This script does not change product
defaults, core, or Lab.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pymupdf

from deltarag.config import DeltaRAGConfig
from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.engine.service import DeltaRAGService
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.providers.mock import MockMultimodalEmbedder

BENCH = Path(__file__).resolve().parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from qasper_candidate_budget_metrics import (
    CONTROL_BUDGET,
    EMBEDDER_NAME,
    PARSER_USED,
    TOP_K,
    TREATMENT_BUDGET,
    assert_protocol_recall_depth,
    protocol_record,
    score_ranking,
    summarize_cases,
)
from run_public_weak_layout import is_evidence, normalize
from run_qasper_holdout_parser_stages import load_inputs, source_has_anchor, source_pages

DEFAULT_PDFS = BENCH / "datasets/qasper-weak-holdout"
DEFAULT_FIXTURE = BENCH / "fixtures/qasper_weak_holdout.json"
DEFAULT_HASHES = BENCH / "fixtures/qasper_weak_holdout_pdf_sha256.json"
DEFAULT_OUTPUT = BENCH / "evidence/qasper-holdout-candidate-budget-2026-12-08/result.json"


def _arm_record(scored: dict, live_rank: int) -> dict:
    return {
        "budget": scored["budget"],
        "fused_pool_size": scored["fused_pool_size"],
        "fused_rank": scored["fused_rank"],
        "in_window": scored["in_window"],
        "in_top5": scored["in_top5"],
        "live_evidence_rank": live_rank,
        "live_hit": bool(live_rank),
        "ranking_digest": scored["ranking_digest"],
        "rerank_candidates": scored["rerank_candidates"],
    }


async def collect(args: argparse.Namespace) -> dict:
    recall_k = assert_protocol_recall_depth()
    fixture, hashes = load_inputs(args.pdfs, args.fixture, args.hashes)
    questions = [case[3] for case in fixture["cases"]]
    if len(questions) != len(set(questions)):
        raise SystemExit("frozen questions are not unique")
    pages = source_pages(args.pdfs, fixture)
    cases_by_query = {case[3]: case for case in fixture["cases"]}
    parsed: dict[str, str] = {}
    snapshots: dict[tuple[int, str], dict] = {}
    parse_document = DoclingParser.parse_file
    recall = TemporalRetrievalEngine._recall_and_fuse_collection

    def record_parse(parser_obj, file_path, **kwargs):
        result = parse_document(parser_obj, file_path, **kwargs)
        parsed[file_path.name] = result.parser_used
        return result

    async def record_recall(engine, **kwargs):
        ranked, tree_ms, recall_ms = await recall(engine, **kwargs)
        question = kwargs["query"]
        filename, page, _section, _expected, anchor = cases_by_query[question]
        anchor_text = normalize(anchor)

        def match(chunk, filename=filename, page=page, anchor_text=anchor_text):
            return is_evidence(chunk, filename, page, anchor_text)

        budget = engine.rerank_candidates
        key = (budget, question)
        if key in snapshots:
            raise RuntimeError(f"duplicate recall for budget {budget}: {question}")
        scored = score_ranking(ranked, match, budget)
        scored["rerank_candidates"] = budget
        snapshots[key] = scored
        return ranked, tree_ms, recall_ms

    embedder = MockMultimodalEmbedder(dimensions=384, model_name=EMBEDDER_NAME)
    with tempfile.TemporaryDirectory(prefix="deltarag-qasper-budget-") as tmp:
        cfg = DeltaRAGConfig()
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(Path(tmp) / "index.db")
        cfg.storage.cas_dir = str(Path(tmp) / "blobs")
        cfg.storage.default_embedding_dim = 384
        cfg.models.embedding.provider = "mock"
        cfg.models.embedding.dimensions = 384
        cfg.models.reranker.provider = "none"
        cfg.parser.ocr_fallback = "off"
        service = DeltaRAGService(cfg)
        await service.start()
        service.embedder = service.retrieval.embedder = service.diff_engine.embedder = embedder
        try:
            if service.retrieval.rerank_candidates != CONTROL_BUDGET:
                raise RuntimeError("engine did not start at the product candidate budget")
            if service.retrieval.reranker.provider_name != "none":
                raise RuntimeError("reranker was active")
            if (
                service.cfg.lab.routed_retrieval_default
                or service.cfg.lab.historical_tree_boost_default
                or service.cfg.lab.rrf_visual_slot_reservation_no_rerank
            ):
                raise RuntimeError("lab flags are outside the frozen baseline")
            chunks = []
            lineages = {}
            with (
                patch(
                    "deltarag.parsers.docling_parser.is_docling_installed",
                    return_value=False,
                ),
                patch.object(DoclingParser, "parse_file", record_parse),
                patch.object(TemporalRetrievalEngine, "_recall_and_fuse_collection", record_recall),
            ):
                for filename, title in fixture["documents"].items():
                    receipt = await service.upsert_file(
                        collection_name="qasper-holdout",
                        external_id=filename,
                        file_path=args.pdfs / filename,
                        title=title,
                    )
                    lineages[filename] = receipt.lineage_id
                    version_chunks = await service.storage.get_chunks_for_version(
                        receipt.lineage_id, 1
                    )
                    chunks.extend(version_chunks)
                    print(f"indexed {filename}", flush=True)
                parsers_ok = set(parsed) == set(fixture["documents"]) and set(parsed.values()) == {
                    PARSER_USED
                }
                if not parsers_ok:
                    raise RuntimeError(f"parser arm used {sorted(set(parsed.values()))}")
                rows = []
                for filename, page, section, question, anchor in fixture["cases"]:
                    arms = {}
                    for budget in (CONTROL_BUDGET, TREATMENT_BUDGET):
                        service.retrieval.rerank_candidates = budget
                        result = await service.search(
                            collection_name="qasper-holdout",
                            query=question,
                            top_k=TOP_K,
                            latency_mode="fast",
                            lineage_ids=[lineages[filename]],
                        )
                        if service.retrieval.rerank_candidates != budget:
                            raise RuntimeError("candidate budget changed during search")
                        scored = snapshots[(budget, question)]
                        evidence = [
                            index
                            for index, hit in enumerate(result.hits, 1)
                            if is_evidence(hit.chunk, filename, page, normalize(anchor))
                        ]
                        arms[budget] = _arm_record(scored, min(evidence, default=0))
                    anchor_text = normalize(anchor)
                    rows.append(
                        {
                            "document": filename,
                            "sha256": hashes[filename],
                            "page": page,
                            "section": section,
                            "query": question,
                            "anchor": anchor,
                            "source_anchor_verified": source_has_anchor(
                                pages, (filename, page, section, question, anchor)
                            ),
                            "evidence_in_index": any(
                                is_evidence(chunk, filename, page, anchor_text) for chunk in chunks
                            ),
                            "control": arms[CONTROL_BUDGET],
                            "treatment": arms[TREATMENT_BUDGET],
                        }
                    )
                    print(f"scored {len(rows)}/{len(fixture['cases'])} {filename}", flush=True)
        finally:
            await service.stop()

    summary = summarize_cases(
        rows, questions=len(fixture["cases"]), documents=len(fixture["documents"])
    )
    return {
        "protocol": protocol_record(),
        "known_document_recall_k": recall_k,
        "fixture_questions": len(fixture["cases"]),
        "fixture_documents": len(fixture["documents"]),
        "pymupdf_version": (
            pymupdf.version[0] if isinstance(pymupdf.version, tuple) else str(pymupdf.version)
        ),
        "parser_used": sorted(set(parsed.values())),
        "indexed_chunks": len(chunks),
        "run_valid": summary["coverage_ok"] and not summary["live_path_mismatches"],
        "summary": summary,
        "cases": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdfs", type=Path, default=DEFAULT_PDFS)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--hashes", type=Path, default=DEFAULT_HASHES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = asyncio.run(collect(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    decision = result["summary"]["decision"]
    printable = {
        "run_valid": result["run_valid"],
        "window_hit": result["summary"]["window_hit"],
        "top5_hit": result["summary"]["top5_hit"],
        "gained": result["summary"]["gained"],
        "lost": result["summary"]["lost"],
        "question_ci95": result["summary"]["question_interval"]["ci95"],
        "document_ci95": result["summary"]["document_interval"]["ci95"],
        "rankings_identical": result["summary"]["rankings_identical"],
        "decision": decision["decision"],
        "mechanism_upper_bound_holds": decision["mechanism_upper_bound_holds"],
        "reasons": decision["reasons"],
        "adoption_blockers": decision["adoption_blockers"],
        "output": str(args.output),
    }
    print(json.dumps(printable, ensure_ascii=False), flush=True)
    if not result["run_valid"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
