"""Isolate why the incremental arm parses the same PDF more slowly.

The repeat runs show one family where the incremental arm's parse step is consistently 1.76x the
rebuild arm's on the *same new PDF* (49.3 s against 28.1 s, coefficient of variation 0.002, so not
noise). `parse_ms` covers exactly one call to the parser, and the only difference between the two
calls is what the incremental path hands over: the previous edition's page fingerprints and its
active chunk list, both used by page skipping.

This probe measures that call directly, in alternating order, under three conditions: nothing
from the previous edition; page fingerprints only; fingerprints plus the previous chunk list. It
answers whether the overhead is the parser's page-skip bookkeeping or the storage side, which is
the difference between a fixable hot loop and a database tuning question.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
sys.path.insert(0, str(BENCH))

from deltarag.engine.service import DeltaRAGService
from deltarag.parsers.page_skip import compute_pdf_page_fingerprints

DATASETS = ROOT / "benchmarks/datasets/livingdocbench-intake"
FAMILIES = {
    "riscv-isa-unprivileged": ("riscv-unprivileged-20240411.pdf", "riscv-unprivileged-20260120.pdf"),
    "nist-sp800-53-controls": ("nist-sp800-53-r4.pdf", "nist-sp800-53-r5.pdf"),
    "nist-sp800-63-digital-identity": ("nist-sp800-63-3.pdf", "nist-sp800-63-4.pdf"),
    "ich-q9-r1-corrigenda": ("ich-q9-r1-2023_0126.pdf", "ich-q9-r1-2025_0115.pdf"),
}
OUT = ROOT / "benchmarks/evidence/exp9-timing-repeats-2026-12-12"


def _synthetic_chunks(chunks: int) -> list:
    """A previous-edition chunk list shaped like the real one, without opening a database.

    Only the attributes the page-skip carry-forward reads are set: page, hash, modality, text and
    section. Using a plain object keeps the probe independent of the storage schema.
    """
    from types import SimpleNamespace

    return [SimpleNamespace(
        page_num=index % 600 + 1, exact_hash=f"{index:064d}", modality="text",
        text_content="x" * 200, section_path=f"section {index // 8}",
        chunk_index=index, version=1, blob_uri=None, hi_res_blob_uri=None,
        bbox=None, perceptual_hash=None, reading_order=index % 10,
    ) for index in range(chunks)]


def measure(family: str, repeats: int) -> dict:
    v1_name, v2_name = FAMILIES[family]
    v1, v2 = DATASETS / v1_name, DATASETS / v2_name
    service = DeltaRAGService.__new__(DeltaRAGService)
    from deltarag.config import ParserConfig
    from deltarag.parsers.factory import create_parser

    service.parser = create_parser(ParserConfig())
    fingerprints = compute_pdf_page_fingerprints(v1)
    chunks = _synthetic_chunks(13000)
    conditions = {
        "no_previous": {},
        "fingerprints": {"prev_page_fingerprints": fingerprints},
        "fingerprints_and_chunks": {"prev_page_fingerprints": fingerprints,
                                    "prev_active_chunks": chunks},
    }
    samples: dict[str, list[float]] = {name: [] for name in conditions}
    pages = 0
    for round_index in range(repeats):
        order = list(conditions) if round_index % 2 == 0 else list(reversed(conditions))
        for name in order:
            started = time.perf_counter()
            result = service.parser.parse_file(v2, title="probe", **conditions[name])
            elapsed = time.perf_counter() - started
            samples[name].append(round(elapsed, 3))
            pages = len({unit.page_num for unit in result.units})
    return {
        "family": family,
        "pages": pages,
        "seconds": {name: sorted(values) for name, values in samples.items()},
        "median": {name: sorted(values)[len(values) // 2] for name, values in samples.items()},
        "ratio_vs_no_previous": {
            name: round(sorted(values)[len(values) // 2]
                        / sorted(samples["no_previous"])[len(samples["no_previous"]) // 2], 3)
            for name, values in samples.items()},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--families", nargs="*", default=["riscv-isa-unprivileged"])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=OUT / "parse-probe.json")
    args = parser.parse_args()
    results = [measure(family, args.repeats) for family in args.families]
    payload = {"schema_version": 1, "experiment": "exp9-parse-probe", "status": "draft_only",
               "formal_truth": False, "repeats": args.repeats, "families": results}
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for row in results:
        print(f"{row['family']:<32} pages={row['pages']:>4} "
              f"medians {row['median']} ratios {row['ratio_vs_no_previous']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
