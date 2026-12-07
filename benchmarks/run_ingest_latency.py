"""Measure upload, lexical visibility, and chunk-vector readiness independently."""

import argparse
import asyncio
import json
import math
import os
import platform
import socket
import sqlite3
import time
from contextlib import asynccontextmanager
from hashlib import sha256
from importlib.metadata import version as package_version
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI

from benchmarks.stage0_corpus import DOCUMENT, NEW, OLD, TITLE, controlled_revisions
from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.routers import documents
from deltarag.models import DiffReceipt
from deltarag.storage.factory import create_storage

COLLECTION = "default"
QUERY = "ORCHIDLIMIT"
DSN_ENV = "DELTARAG_INGEST_BENCH_POSTGRES_DSN"
MILESTONES = ("response_ms", "searchable_ms", "vectors_ready_ms")
STAGES = (*MILESTONES, "parse_ms", "commit_ms", "embedding_batches_ms")
ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def isolated_config(root, backend, dsn=None):
    cfg = DeltaRAGConfig()
    cfg.storage.backend = backend
    cfg.storage.sqlite_path = str(root / "index.db")
    cfg.storage.cas_dir = str(root / "blobs")
    cfg.storage.default_embedding_dim = cfg.models.embedding.dimensions = 384
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.model = "ingest-latency-mock"
    cfg.models.reranker.provider = "none"
    cfg.models.llm.provider = "none"
    cfg.server.host = "127.0.0.1"
    cfg.parser.enable_page_skip = True
    cfg.lab.async_ingest_pipeline = False  # Measure synchronous parsing, not ingest_jobs.
    if backend == "sqlite":
        yield cfg
        return

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    database = f"ingest_bench_{uuid4().hex}"
    name = sql.Identifier(database)
    # The supplied DSN is only used to create/drop an isolated database; its tables are untouched.
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
        try:
            cfg.storage.postgres_dsn = make_conninfo(dsn, dbname=database)
            async with await psycopg.AsyncConnection.connect(cfg.storage.postgres_dsn) as conn:
                await conn.execute((ROOT / "sql" / "001_init.sql").read_text(encoding="utf-8"))
            yield cfg
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(name))


@asynccontextmanager
async def serve(writer):
    @asynccontextmanager
    async def lifespan(_):
        await writer.start()
        try:
            yield
        finally:
            await writer.stop()

    app = FastAPI(lifespan=lifespan)
    app.include_router(documents.create_router(writer, RequestAccess(writer)))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, ws="none"))
    # The HTTP loop is independent of the observer: synchronous parsing cannot stop its polling.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        running = asyncio.create_task(asyncio.to_thread(server.run, sockets=[listener]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if running.done():
                        await running
                        raise RuntimeError("ASGI server did not start")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await running


def elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


def has_marker(hits, marker, expected_version=None):
    return any(
        chunk.external_id == DOCUMENT
        and chunk.page_num == 2
        and marker in chunk.text_content
        and (expected_version is None or chunk.version == expected_version)
        for chunk, _ in hits
    )


async def observe(storage, collection, target_version, marker, dimensions, start, poll):
    while True:
        hits = await storage.bm25_search_active(collection.collection_id, QUERY)
        if has_marker(hits, marker, target_version):
            searchable = elapsed_ms(start)
            lineage = next(chunk.lineage_id for chunk, _ in hits if chunk.external_id == DOCUMENT)
            break
        await asyncio.sleep(poll)

    while True:
        chunks = await storage.get_version_chunks_with_embeddings(lineage, target_version)
        if any(chunk.embed_status == "FAILED" for chunk in chunks):
            raise RuntimeError("Target version contains a FAILED chunk")
        if chunks and all(
            chunk.embed_status == "READY" and len(chunk.embedding or []) == dimensions
            for chunk in chunks
        ):
            return searchable, elapsed_ms(start), chunks
        await asyncio.sleep(poll)


def check_source(chunks, revision):
    for marker, page in revision.anchors:
        if not any(marker in chunk.text_content and chunk.page_num == page for chunk in chunks):
            raise AssertionError(f"Missing source marker {marker!r} on page {page}")
    for marker in revision.absent:
        if any(marker in chunk.text_content for chunk in chunks):
            raise AssertionError(f"Unexpected source marker {marker!r}")


