"""Run isolated full-rebuild, full-parse cached and incremental baselines."""

import argparse
import asyncio
import json
import platform
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stage0_checks import (
    COLLECTION,
    FUTURE_START,
    VALID_START,
    archive_checks,
    check,
    compare_snapshots,
    recovery_probe,
    retroactive_checks,
    signature,
    source_checks,
)
from stage0_corpus import (
    DOCUMENT,
    PROTECTED,
    PUBLIC_PDFS,
    TITLE,
    Revision,
    controlled_revisions,
    public_revisions,
)
from stage0_public_checks import public_temporal_checks
from stage0_summary import print_summary

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import DiffReceipt
from deltarag.providers.base import ModalInput

STRATEGIES = ("rebuild", "parse_cache", "incremental")
ROOT = Path(__file__).resolve().parent


def config(directory: Path, strategy: str) -> DeltaRAGConfig:
    directory.mkdir()
    cfg = DeltaRAGConfig()
    cfg.lab.search_model_cache = False  # Keep historical provider-input counts reproducible.
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(directory / "index.db")
    cfg.storage.cas_dir = str(directory / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.model = "stage0-mock-vl"
    cfg.models.reranker.provider = "none"
    cfg.parser.enable_page_skip = strategy == "incremental"
    return cfg


async def upsert(
    svc: DeltaRAGService,
    strategy: str,
    path: Path,
    valid_from: datetime,
    title: str = TITLE,
) -> DiffReceipt:
    if strategy != "rebuild":
        return await svc.upsert_file(
            collection_name=COLLECTION,
            external_id=DOCUMENT,
            title=title,
            file_path=path,
            valid_from=valid_from,
        )
    collection = await svc.ensure_collection(COLLECTION)
    # Trigger the engine's full-replacement branch with a temporary embedder name.
    # Mock vectors ignore model_name, and the stored collection binding stays real so
    # commit_delta still checks the production embedding guard. A plain rebuild has no
    # cross-version similarity alignment or persistent embedding cache.
    with (
        patch.object(svc.embedder, "model_name", "stage0-rebuild-sentinel"),
        patch.object(svc.storage, "get_cached_embeddings", return_value={}),
        patch.object(svc.storage, "put_cached_embeddings", return_value=None),
        patch.object(svc.diff_engine, "_two_stage_evolution_align", return_value=({}, [])),
    ):
        return await svc.diff_engine.upsert(
            collection=collection,
            external_id=DOCUMENT,
            title=title,
            file_path=path,
            valid_from=valid_from,
        )


async def measured_upsert(
    svc: DeltaRAGService,
    strategy: str,
    path: Path,
    valid_from: datetime,
    title: str = TITLE,
) -> tuple[DiffReceipt, float, list[list[ModalInput]]]:
    original = svc.embedder.embed_items
    batches: list[list[ModalInput]] = []

    async def counted(items: list[ModalInput]) -> list[list[float]]:
        batches.append(items)
        return await original(items)

    with patch.object(svc.embedder, "embed_items", new=counted):
        start = time.perf_counter()
        receipt = await upsert(svc, strategy, path, valid_from, title)
        elapsed = (time.perf_counter() - start) * 1000
    return receipt, elapsed, batches


async def run_strategy(
    directory: Path,
    strategy: str,
    revisions: Sequence[Revision],
    *,
    controlled: bool,
    title: str = TITLE,
) -> tuple[list[dict], list[dict], dict[str, Counter]]:
    svc = DeltaRAGService(config(directory, strategy))
    await svc.start()
    rows: list[dict] = []
    checks: list[dict] = []
    snapshots: dict[str, Counter] = {}
    receipts = []
    visual_hashes = {}
    try:
        if controlled:
            canary = await svc.upsert_text(
                collection_name=COLLECTION,
                external_id="canary.md",
                text_content=f"# Canary\n\n{PROTECTED} identifies an unrelated document.",
            )
        for index, revision in enumerate(revisions):
            valid_from = (
                FUTURE_START
                if revision.name == "scheduled"
                else (VALID_START + timedelta(days=index))
            )
            receipt, elapsed, batches = await measured_upsert(
                svc,
                strategy,
                revision.path,
                valid_from,
                title,
            )
            receipts.append(receipt)
            summary = receipt.summary
            chunks = await svc.storage.get_chunks_for_version(receipt.lineage_id, receipt.version)
            snapshots[revision.name] = Counter(signature(c) for c in chunks)
            figure_page = 10 if index < 2 else None
            visual_hashes[revision.name] = {
                c.exact_hash
                for c in chunks
                if c.page_num == figure_page and c.modality == "visual_region"
            }
            rows.append(
                {
                    "case": revision.name,
                    "pages_total": summary.pages_total,
                    "pages_parsed": summary.pages_total - summary.pages_skipped,
                    "pages_skipped": summary.pages_skipped,
                    "chunks": len(chunks),
                    "embed_batch_calls": len(batches),
                    "embed_items": sum(map(len, batches)),
                    "embed_visual_items": sum(
                        bool(item.image_bytes) for batch in batches for item in batch
                    ),
                    "generation_tokens_reported": summary.llm_tokens_used,
                    "receipt_stage_ms": summary.timings.model_dump(),
                    "wall_ms": round(elapsed, 2),
                }
            )
            checks.extend(source_checks(revision, chunks))
            if strategy != "incremental":
                checks.append(check(f"{revision.name}: full parse", summary.pages_skipped == 0))
            if strategy == "rebuild":
                checks.append(
                    check(
                        f"{revision.name}: full replacement",
                        summary.reused == summary.shifted == 0
                        and summary.inserted == summary.total_new_units == len(chunks)
                        and sum(map(len, batches)) >= len({c.exact_hash for c in chunks}),
                    )
                )
        if controlled:
            old, new = visual_hashes["initial"], visual_hashes["numeric-and-vector-edit"]
            checks.append(
                check(
                    "vector-only chart change: invalidate existing image",
                    bool(old and new) and old.isdisjoint(new),
                    previous_hash_count=len(old),
                    revised_hash_count=len(new),
                )
            )
            checks.extend(await archive_checks(svc, receipts, datetime.now(UTC)))
            checks.extend(await retroactive_checks(svc))
            untouched = await svc.get_document_by_external_id(COLLECTION, "canary.md")
            checks.append(
                check(
                    "other document keeps original version and commit time",
                    untouched is not None
                    and untouched.current_version == canary.version
                    and untouched.updated_at == canary.committed_at,
                )
            )
        else:
            checks.extend(await public_temporal_checks(svc, *receipts))
    finally:
        await svc.stop()
    return rows, checks, snapshots


async def run(
    args: argparse.Namespace,
    directory: Path,
    *,
    datasets: Path = ROOT / "datasets",
    local_only: bool = False,
) -> dict:
    workloads = {"controlled": controlled_revisions(directory / "fixtures")}
    if args.public:
        for standard in PUBLIC_PDFS:
            workload = "public" if standard == "fips203" else f"public-{standard}"
            workloads[workload] = public_revisions(
                datasets / "stage0", standard, local_only=local_only
            )
    report = {
        "environment": {
            "python": platform.python_version(),
            "pymupdf": version("pymupdf"),
            "platform": platform.platform(),
            "storage": "sqlite",
            "parser": "pymupdf-fallback",
            "embedding": "stage0-mock-vl",
            "reranker": "none",
            "repeat": args.repeat,
        },
        "inputs": {
            name: [
                {
                    "case": r.name,
                    "file": r.path.name,
                    "sha256": sha256(r.path.read_bytes()).hexdigest(),
                    "anchors": r.anchors,
                    "absent": r.absent,
                }
                for r in revisions
            ]
            for name, revisions in workloads.items()
        },
        "measurements": [],
        "checks": [],
    }
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
        for repeat in range(args.repeat):
            rotation = (
                STRATEGIES[repeat % len(STRATEGIES) :] + STRATEGIES[: repeat % len(STRATEGIES)]
            )
            for workload, revisions in workloads.items():
                latest = {}
                for strategy in rotation:
                    rows, checks, snapshots = await run_strategy(
                        directory / f"{workload}-{repeat}-{strategy}",
                        strategy,
                        revisions,
                        controlled=workload == "controlled",
                        title=TITLE
                        if workload == "controlled"
                        else revisions[0].path.stem.split("-")[0].upper(),
                    )
                    scope = {"workload": workload, "strategy": strategy, "repeat": repeat + 1}
                    report["measurements"].extend(row | scope for row in rows)
                    report["checks"].extend(row | scope for row in checks)
                    latest[strategy] = snapshots
                    print(
                        f"Completed {workload}/{strategy} ({repeat + 1}/{args.repeat})", flush=True
                    )
                for strategy in STRATEGIES[1:]:
                    for case, reference in latest["rebuild"].items():
                        result = compare_snapshots(
                            f"{case}: content and citations match full parse",
                            reference,
                            latest[strategy][case],
                        )
                        report["checks"].append(
                            result
                            | {
                                "workload": workload,
                                "strategy": strategy,
                                "repeat": repeat + 1,
                            }
                        )
        recovery = await recovery_probe(config(directory / "recovery", "incremental"))
        report["checks"].extend(
            item | {"workload": "failure", "strategy": "incremental", "repeat": 1}
            for item in recovery
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--public", action="store_true", help="Include pinned FIPS 203–205 PDFs.")
    parser.add_argument(
        "--strict", action="store_true", help="Return exit code 1 for failed checks."
    )
    parser.add_argument("--output", type=Path, default=ROOT / "runs" / "stage0.json")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    with TemporaryDirectory(prefix="deltarag-stage0-") as directory:
        report = asyncio.run(run(args, Path(directory)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    failures = print_summary(report, args.output)
    return int(args.strict and failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
