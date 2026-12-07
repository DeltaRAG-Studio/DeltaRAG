"""Paired parser-stage attribution on the frozen 36-question QASPER holdout.

Reuses the public retrieval arm. PyMuPDF is the production fallback. Docling is
the production SDK path. Dense vectors are the in-repo 384-d mock embedder.
Product defaults are not changed.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pymupdf

from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.parsers.docling_parser import DoclingParser, is_docling_installed
from deltarag.providers.mock import MockMultimodalEmbedder

BENCH = Path(__file__).resolve().parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from run_public_weak_layout import is_evidence, normalize, run_arm, summarize
from run_weak_retrieval_closeout import index_positions
from summarize_full_retrieval import BOOTSTRAP_DRAWS, SEED, bootstrap_differences

DEFAULT_PDFS = BENCH / "datasets/qasper-weak-holdout"
DEFAULT_FIXTURE = BENCH / "fixtures/qasper_weak_holdout.json"
DEFAULT_HASHES = BENCH / "fixtures/qasper_weak_holdout_pdf_sha256.json"
FIXTURE_SHA256 = "b9375325d8bd93e87c885ad1935301c2931cfc4566371f6de15275983cc7f5c4"
STAGES = (
    "raw_pdf_anchor",
    "parsed_page_anchor",
    "parsed_unit_anchor",
    "indexed_chunk_anchor",
    "fused_pool_anchor",
    "rank_input_anchor",
    "top5_anchor",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def earliest(flags: dict[str, bool]) -> str:
    for stage in STAGES:
        if not flags[stage]:
            return stage
    return "none"


def load_inputs(pdfs: Path, fixture_path: Path, hashes_path: Path) -> tuple[dict, dict[str, str]]:
    if sha256(fixture_path) != FIXTURE_SHA256:
        raise SystemExit("question fixture does not match the frozen QASPER holdout")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    expected = json.loads(hashes_path.read_text(encoding="utf-8"))
    if set(expected) != set(fixture["documents"]):
        raise SystemExit("PDF hash manifest does not match the frozen document set")
    actual = {name: sha256(pdfs / name) for name in fixture["documents"]}
    if actual != expected:
        raise SystemExit("staged PDF bytes do not match the hash manifest")
    return fixture, actual


def source_pages(pdfs: Path, fixture: dict) -> dict[str, list[str]]:
    pages = {}
    for name in fixture["documents"]:
        with pymupdf.open(pdfs / name) as document:
            pages[name] = [normalize(page.get_text("text")) for page in document]
    return pages


def source_has_anchor(pages: dict[str, list[str]], case: list) -> bool:
    filename, page, _section, _question, anchor = case
    if page < 1 or page > len(pages[filename]):
        return False
    return normalize(anchor) in pages[filename][page - 1]


async def run_parser(pdfs: Path, fixture: dict, pages: dict[str, list[str]], parser: str) -> dict:
    parsed: dict[str, tuple[dict[int, list[str]], str]] = {}
    traces: list[dict] = []
    pending = iter(fixture["cases"])
    parse_document = DoclingParser.parse_file
    recall = TemporalRetrievalEngine._recall_and_fuse_collection

    def record_parse(parser_obj, file_path, **kwargs):
        result = parse_document(parser_obj, file_path, **kwargs)
        units: dict[int, list[str]] = defaultdict(list)
        for unit in result.units:
            if unit.modality == "text" and unit.page_num:
                units[unit.page_num].append(normalize(unit.text_content or ""))
        parsed[file_path.name] = (units, result.parser_used)
        return result

    async def record_recall(engine, **kwargs):
        ranked, tree_ms, recall_ms = await recall(engine, **kwargs)
        filename, page, _section, question, anchor = next(pending)
        if question != kwargs["query"]:
            raise RuntimeError("query trace fell out of order")
        anchor_text = normalize(anchor)

        def match(chunk, filename=filename, page=page, anchor_text=anchor_text):
            return is_evidence(chunk, filename, page, anchor_text)

        page_units, parser_used = parsed[filename]
        page_units = page_units.get(page, [])
        budget = max(kwargs["top_k"], engine.rerank_candidates)
        pool = engine._reserve_visual_candidates(ranked, budget)
        ranks = index_positions([entry["chunk"] for entry in ranked], match)
        traces.append(
            {
                "parsed_page_anchor": anchor_text in " ".join(page_units),
                "parsed_unit_anchor": any(anchor_text in unit for unit in page_units),
                "fused_ranks": ranks,
                "rank_input_anchor": any(match(entry["chunk"]) for entry in pool),
                "rank_input_budget": budget,
                "rerank_candidates": engine.rerank_candidates,
                "parser_used": parser_used,
            }
        )
        return ranked, tree_ms, recall_ms

    with (
        patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=parser == "docling"),
        patch.object(DoclingParser, "parse_file", record_parse),
        patch.object(TemporalRetrievalEngine, "_recall_and_fuse_collection", record_recall),
    ):
        rows = await run_arm(
            SimpleNamespace(pdfs=pdfs),
            fixture,
            MockMultimodalEmbedder(dimensions=384, model_name="mock-hash-384"),
            form_layout=False,
            known_document=True,
        )
    expected = "docling" if parser == "docling" else "pymupdf-xycut-fallback"
    used = {parser_used for _units, parser_used in parsed.values()}
    if used != {expected}:
        raise RuntimeError(f"{parser} arm used {sorted(used)}")
    if len(rows) != len(traces):
        raise RuntimeError("stage traces did not align with queries")
    cases = []
    for case, row, trace in zip(fixture["cases"], rows, traces, strict=True):
        filename, page, section, question, anchor = case
        if (row["document"], row["query"]) != (filename, question):
            raise RuntimeError("retrieval row does not match the frozen case")
        verified = source_has_anchor(pages, case)
        flags = {
            "raw_pdf_anchor": verified,
            "parsed_page_anchor": bool(verified and trace["parsed_page_anchor"]),
            "parsed_unit_anchor": bool(verified and trace["parsed_unit_anchor"]),
            "indexed_chunk_anchor": bool(verified and row["evidence_in_index"]),
            "fused_pool_anchor": bool(verified and trace["fused_ranks"]),
            "rank_input_anchor": bool(verified and trace["rank_input_anchor"]),
            "top5_anchor": bool(verified and row["evidence_rank"]),
        }
        cases.append(
            {
                "document": filename,
                "sha256": sha256(pdfs / filename),
                "page": page,
                "section": section,
                "query": question,
                "anchor": anchor,
                "parser_used": trace["parser_used"],
                "source_anchor_verified": verified,
                "evidence_rank": row["evidence_rank"] if verified else 0,
                "section_located": bool(row["section_located"]) if verified else False,
                "fused_evidence_rank": min(trace["fused_ranks"], default=0) if verified else 0,
                "rank_input_budget": trace["rank_input_budget"],
                "rerank_candidates": trace["rerank_candidates"],
                "stages": flags,
                "earliest_loss": earliest(flags),
            }
        )
    verified_cases = [case for case in cases if case["source_anchor_verified"]]
    return {
        "parser": parser,
        "parser_used": expected,
        "embedder": "mock-hash-384",
        "known_document": True,
        "rerank_candidates": sorted({case["rerank_candidates"] for case in cases}),
        "rank_input_budget": sorted({case["rank_input_budget"] for case in cases}),
        "retrieval_metrics_verified": summarize(
            [row for row, case in zip(rows, cases, strict=True) if case["source_anchor_verified"]]
        ),
        "verified_items": len(verified_cases),
        "earliest_loss_verified": dict(Counter(case["earliest_loss"] for case in verified_cases)),
        "cases": cases,
    }


def compare(left: dict, right: dict) -> dict:
    order = [*STAGES, "none"]
    paired = []
    for a, b in zip(left["cases"], right["cases"], strict=True):
        if (a["document"], a["query"]) != (b["document"], b["query"]):
            raise RuntimeError("parser arms are not paired")
        if not a["source_anchor_verified"]:
            relation = "source_anchor_absent"
        else:
            delta = order.index(b["earliest_loss"]) - order.index(a["earliest_loss"])
            relation = "same" if delta == 0 else "docling_later" if delta > 0 else "docling_earlier"
        paired.append(
            {
                "document": a["document"],
                "sha256": a["sha256"],
                "query": a["query"],
                "pymupdf_earliest_loss": a["earliest_loss"],
                "docling_earliest_loss": b["earliest_loss"],
                "pymupdf_top5": a["stages"]["top5_anchor"],
                "docling_top5": b["stages"]["top5_anchor"],
                "relation": relation,
            }
        )
    verified = [item for item in paired if item["relation"] != "source_anchor_absent"]
    result = {
        "verified_items": len(verified),
        "relation_counts": dict(Counter(item["relation"] for item in verified)),
        "items": paired,
    }
    if verified:
        document_ids = {
            name: index for index, name in enumerate(sorted({item["document"] for item in verified}))
        }
        groups = np.array([document_ids[item["document"]] for item in verified])
        differences = np.array([
            float(item["docling_top5"]) - float(item["pymupdf_top5"]) for item in verified
        ])
        result["top5_paired_difference"] = {
            "estimate": float(differences.mean()),
            "ci95": bootstrap_differences(differences, groups).tolist(),
            "cluster": "document",
            "draws": BOOTSTRAP_DRAWS,
            "seed": SEED,
        }
    return result


async def collect(args: argparse.Namespace) -> dict:
    fixture, hashes = load_inputs(args.pdfs, args.fixture, args.hashes)
    pages = source_pages(args.pdfs, fixture)
    missing = [
        {"document": case[0], "page": case[1], "query": case[3], "anchor": case[4]}
        for case in fixture["cases"]
        if not source_has_anchor(pages, case)
    ]
    result = {
        "fixture_sha256": sha256(args.fixture),
        "pdf_sha256": hashes,
        "questions": len(fixture["cases"]),
        "documents": len(fixture["documents"]),
        "source_anchors_verified": len(fixture["cases"]) - len(missing),
        "source_anchor_missing": missing,
        "embedder": "mock-hash-384",
        "known_document": True,
        "pymupdf_version": pymupdf.version[0] if isinstance(pymupdf.version, tuple) else str(pymupdf.version),
        "docling_version": version("docling") if is_docling_installed() else None,
        "stages": list(STAGES),
    }
    run_docling = args.parser in {"both", "docling"} and is_docling_installed()
    run_pymupdf = args.parser in {"both", "pymupdf"}
    if args.parser in {"both", "docling"} and not is_docling_installed():
        result["docling_blocked"] = "docling is not installed in this interpreter"
    if run_pymupdf:
        result["pymupdf"] = await run_parser(args.pdfs, fixture, pages, "pymupdf")
    if run_docling:
        result["docling"] = await run_parser(args.pdfs, fixture, pages, "docling")
        if run_pymupdf:
            result["comparison"] = compare(result["pymupdf"], result["docling"])
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdfs", type=Path, default=DEFAULT_PDFS)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--hashes", type=Path, default=DEFAULT_HASHES)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parser", choices=("both", "pymupdf", "docling"), default="both")
    args = parser.parse_args()
    result = asyncio.run(collect(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = {
        "verified": result["source_anchors_verified"],
        "missing": len(result["source_anchor_missing"]),
        "pymupdf_earliest": result.get("pymupdf", {}).get("earliest_loss_verified"),
        "docling_blocked": result.get("docling_blocked"),
        "comparison": result.get("comparison", {}).get("relation_counts"),
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if result.get("docling_blocked"):
        print("Install the Docling extra or use a Docling deployment image.", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
