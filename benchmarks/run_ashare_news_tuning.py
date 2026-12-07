"""Replay a frozen A-share benchmark on a disposable copy of one index."""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from run_ashare_quote_increment import anchor_state, evaluate, ingest, read_rows, save, sha

from deltarag.config import DailyQuotesConfig, DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


def clone_database(src: Path, dst: Path) -> None:
    dst.mkdir(exist_ok=False, parents=True)
    filename = "deltarag-evaluation.db"
    with (
        closing(sqlite3.connect((src / filename).as_uri() + "?mode=ro", uri=True)) as initial,
        closing(sqlite3.connect(dst / filename)) as target,
    ):
        initial.backup(target)
    shutil.copytree(src / "blobs", dst / "blobs")


def config(out, seed, catalog=None):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(out / "deltarag-evaluation.db")
    cfg.storage.cas_dir = str(out / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.model = "ashare-mock-vl-1024"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    cfg.models.llm.provider = "none"
    cfg.daily_quotes = DailyQuotesConfig(
        database=str(seed / "quotes-increment.sqlite"), document_index=str(catalog) if catalog else None,
        tenant_id="default", collection="ashare",
    )
    return cfg


async def run(args):
    seed, base, out = (p.resolve() for p in (args.seed, args.base, args.out))
    idx = args.index.resolve() if args.index is not None else seed
    if args.phase == "evaluate" and (not args.label or not args.split):
        raise SystemExit("evaluation needs --label and --split")
    if args.phase == "prepare" and args.additional is None:
        raise SystemExit("incremental preparation needs --additional")
    clone_database(idx, out)
    svc = DeltaRAGService(config(out, seed, args.catalog))
    await svc.start()
    try:
        origin = json.loads((seed / "baseline_lineages.json").read_bytes())
        assert len(origin) == 3098 and await anchor_state(svc, origin) == origin
        if args.phase == "prepare":
            docs = read_rows(args.additional)
            data = await ingest(svc, docs, "additional source documents")
            assert await anchor_state(svc, origin) == origin
            save(out / "preparation.json", {"result": data, "input_sha256": sha(args.additional)})
            return
        file = base / "queries.jsonl" if args.split == "original" else seed / "history_queries.jsonl"
        expected = json.loads((base / "metrics.json").read_bytes())["sha256"]
        assert sha(base / "queries.jsonl") == expected["queries.jsonl"] and sha(base / "qrels.tsv") == expected["qrels.tsv"]
        dataset = read_rows(file)
        assert len(dataset) == (114 if args.split == "original" else 80)
        label = f"{args.label}_{args.split}"
        await evaluate(svc, dataset, out, label)
        assert await anchor_state(svc, origin) == origin
        save(out / "evidence.json", {"query_file": str(file), "query_sha256": sha(file), "query_count": len(dataset),
                                     "catalog_sha256": sha(args.catalog) if args.catalog else None,
                                     "baseline_documents_unchanged": len(origin), "label": label})
    finally:
        await svc.stop()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("prepare", "evaluate"))
    p.add_argument("--base", required=True, type=Path)
    p.add_argument("--seed", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--index", type=Path)
    p.add_argument("--additional", type=Path)
    p.add_argument("--catalog", type=Path)
    p.add_argument("--split", choices=("original", "history"))
    p.add_argument("--label")
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
