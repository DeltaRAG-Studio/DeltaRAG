"""Measure the second PDF fingerprint scan caused by a section-context retry."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from run_cross_page_reuse import public_pdf
from run_stage0 import ROOT, config
from stage0_checks import signature
from stage0_corpus import Revision, controlled_revisions

from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, ParsedUnit
from deltarag.parsers import docling_parser
from deltarag.parsers.base import ParseResult

ARMS = ("full", "rescan_on_retry", "reuse_fingerprints")


def without_section(unit: ParsedUnit) -> tuple:
    snapshot = signature(unit)
    return (*snapshot[:2], *snapshot[3:])


def measure(
    parser: docling_parser.DoclingParser,
    revision: Revision,
    title: str,
    previous: dict[str, str],
    chunks: list[ChunkRecord],
    arm: str,
) -> tuple[ParseResult, dict]:
    fingerprint = docling_parser.compute_pdf_page_fingerprints
    prepare = parser._parse_fingerprinted_document
    parse = parser._parse_pdf_pymupdf_fallback
    fingerprints_ms = []
    layout_pages = []

    def timed_fingerprint(path, **kwargs):
        started = perf_counter()
        result = fingerprint(path, **kwargs)
        fingerprints_ms.append(round((perf_counter() - started) * 1_000, 3))
        return result

    def parse_under_baseline(path, ext, root, page_fps, old_fps=None, old_chunks=None):
        if arm == "rescan_on_retry" and old_fps is None:
            # Reproduce the prior retry: re-enter parse_file without previous state.
            # Restore prepare temporarily so the baseline retry cannot intercept itself.
            with patch.object(parser, "_parse_fingerprinted_document", new=prepare):
                return parser.parse_file(path, title=root)
        return prepare(path, ext, root, page_fps, old_fps, old_chunks)

    def record_layout(path, ranges, **kwargs):
        pages = len(kwargs["page_fingerprints"])
        layout_pages.append(
            pages if ranges is None else sum(end - start + 1 for start, end in ranges)
        )
        return parse(path, ranges, **kwargs)

    with (
        patch.object(docling_parser, "compute_pdf_page_fingerprints", new=timed_fingerprint),
        patch.object(parser, "_parse_fingerprinted_document", new=parse_under_baseline),
        patch.object(parser, "_parse_pdf_pymupdf_fallback", new=record_layout),
    ):
        started = perf_counter()
        output = parser.parse_file(
            revision.path,
            title=title,
            prev_page_fingerprints=None if arm == "full" else previous,
            prev_active_chunks=None if arm == "full" else chunks,
        )
        elapsed_ms = round((perf_counter() - started) * 1_000, 3)
    return output, {
        "arm": arm,
        "elapsed_ms": elapsed_ms,
        "fingerprint_ms_per_pass": fingerprints_ms,
        "layout_pages_per_pass": layout_pages,
        "pages_skipped": output.pages_skipped,
    }


async def evaluate(
    directory: Path, name: str, revisions: list[Revision], repeat: int
) -> tuple[list[dict], dict]:
    cfg = config(directory, "incremental")
    cfg.parser.ocr_fallback = "off"
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        draft, revised = revisions
        receipt = await service.upsert_file(
            collection_name="default", external_id=name, file_path=draft.path, title=name
        )
        lineage = await service.storage.get_lineage(receipt.lineage_id)
        chunks = await service.storage.get_chunks_for_version(receipt.lineage_id, receipt.version)
        assert lineage is not None and lineage.page_fingerprints
        previous = lineage.page_fingerprints
        parser = service.parser
        assert isinstance(parser, docling_parser.DoclingParser)
        # Warm up and independently obtain the reference snapshot.
        reference = parser.parse_file(revised.path, title=name)
        signatures = [signature(unit) for unit in reference.units]
        rows = []
        for index in range(repeat):
            offset = index % len(ARMS)
            for arm in ARMS[offset:] + ARMS[:offset]:
                outcome, row = measure(parser, revised, name, previous, chunks, arm)
                row.update(
                    repeat=index + 1,
                    indexed_units_equal=[signature(unit) for unit in outcome.units] == signatures,
                    toc_equal=outcome.toc_tree == reference.toc_tree,
                    page_manifest_equal=outcome.page_fingerprints == reference.page_fingerprints,
                )
                rows.append(row)
        # Inspect whether changing only section paths could have repaired the prior sparse output.
        with patch.object(docling_parser, "requires_full_parse", return_value=False):
            sparse = parser.parse_file(
                revised.path, title=name, prev_page_fingerprints=previous, prev_active_chunks=chunks
            )
        expected = Counter(map(without_section, reference.units))
        actual = Counter(map(without_section, sparse.units))
        probe = {
            "pages_skipped": sparse.pages_skipped,
            "missing_units_even_without_section": (expected - actual).total(),
            "unexpected_units_even_without_section": (actual - expected).total(),
        }
        return rows, probe
    finally:
        await service.stop()


async def run(root: Path, data: Path, repeat: int) -> dict:
    workloads = {
        "colpali": [public_pdf(data, f"2407.01449v{n}") for n in (1, 2)],
        "localized_numeric": controlled_revisions(root / "synthetic")[:2],
    }
    report = {
        "environment": {
            "python": platform.python_version(),
            "pymupdf": version("pymupdf"),
            "ocr": "off",
            "repeat": repeat,
        },
        "workloads": {},
    }
    with patch.object(docling_parser, "is_docling_installed", return_value=False):
        for name, revisions in workloads.items():
            rows, probe = await evaluate(root / name, name, revisions, repeat)
            report["workloads"][name] = {"trials": rows, "section_only_counterfactual": probe}
            print(f"Completed {name}", flush=True)
    return report


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repeat", type=int, default=6)
    cli.add_argument("--data", type=Path, default=ROOT / "datasets" / "livingdocbench")
    cli.add_argument("--output", type=Path, default=ROOT / "runs" / "pdf-fallback-cost.json")
    args = cli.parse_args()
    if args.repeat < 1:
        cli.error("--repeat must be positive")
    with TemporaryDirectory(prefix="deltarag-fallback-cost-") as directory:
        report = asyncio.run(run(Path(directory), args.data, args.repeat))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    trials = [row for workload in report["workloads"].values() for row in workload["trials"]]
    verified = sum(
        row["indexed_units_equal"] and row["toc_equal"] and row["page_manifest_equal"]
        for row in trials
    )
    print(f"{verified}/{len(trials)} equivalent to full parse; {args.output}")
    return int(verified != len(trials))


if __name__ == "__main__":
    raise SystemExit(main())