async def measure(client, storage, collection, cfg, revision, first, batches, args, async_embed):
    target_version = 2 if first else 1
    marker = NEW if first else OLD
    pdf = revision.path.read_bytes()
    baseline = len(batches)
    start = time.perf_counter()
    async with asyncio.timeout(args.timeout_s):
        reader = asyncio.create_task(
            observe(
                storage,
                collection,
                target_version,
                marker,
                cfg.models.embedding.dimensions,
                start,
                args.poll_ms / 1000,
            )
        )
        try:
            response = await client.post(
                f"/api/v1/collections/{COLLECTION}/documents/upsert-file",
                data={
                    "external_id": DOCUMENT,
                    "title": TITLE,
                    "async_embed": str(async_embed).lower(),
                },
                files={"file": (DOCUMENT, pdf, "application/pdf")},
            )
            returned = elapsed_ms(start)
            if response.status_code != 200:
                raise RuntimeError(f"Upload HTTP {response.status_code}: {response.text[:300]}")
            receipt = DiffReceipt.model_validate(response.json())
            if receipt.version != target_version:
                raise AssertionError(f"Expected version {target_version}, got {receipt.version}")
            searchable, vectors_ready, chunks = await reader
        finally:
            if not reader.done():
                reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

        check_source(chunks, revision)
        if first:
            _, _, historical = await storage.search_point_in_time(
                collection.collection_id,
                [],
                QUERY,
                first.valid_from,
                at_tx_time=first.committed_at,
            )
            if not has_marker(historical, OLD, first.version) or has_marker(historical, NEW):
                raise AssertionError("Historical lookup does not point at the original revision")

        # Drain this version's TOC before counting embedding batches or starting the next upload.
        if receipt.toc_tree:
            while True:
                nodes = await storage.get_toc_vectors_for_versions(
                    collection.collection_id, {(receipt.lineage_id, receipt.version)}
                )
                if nodes and all(node.anchor_embedding for node in nodes):
                    break
                await asyncio.sleep(args.poll_ms / 1000)

    timings = receipt.summary.timings
    items = batches[baseline:]
    return receipt, {
        "response_ms": returned,
        "searchable_ms": searchable,
        "vectors_ready_ms": vectors_ready,
        "parse_ms": timings.parse_ms,
        "commit_ms": timings.commit_ms,
        "embedding_batches_ms": sum(duration for _, duration in items),
        "embedding_calls": len(items),
        "embedding_items": sum(count for count, _ in items),
        "pages_parsed": receipt.summary.pages_total - receipt.summary.pages_skipped,
        "pages_total": receipt.summary.pages_total,
        "chunks": len(chunks),
        "receipt_embed_status": receipt.summary.embed_status,
        "pdf_bytes": len(pdf),
    }


