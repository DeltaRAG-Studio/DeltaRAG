"""Compare full, incremental and retry parsing with real Docling or MinerU weights."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
from collections import Counter, defaultdict
from dataclasses import replace
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from mineru_pdf_eval import MinerUEvaluationParser
from run_cross_page_reuse import public_pdf
from run_stage0 import ROOT, config
from stage0_corpus import Revision, controlled_revisions

from deltarag.engine.service import DeltaRAGService
from deltarag.parsers import docling_parser


def snapshot(parsed) -> dict:
    payloads, locators = [], []
    for unit in parsed.units:
        key = (unit.modality, unit.exact_hash, sha256(unit.text_content.encode()).hexdigest())
        box = None if unit.bbox is None else tuple(unit.bbox.model_dump().values())
        payloads.append(key)
        locators.append((*key, unit.page_num, unit.section_path, box))
    directory = []

    def visit(nodes):
        for node in nodes:
            directory.append((node.section_path, node.page_num, node.level, node.node_hash))
            visit(node.children)

    visit(parsed.toc_tree)
    return {
        "chunks": payloads,
        "citations": locators,
        "directory": directory,
        "directory_locations": [node[:3] for node in directory],
    }


def compare(reference: dict, other: dict) -> dict:
    result = {}
    for key, values in reference.items():
        want, got = Counter(values), Counter(other[key])
        result[key] = {
            "full_count": len(values),
            "actual_count": len(other[key]),
            "missing": (want - got).total(),
            "unexpected": (got - want).total(),
            "order_equal": values == other[key],
        }
    return result


def citation_field_differences(reference: dict, other: dict) -> dict[str, int]:
    """Attribute exact locator disagreements where the indexed payload is unique on both sides."""
    before, after = defaultdict(list), defaultdict(list)
    for snapshot, groups in ((reference, before), (other, after)):
        for citation in snapshot["citations"]:
            groups[citation[:3]].append(citation[3:])
    differences: Counter[str] = Counter()
    for key, locators in before.items():
        candidates = after.get(key, [])
        if len(locators) != 1 or len(candidates) != 1:
            continue
        differences["unique_payload_pairs"] += 1
        for field, old, new in zip(
            ("page_num", "section_path", "bbox"), locators[0], candidates[0], strict=True
        ):
            differences[field] += old != new
    return dict(differences)


def parse(parser, revision: Revision, title: str, mode: str, old: dict | None) -> tuple[dict, dict]:
    engine = parser._parse_with_docling_sdk
    guard = docling_parser.requires_full_parse
    calls = []
    decisions = []

    def timed_engine(path, ranges, **kwargs):
        started = perf_counter()
        outcome = engine(path, ranges, **kwargs)
        calls.append({"ranges": ranges, "ms": round((perf_counter() - started) * 1_000, 3)})
        return outcome

    def guard_with_probe(*args, **kwargs):
        actual = guard(*args, **kwargs)
        decisions.append(actual)
        return actual or mode == "forced_retry"

    with (
        patch.object(parser, "_parse_with_docling_sdk", new=timed_engine),
        patch.object(docling_parser, "requires_full_parse", new=guard_with_probe),
    ):
        started = perf_counter()
        result = parser.parse_file(revision.path, title=title, **(old or {}))
        elapsed = round((perf_counter() - started) * 1_000, 3)
    if not calls and result.pages_skipped != result.pages_total:
        raise RuntimeError(f"{mode} did not invoke a real backend")
    invalid = [
        unit
        for unit in result.units
        if unit.page_num is None or not 1 <= unit.page_num <= result.pages_total
    ]
    checks = []
    for marker, page in revision.anchors:
        pages = sorted({unit.page_num for unit in result.units if marker in unit.text_content})
        checks.append(
            {"marker": marker, "expected": [page], "observed": pages, "passed": pages == [page]}
        )
    for marker in revision.absent:
        found = any(marker in unit.text_content for unit in result.units)
        checks.append({"marker": marker, "expected": [], "passed": not found})
    return {
        "mode": mode,
        "elapsed_ms": elapsed,
        "pages": result.pages_total,
        "pages_skipped": result.pages_skipped,
        "native_calls": calls,
        "natural_guard_decisions": decisions,
        "out_of_bounds_citations": len(invalid),
        "units_with_bbox": sum(unit.bbox is not None for unit in result.units),
        "source_checks": checks,
    }, snapshot(result)


async def evaluate(
    directory: Path, backend: str, name: str, revisions: list[Revision], repeat: int
):
    cfg = config(directory, "incremental")
    cfg.parser.ocr_fallback = "off"
    service = DeltaRAGService(cfg)
    parser = service.parser
    if backend == "mineru":
        parser = MinerUEvaluationParser(cfg.parser)
        service.parser = service.diff_engine.parser = parser
    await service.start()
    try:
        draft, final = revisions
        started = perf_counter()
        receipt = await service.upsert_file(
            collection_name="default", external_id=name, file_path=draft.path, title=name
        )
        cold_draft_ms = round((perf_counter() - started) * 1_000, 3)
        lineage = await service.storage.get_lineage(receipt.lineage_id)
        chunks = await service.storage.get_chunks_for_version(receipt.lineage_id, receipt.version)
        assert lineage is not None and lineage.page_fingerprints and chunks
        old = {"prev_page_fingerprints": lineage.page_fingerprints, "prev_active_chunks": chunks}
        result = {"cold_draft_write_ms": cold_draft_ms, "trials": []}
        for index in range(repeat):
            full, reference = parse(parser, final, name, "full", None)
            incremental, snapshot_incremental = parse(parser, final, name, "incremental", old)
            incremental["comparison"] = compare(reference, snapshot_incremental)
            incremental["citation_field_differences"] = citation_field_differences(
                reference, snapshot_incremental
            )
            trial = {"repeat": index + 1, "full": full, "incremental": incremental}
            if incremental["natural_guard_decisions"] == [False]:
                forced, outcome = parse(parser, final, name, "forced_retry", old)
                if len(forced["native_calls"]) != 2:
                    raise RuntimeError(
                        "Forced retry did not execute the full backend a second time"
                    )
                forced["comparison"] = compare(reference, outcome)
                forced["citation_field_differences"] = citation_field_differences(
                    reference, outcome
                )
                trial["forced_retry"] = forced
            result["trials"].append(trial)
            print(f"{backend}/{name} ({index + 1}/{repeat}): {json.dumps(trial)}", flush=True)
        return result
    finally:
        await service.stop()


async def run(args, root: Path):
    colpali = [public_pdf(args.data, f"2407.01449v{n}") for n in (1, 2)]
    colpali[1] = replace(colpali[1], anchors=(("Web-Crawler.", 12),))
    workloads = {
        "colpali": colpali,
        "localized_numeric": controlled_revisions(root / "synthetic")[:2],
    }
    report = {
        "backend": args.backend,
        "backend_version": version(args.backend),
        "torch": version("torch"),
        "platform": platform.platform(),
        "region_ocr": "off",
        "workloads": {},
    }
    if args.backend == "docling" and not docling_parser.is_docling_installed():
        raise RuntimeError("Install Docling before running this benchmark")
    with patch.object(docling_parser, "is_docling_installed", return_value=True):
        for name in args.workloads:
            revisions = workloads[name]
            result = await evaluate(root / name, args.backend, name, revisions, args.repeat)
            result["inputs"] = [
                {"name": item.path.name, "sha256": sha256(item.path.read_bytes()).hexdigest()}
                for item in revisions
            ]
            report["workloads"][name] = result
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend", required=True, choices=("docling", "mineru"))
    cli.add_argument("--data", type=Path, default=ROOT / "datasets" / "livingdocbench")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--repeat", type=int, default=1)
    cli.add_argument(
        "--workloads",
        nargs="+",
        choices=("colpali", "localized_numeric"),
        default=["colpali", "localized_numeric"],
    )
    args = cli.parse_args()
    if args.repeat < 1:
        cli.error("--repeat must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="deltarag-real-layout-") as directory:
        asyncio.run(run(args, Path(directory)))


if __name__ == "__main__":
    main()
