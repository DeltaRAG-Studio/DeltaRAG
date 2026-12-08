"""Compare incremental and full indexing on the pinned ICH Q9(R1) corrigendum pair."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from livingdocbench_acquired import DEFAULT_MANIFEST
from livingdocbench_registry import DATASETS, digest
from run_livingdocbench_acquired import _write
from run_stage0 import config, measured_upsert
from stage0_checks import COLLECTION

from deltarag.engine.service import DeltaRAGService
from deltarag.parsers.page_skip import compute_page_reuse_plan, compute_pdf_page_fingerprints

FAMILY = "ich-q9-r1-corrigenda"
VALID_TIMES = (datetime(2023, 1, 26, tzinfo=UTC), datetime(2025, 1, 15, tzinfo=UTC))
MOVE = "experience with manufacturing of a product"
CORRECTION = "15 january 2025"
CORRECTION_QUERY = "Minor typographical correction on page 19"
CASES = (
    ("historical_valid", 0, 1, 1),
    ("historical_tx", 1, 0, 1),
    ("corrected", 1, 1, 2),
)


def inputs() -> list[dict]:
    manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    return next(row["snapshots"] for row in manifest["families"] if row["family"] == FAMILY)


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def pdf_anchor_pages(path: Path) -> dict[str, list[int]]:
    pages: dict[str, list[int]] = {MOVE: [], CORRECTION: []}
    with pymupdf.open(path) as pdf:
        for i, page in enumerate(pdf, 1):
            body = normalized(page.get_text())
            for anchor, page_numbers in pages.items():
                if anchor in body:
                    page_numbers.append(i)
    return pages


def locations(chunks: list[dict], anchor: str) -> list[int]:
    return sorted({
        chunk["page_num"]
        for chunk in chunks
        if chunk["page_num"] is not None and anchor in normalized(chunk["text_content"])
    })


def page_reuse(paths: list[Path]) -> dict:
    old, new = (compute_pdf_page_fingerprints(path) for path in paths)
    dirty, matches, _ = compute_page_reuse_plan(new, old)
    return {"dirty_ranges": dirty, "matching_layout_pages": matches}


async def run_arm(root: Path, arm: str, paths: list[Path], raw: list[dict]) -> tuple[dict, dict]:
    svc = DeltaRAGService(config(root / arm, arm))
    revisions, observations, fingerprints = [], [], {}
    await svc.start()
    try:
        with (
            patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
            patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""),
        ):
            for path, valid in zip(paths, VALID_TIMES, strict=True):
                receipt, elapsed, batches = await measured_upsert(svc, arm, path, valid, "ICH Q9(R1)")
                revisions.append((receipt, {
                    "version": receipt.version,
                    "wall_ms": round(elapsed, 2),
                    "embedded_items": sum(map(len, batches)),
                    "diff": receipt.summary.model_dump(exclude={"timings"}),
                }))
        for label, valid_idx, tx_idx, expected in CASES:
            snapshot = {"at_time": VALID_TIMES[valid_idx], "at_tx_time": revisions[tx_idx][0].committed_at}
            tree = await svc.browse_doc_tree(
                collection_name=COLLECTION, lineage_id=revisions[0][0].lineage_id, **snapshot,
            )
            chunks = tree["chunks"]
            visible = {chunk["chunk_id"] for chunk in chunks}
            fingerprints[label] = Counter(
                (chunk["page_num"], chunk["modality"], chunk["section_path"], chunk["exact_hash"])
                for chunk in chunks
            )
            anchors = {anchor: locations(chunks, anchor) for anchor in (MOVE, CORRECTION)}
            queries = []
            for query, anchor in ((MOVE, MOVE), (CORRECTION_QUERY, CORRECTION)):
                result = await svc.search(
                    collection_name=COLLECTION, query=query, temporal_mode="point_in_time",
                    latency_mode="fast", historical_tree_boost=False, top_k=5, **snapshot,
                )
                hit_anchors = locations([hit.chunk.model_dump() for hit in result.hits], anchor)
                queries.append({
                    "query": query,
                    "hit_pages": [hit.chunk.page_num for hit in result.hits],
                    "anchor_pages": hit_anchors,
                    "expected_anchor_pages": raw[expected - 1][anchor],
                    "invisible_hits": sum(hit.chunk.chunk_id not in visible for hit in result.hits),
                })
            observations.append({
                "case": label, "version": tree["version"], "expected_version": expected,
                "indexed_chunks": len(chunks), "indexed_anchor_pages": anchors, "queries": queries,
                "version_and_location_match": tree["version"] == expected and anchors == raw[expected - 1],
            })
    finally:
        await svc.stop()
    return {"ingest": [metrics for _, metrics in revisions], "snapshots": observations}, fingerprints


async def compare(paths: list[Path], raw: list[dict]) -> dict:
    with TemporaryDirectory(prefix="deltarag-ich-q9-") as tmp:
        root = Path(tmp)
        rebuild, baseline = await run_arm(root, "rebuild", paths, raw)
        parse_cache, cached = await run_arm(root, "parse_cache", paths, raw)
        incremental, candidate = await run_arm(root, "incremental", paths, raw)
    parity = {
        arm: {
            label: {
                "rebuild_only": sum((baseline[label] - fingerprints[label]).values()),
                "arm_only": sum((fingerprints[label] - baseline[label]).values()),
            }
            for label, *_ in CASES
        }
        for arm, fingerprints in (("parse_cache", cached), ("incremental", candidate))
    }
    arms = {"rebuild": rebuild, "parse_cache": parse_cache, "incremental": incremental}
    snapshots = [row for arm in arms.values() for row in arm["snapshots"]]
    passed = (
        all(row["version_and_location_match"] for row in snapshots)
        and all(
            not query["invisible_hits"] and query["anchor_pages"] == query["expected_anchor_pages"]
            for row in snapshots for query in row["queries"]
        )
        and not any(count for arm in parity.values() for row in arm.values() for count in row.values())
    )
    return {"passed": passed, "snapshot_index_parity": parity, **arms}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() == Path(__file__).resolve():
        parser.error("The output must not overwrite the benchmark script")
    sources = inputs()
    paths = [args.datasets / item["path"] for item in sources]
    for path, source in zip(paths, sources, strict=True):
        if not path.is_file() or digest(path) != source["sha256"]:
            parser.error(f"Missing or mismatched PDF: {path}. See {source['source_url']}")
    raw = [pdf_anchor_pages(path) for path in paths]
    if raw != [{MOVE: [23], CORRECTION: []}, {MOVE: [24], CORRECTION: [2]}]:
        parser.error(f"Unexpected anchors in pinned PDFs: {raw!r}")
    report = {
        "family": FAMILY, "status": "draft_only", "parser": "PyMuPDF",
        "storage": "SQLite", "embedding": "mock", "inputs": sources, "raw_anchor_pages": raw,
        "layout_fingerprint_reuse_plan": page_reuse(paths),
        "scenario_valid_times_utc": [value.isoformat() for value in VALID_TIMES],
        **asyncio.run(compare(paths, raw)),
    }
    _write(args.output, report, DEFAULT_MANIFEST, args.datasets)
    print(f"ICH Q9(R1) corrigendum: {'PASS' if report['passed'] else 'FAIL'} ({args.output})")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