async def trial(cfg, revisions, async_embed, args):
    writer = DeltaRAGService(cfg)
    storage = create_storage(cfg.storage)
    embed = writer.embedder.embed_items
    batches = []

    async def instrument(items):
        start = time.perf_counter()
        if args.mock_delay_ms:
            await asyncio.sleep(args.mock_delay_ms / 1000)
        result = await embed(items)
        batches.append((len(items), elapsed_ms(start)))
        return result

    results = []
    try:
        with patch.object(writer.embedder, "embed_items", new=instrument):
            async with (
                serve(writer) as url,
                httpx.AsyncClient(base_url=url, trust_env=False, timeout=None) as client,
            ):
                await storage.init()
                collection = await storage.get_collection(COLLECTION)
                first = None
                for revision in revisions:
                    try:
                        receipt, stats = await measure(
                            client,
                            storage,
                            collection,
                            cfg,
                            revision,
                            first,
                            batches,
                            args,
                            async_embed,
                        )
                        first = first or receipt
                        results.append({"phase": revision.name, "status": "ok", **stats})
                    except (
                        TimeoutError,
                        AssertionError,
                        RuntimeError,
                        ValueError,
                        httpx.HTTPError,
                    ) as exc:
                        status = (
                            "timeout"
                            if isinstance(exc, (TimeoutError, httpx.TimeoutException))
                            else "failed"
                        )
                        results.append(
                            {
                                "phase": revision.name,
                                "status": status,
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                        )
                        break
    finally:
        await storage.close()
    if len(results) == 1:
        results.append({"phase": revisions[1].name, "status": "blocked_by_initial"})
    return results


def summarize(rows):
    groups = {}
    for row in rows:
        groups.setdefault((row["backend"], row["async_embed"], row["phase"]), []).append(row)
    report = []
    for (backend, async_embed, phase), group in groups.items():
        ok = [row for row in group if row["status"] == "ok"]
        summary = {
            "backend": backend,
            "async_embed": async_embed,
            "phase": phase,
            "samples": len(group),
            "ok": len(ok),
            "failed": sum(row["status"] == "failed" for row in group),
            "timeout": sum(row["status"] == "timeout" for row in group),
            "blocked": sum(row["status"] == "blocked_by_initial" for row in group),
        }
        for key in STAGES:
            if ok:
                values = sorted(row[key] for row in ok)
                summary[key] = {
                    "p50": round(median(values), 2),
                    "p95": round(values[math.ceil(0.95 * len(values)) - 1], 2),
                }
        report.append(summary)
    return report


async def run(args, dsn):
    rows = []
    database_versions = {}
    if "sqlite" in args.backend:
        database_versions["sqlite"] = sqlite3.sqlite_version
    if "postgres" in args.backend:
        import psycopg

        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            (database_versions["postgres"],) = await (
                await conn.execute("SHOW server_version")
            ).fetchone()
    with TemporaryDirectory(prefix="deltarag-ingest-latency-") as directory:
        root = Path(directory)
        revisions = controlled_revisions(root / "pdf")[:2]
        corpus = {rev.name: sha256(rev.path.read_bytes()).hexdigest() for rev in revisions}
        for repeat in range(args.repeats):
            for backend in args.backend:
                for async_embed in (bool(repeat % 2), not bool(repeat % 2)):
                    sample = root / f"{backend}-{repeat}-{int(async_embed)}"
                    sample.mkdir()
                    async with isolated_config(sample, backend, dsn) as cfg:
                        results = await trial(cfg, revisions, async_embed, args)
                    rows.extend(
                        {
                            "backend": backend,
                            "async_embed": async_embed,
                            "repeat": repeat + 1,
                            **row,
                        }
                        for row in results
                    )

    summary = summarize(rows)
    report = {
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "pymupdf": package_version("pymupdf"),
            "backend": args.backend,
            "database_versions": database_versions,
            "embedding_dimensions": 384,
            "corpus_sha256": corpus,
            "repeats": args.repeats,
            "mock_delay_ms_per_batch": args.mock_delay_ms,
            "poll_ms": args.poll_ms,
            "timeout_s": args.timeout_s,
            "percentiles": "median and nearest-rank P95 of successful samples",
        },
        "summary": summary,
        "measurements": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for entry in summary:
        mode = "async" if entry["async_embed"] else "sync"
        values = [entry.get(key, {}).get("p95") for key in MILESTONES]
        print(
            f"{entry['backend']:8} {mode:5} {entry['phase']:23} "
            f"{entry['ok']}/{entry['samples']}  P95 response/searchable/vectors ms: {values}"
        )
    return 0 if all(row["status"] == "ok" for row in rows) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", nargs="+", choices=["sqlite", "postgres"], default=["sqlite"])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--mock-delay-ms", type=float, default=25)
    parser.add_argument("--poll-ms", type=float, default=10)
    parser.add_argument("--timeout-s", type=float, default=30)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/runs/ingest-latency.json"))
    args = parser.parse_args()
    if args.repeats < 1 or args.mock_delay_ms < 0 or args.poll_ms <= 0 or args.timeout_s <= 0:
        parser.error("Invalid repeats, delay, poll interval or timeout.")
    if len(args.backend) != len(set(args.backend)):
        parser.error("List each backend only once.")
    dsn = os.getenv(DSN_ENV)
    if "postgres" in args.backend and not dsn:
        parser.error(
            f"Set {DSN_ENV} to an isolated PostgreSQL server with CREATE DATABASE permission."
        )
    return asyncio.run(run(args, dsn))


if __name__ == "__main__":
    raise SystemExit(main())
