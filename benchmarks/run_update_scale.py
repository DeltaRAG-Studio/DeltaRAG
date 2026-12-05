"""Measure a fixed PDF revision as the number of unrelated documents grows."""

import argparse
import asyncio
import json
import platform
from collections import Counter
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from run_stage0 import config, measured_upsert, upsert
from stage0_checks import COLLECTION, VALID_START, signature, source_checks
from stage0_corpus import controlled_revisions

from deltarag.engine.service import DeltaRAGService


async def measure(directory, revisions, background_size, strategy):
    svc = DeltaRAGService(config(directory, strategy))
    await svc.start()
    try:
        for index in range(background_size):
            await svc.upsert_text(
                collection_name=COLLECTION,
                external_id=f"background/{index}.md",
                text_content=f"# Inventory record {index}\n\nUnrelated inventory entry INV-{index:05d}.",
            )
        initial, revised = revisions
        before = await upsert(svc, strategy, initial.path, VALID_START)
        old = await svc.storage.get_chunks_for_version(before.lineage_id, before.version)
        after, elapsed, batches = await measured_upsert(
            svc, strategy, revised.path, VALID_START + timedelta(days=1)
        )
        chunks = await svc.storage.get_chunks_for_version(after.lineage_id, after.version)
        history = await svc.storage.get_chunks_for_version(before.lineage_id, before.version)
        checks = source_checks(initial, history) + source_checks(revised, chunks)
        if not all(check["passed"] for check in checks):
            raise AssertionError(checks)
        if Counter(map(signature, old)) != Counter(map(signature, history)):
            raise AssertionError("The update changed its historical snapshot")
        collection = await svc.get_collection(COLLECTION)
        if collection is None or collection.document_count != background_size + 1:
            raise AssertionError("Background documents were not retained")
        fingerprint = sha256(repr(sorted(map(signature, chunks), key=repr)).encode()).hexdigest()
        return {
            "background_documents": background_size,
            "strategy": strategy,
            "elapsed_ms": round(elapsed, 2),
            "pages_parsed": after.summary.pages_total - after.summary.pages_skipped,
            "embed_items": sum(map(len, batches)),
            "source_checks": len(checks),
            "timings_ms": after.summary.timings.model_dump(),
            "snapshot_sha256": fingerprint,
        }
    finally:
        await svc.stop()


async def run(args):
    measurements = []
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        revisions = controlled_revisions(root / "corpus")[:2]
        for size in args.background:
            for repeat in range(args.repeats):
                strategies = ("parse_cache", "incremental")
                if repeat % 2:
                    strategies = strategies[::-1]
                for strategy in strategies:
                    directory = root / f"{size}-{strategy}-{repeat}"
                    result = await measure(directory, revisions, size, strategy)
                    measurements.append(result)
    if len({row["snapshot_sha256"] for row in measurements}) != 1:
        raise AssertionError("Revised snapshots differ across the scale experiment")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "measurements": measurements,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for size in args.background:
        for strategy in ("parse_cache", "incremental"):
            runs = [
                row
                for row in measurements
                if row["background_documents"] == size and row["strategy"] == strategy
            ]
            print(
                f"{size:>5} {strategy:<12} "
                f"pages={runs[0]['pages_parsed']} embeds={runs[0]['embed_items']} "
                f"median={median(row['elapsed_ms'] for row in runs):.2f} ms"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--background", nargs="+", type=int, default=[0, 100, 1000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/runs/update-scale.json"))
    cli = parser.parse_args()
    if cli.repeats < 1 or any(size < 0 for size in cli.background):
        parser.error("Background sizes must be nonnegative and repetitions must be positive.")
    asyncio.run(run(cli))
