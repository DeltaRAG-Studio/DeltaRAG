"""Measure exact text matches on dirty PDF pages and verify indexed citations."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.request import Request, urlopen

from run_stage0 import ROOT, config, measured_upsert
from stage0_checks import VALID_START, check, compare_snapshots, signature, source_checks
from stage0_corpus import Revision, controlled_revisions

from deltarag.engine.hasher import normalize_text
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord
from deltarag.parsers.page_skip import compute_page_reuse_plan, compute_pdf_page_fingerprints

ARXIV_PDFS = {
    "2312.10997v1": "c3a866efb9711bb2b25585fed1ac81fb26554528e4d2ab4afb50988947393090",
    "2312.10997v2": "e4a2e6886ffae9ca87b774498291336f8379bfbed00b5dfdb858a2f3b02d8f1c",
    "2407.01449v1": "ed6c9d8b90f74d34d7032bb7b05f0c6f3d5a48ec6ff5f47d8f082352bec8cafa",
    "2407.01449v2": "8c645bfe56ebb1d74f535841633000dbc7c117007a27a324906a1c0bbc3e1827",
}


def public_pdf(directory: Path, revision: str) -> Revision:
    path = directory / f"{revision}.pdf"
    if path.exists():
        data = path.read_bytes()
    else:
        request = Request(
            f"https://arxiv.org/pdf/{revision}", headers={"User-Agent": "DeltaRAG-Bench/1.0"}
        )
        with urlopen(request, timeout=45) as response:
            data = response.read()
    if sha256(data).hexdigest() != ARXIV_PDFS[revision]:
        raise ValueError(f"SHA-256 mismatch for {path}")
    if not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return Revision(revision, path)


def group_text(chunks: list[ChunkRecord]) -> dict[tuple[str, str], list[ChunkRecord]]:
    groups = defaultdict(list)
    for chunk in chunks:
        if chunk.modality == "text":
            groups[(chunk.exact_hash, normalize_text(chunk.text_content))].append(chunk)
    return groups


def text_matches(
    previous: list[ChunkRecord], current: list[ChunkRecord], reused_pages: dict[int, int]
) -> dict:
    """Count exact payload matches separately from one-to-one location matches."""
    old = group_text(previous)
    counts: Counter[str] = Counter()
    matches = []
    for key, current_chunks in group_text(current).items():
        candidates = old.get(key, [])
        for chunk in current_chunks:
            if chunk.page_num in reused_pages:
                continue
            counts["dirty_text_chunks"] += 1
            if not candidates:
                continue
            counts["exact_payload_matches"] += 1
            if len(candidates) != 1 or len(current_chunks) != 1:
                counts["ambiguous_occurrence"] += 1
                continue
            prior = candidates[0]
            differences = [
                field
                for field in ("page_num", "bbox", "section_path")
                if getattr(prior, field) != getattr(chunk, field)
            ]
            counts["unique_matches"] += 1
            counts["unique_with_changed_citation"] += bool(differences)
            counts["unique_with_changed_page"] += "page_num" in differences
            matches.append(
                {
                    "hash": chunk.exact_hash,
                    "old_page": prior.page_num,
                    "new_page": chunk.page_num,
                    "changed_fields": differences,
                }
            )
    names = (
        "dirty_text_chunks",
        "exact_payload_matches",
        "ambiguous_occurrence",
        "unique_matches",
        "unique_with_changed_citation",
        "unique_with_changed_page",
    )
    return {"counts": {name: counts[name] for name in names}, "unique_matches": matches}


async def ingest(
    directory: Path, strategy: str, revisions: list[Revision], title: str
) -> tuple[list[list[ChunkRecord]], dict, list[dict]]:
    from datetime import timedelta

    svc = DeltaRAGService(config(directory, strategy))
    snapshots = []
    checks = []
    await svc.start()
    try:
        for number, revision in enumerate(revisions):
            receipt, _, batches = await measured_upsert(
                svc, strategy, revision.path, VALID_START + timedelta(days=number), title
            )
            chunks = await svc.storage.get_chunks_for_version(receipt.lineage_id, receipt.version)
            snapshots.append(chunks)
            checks.extend(source_checks(revision, chunks))
            if number > 0:
                summary = receipt.summary
                metrics = {
                    "pages_total": summary.pages_total,
                    "pages_skipped": summary.pages_skipped,
                    "embedding_items": sum(map(len, batches)),
                }
        return snapshots, metrics, checks
    finally:
        await svc.stop()


async def evaluate(root: Path, title: str, revisions: list[Revision]) -> dict:
    before, after = (compute_pdf_page_fingerprints(item.path) for item in revisions)
    _, reused, shared = compute_page_reuse_plan(after, before)
    full, full_metrics, checks = await ingest(root / "full", "parse_cache", revisions, title)
    incremental, incremental_metrics, other_checks = await ingest(
        root / "incremental", "incremental", revisions, title
    )
    checks.extend(other_checks)
    for version, (reference, actual) in enumerate(zip(full, incremental, strict=True), 1):
        checks.append(
            compare_snapshots(
                f"version {version}: same content and citations as full parse",
                Counter(map(signature, reference)),
                Counter(map(signature, actual)),
            )
        )
    checks.extend(
        (
            check("full parse skips no pages", full_metrics["pages_skipped"] == 0),
            check(
                "indexed skips are bounded by the raw page plan",
                incremental_metrics["pages_skipped"] <= len(reused),
            ),
            check(
                "embedding work is equal",
                full_metrics["embedding_items"] == incremental_metrics["embedding_items"],
            ),
        )
    )
    return {
        "files": [
            {"name": item.path.name, "sha256": sha256(item.path.read_bytes()).hexdigest()}
            for item in revisions
        ],
        "draft_pages": len(before),
        "shared_distinct_block_hashes": len(shared),
        "page_mapping": reused,
        "full_parse_cached": full_metrics,
        "incremental": incremental_metrics,
        "text_on_dirty_pages": text_matches(*full, reused),
        "checks": checks,
    }


async def run(root: Path, data: Path) -> dict:
    control = controlled_revisions(root / "synthetic")
    groups = {
        "control-numeric": control[:2],
        "control-reflow": control[1:3],
        "rag-survey": [public_pdf(data, f"2312.10997v{n}") for n in (1, 2)],
        "colpali": [public_pdf(data, f"2407.01449v{n}") for n in (1, 2)],
    }
    result = {}
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
        for name, revisions in groups.items():
            location = root / name
            location.mkdir()
            result[name] = await evaluate(location, name, revisions)
            print(name, result[name]["text_on_dirty_pages"]["counts"], flush=True)
    return result


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=ROOT / "datasets" / "livingdocbench")
    cli.add_argument("--output", type=Path, default=ROOT / "runs" / "cross-page-reuse.json")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="deltarag-cross-page-") as directory:
        rows = asyncio.run(run(Path(directory), args.data))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = [item for row in rows.values() for item in row["checks"]]
    passed = sum(item["passed"] for item in checks)
    print(f"{passed}/{len(checks)} passed; {args.output}")
    return int(passed != len(checks))


if __name__ == "__main__":
    raise SystemExit(main())
