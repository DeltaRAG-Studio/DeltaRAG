"""Run paired BEIR and ViDoRe experiments on complete candidate collections."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import httpx
from full_retrieval_queries import TOP_K, run_queries
from run_benchmarks import (
    DATASETS_DIR,
    doc_as_single_unit,
    load_beir_dataset,
    load_live_provider_config,
    make_isolated_service,
)
from run_vidore_official import download_official

from deltarag.models import TocNode
from deltarag.parsers.base import ParsedUnit, ParseResult

SIZES = {"scifact": (5183, 300), "nfcorpus": (3633, 323), "tatdqa": (277, 1663)}


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def visual_unit(page):
    page_num = int(page["page"]) if str(page["page"]).isdigit() else 1
    section = f"Financial Report Page {page['page']}"
    return ParseResult(
        units=[
            ParsedUnit(
                modality="visual_region",
                section_path=section,
                text_content="",
                image_bytes=Path(page["image_path"]).read_bytes(),
                page_num=page_num,
            )
        ],
        toc_tree=[
            TocNode(
                node_id=page["doc_id"],
                title=page["doc_id"],
                level=1,
                section_path=section,
                page_num=1,
                node_hash=page["doc_id"],
                chunk_count=1,
                visual_count=1,
            )
        ],
        source_format="pdf",
        pages_total=1,
    )


async def inputs(dataset):
    if dataset == "tatdqa":
        async with httpx.AsyncClient(timeout=120) as client:
            manifest = await download_official(client)
        pages = {page["doc_id"]: page for page in manifest["pages"]}
        queries = {q["query_id"]: q["query"] for q in manifest["queries"]}
        qrels = {q["query_id"]: {q["relevant_doc_id"]: 1} for q in manifest["queries"]}
        page_hashes = {key: digest(Path(page["image_path"])) for key, page in pages.items()}
        hashes = {
            "pages": hashlib.sha256(json.dumps(page_hashes, sort_keys=True).encode()).hexdigest(),
            "queries_and_qrels": hashlib.sha256(
                json.dumps([queries, qrels], sort_keys=True).encode()
            ).hexdigest(),
        }
        return pages, queries, qrels, hashes, page_hashes

    corpus, queries, qrels = load_beir_dataset(dataset)
    queries = {key: text for key, text in queries.items() if key in qrels}
    paths = ("corpus.jsonl", "queries.jsonl", "qrels/test.tsv")
    hashes = {name: digest(DATASETS_DIR / dataset / name) for name in paths}
    return corpus, queries, qrels, hashes, {}


def index_rows(path: Path, dataset: str):
    if not path.exists():
        return {}
    with sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) as conn:
        rows = conn.execute(
            """SELECT l.external_id, a.blob_uri, a.embed_status,
                      length(a.embedding), c.embed_provider, c.embed_model, c.embedding_dim
               FROM chunks_active a JOIN doc_lineages l ON a.lineage_id=l.lineage_id
               JOIN collections c ON a.collection_id=c.collection_id WHERE c.name=?""",
            (dataset,),
        ).fetchall()
    by_doc = {row[0]: row[1:] for row in rows}
    if len(rows) != len(by_doc):
        raise ValueError("Index contains more than one active chunk per document")
    return by_doc


def copy_visual_index(source, target, name, expected_hashes, model):
    rows = index_rows(source / "tatdqa_full.db", "vidore")
    if rows.keys() != expected_hashes.keys():
        raise ValueError("Archived visual index has different page IDs")
    for doc_id, (uri, status, size, provider, model_name, dim) in rows.items():
        if (status, size, provider, model_name, dim) != ("READY", model[2] * 4, *model):
            raise ValueError(f"Archived visual index has incompatible embedding for {doc_id}")
        if digest(source / uri) != expected_hashes[doc_id]:
            raise ValueError(f"Archived visual index contains different bytes for {doc_id}")
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source / "blobs", target / "blobs", dirs_exist_ok=True)
    with (
        sqlite3.connect(
            f"{(source / 'tatdqa_full.db').resolve().as_uri()}?mode=ro", uri=True
        ) as src,
        sqlite3.connect(target / f"{name}.db") as dest,
    ):
        src.backup(dest)


async def build_index(svc, name, documents, visual, missing, parallel):
    print(f"[{name}] indexing {len(missing):,} remaining documents", flush=True)

    async def insert(doc_id):
        doc = documents[doc_id]
        parsed = (
            visual_unit(doc) if visual else doc_as_single_unit(doc_id, doc["title"], doc["text"])
        )
        await svc.upsert_parsed(
            collection_name=name,
            external_id=doc_id,
            title=doc_id if visual else doc["title"] or doc_id,
            parsed=parsed,
        )

    for offset in range(0, len(missing), parallel):
        async with asyncio.TaskGroup() as group:
            for doc_id in missing[offset : offset + parallel]:
                group.create_task(insert(doc_id))
        done = min(offset + parallel, len(missing))
        if done % (parallel * 10) == 0 or done == len(missing):
            print(f"[{name}] indexed {done:,}/{len(missing):,}", flush=True)


async def run(args):
    dataset = args.dataset
    visual = dataset == "tatdqa"
    name = "vidore" if visual else dataset
    docs, queries, qrels, hashes, page_hashes = await inputs(dataset)
    if (len(docs), len(queries)) != SIZES[dataset] or queries.keys() != qrels.keys():
        raise ValueError("Unexpected full-split document or query counts")
    if any(not set(relevance) <= docs.keys() for relevance in qrels.values()):
        raise ValueError("A judged document is missing from the candidate corpus")
    cfg = await load_live_provider_config()
    emb, rr = cfg.models.embedding, cfg.models.reranker
    if emb.provider in {"none", "mock"} or rr.provider in {"none", "mock"}:
        raise ValueError("This benchmark requires real embedding and reranking models")
    if visual:
        if not (emb.supports_vision and rr.supports_vision):
            raise ValueError("TAT-DQA requires visual embedding and reranking")
        cfg.parser.ocr_fallback = "off"
    model = (emb.provider, emb.model, emb.dimensions)
    args.output.mkdir(parents=True, exist_ok=True)
    index = args.output / name
    db = index / f"{name}.db"
    meta_path = args.output / "protocol.json"
    meta = {
        "dataset": dataset,
        "documents": len(docs),
        "queries": len(queries),
        "sha256": hashes,
        "embedding": list(model),
        "reranker": [rr.provider, rr.model],
        "top_k": TOP_K,
        "rerank_candidates": max(TOP_K, rr.top_n_candidates),
        "ocr": False if visual else None,
        "tree_boost": False,
        "visual_index_source": str(args.visual_index) if args.visual_index else None,
    }
    if meta_path.exists() and json.loads(meta_path.read_text()) != meta:
        raise ValueError("The existing checkpoint uses a different protocol")
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")

    if args.visual_index and not db.exists():
        copy_visual_index(args.visual_index, index, name, page_hashes, model)

    current = index_rows(db, name)
    svc = make_isolated_service(cfg, args.output, name)
    try:
        await svc.start()
        await build_index(
            svc, name, docs, visual, [k for k in docs if k not in current], args.ingest
        )
        collection = await svc.storage.get_collection(name)
        rows = index_rows(db, name)
        if rows.keys() != docs.keys() or any(
            row[1:] != ("READY", model[2] * 4, *model) for row in rows.values()
        ):
            raise RuntimeError("The index is incomplete or uses a different embedding model")
        if visual and any(not svc.cas.resolve_path(row[0]).is_file() for row in rows.values()):
            raise RuntimeError("A visual rerank candidate image is missing")
        await run_queries(svc, collection, queries, qrels, visual, args)
    finally:
        await svc.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=SIZES)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--visual-index", type=Path, help="Reuse a validated previous full TAT-DQA index"
    )
    parser.add_argument("--ingest", type=int, default=12)
    parser.add_argument("--parallel", type=int, default=8)
    args = parser.parse_args()
    if min(args.ingest, args.parallel) < 1 or (args.visual_index and args.dataset != "tatdqa"):
        parser.error("invalid concurrency or index reuse option")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
