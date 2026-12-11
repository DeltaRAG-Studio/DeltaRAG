"""Measure recovery after SIGKILL of an isolated DeltaRAG writer under live load."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import signal
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from exp2_recovery_worker import suppress_mock_usage
from research_closeout_evidence import manifest, write_json

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, DiffReceipt

ROOT = Path(__file__).resolve().parents[1]
WORKER = Path(__file__).with_name("exp2_recovery_worker.py")
SCHEMA = ROOT / "sql/001_init.sql"
OUT = ROOT / "benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09"
KINDS = ("unclaimed", "claimed", "superseded")


@asynccontextmanager
async def configuration(directory: Path, dsn: str | None, evidence: dict):
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(directory / "isolated.db")
    config.storage.cas_dir = str(directory / "blobs")
    config.models.embedding.provider = "mock"
    config.models.embedding.dimensions = 384
    config.demo.enabled = False
    if dsn is None:
        evidence["database_version"] = sqlite3.sqlite_version
        yield config
        return
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    name = "exp2_" + uuid4().hex
    config.storage.backend = "postgres"
    config.storage.postgres_dsn = make_conninfo(dsn, dbname=name)
    identifier = sql.Identifier(name)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            async with await psycopg.AsyncConnection.connect(config.storage.postgres_dsn, autocommit=True) as db:
                evidence["database_version"] = db.info.server_version
                await db.execute(SCHEMA.read_text())
            yield config
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(identifier))


def defer_eager_jobs(service) -> None:
    # Leave workload jobs durable for the actual recovery worker.
    def engine_for(embedder):
        engine = original(embedder)
        engine.process_pending_embedding_jobs = queued_only
        return engine

    async def queued_only(**kwargs):
        return 0

    original = service.diff_engine_for
    service.diff_engine_for = engine_for


async def upsert(service, target: str, text: str, deferred: bool = False):
    return await service.upsert_text(collection_name="default", external_id=target,
                                     text_content=text, async_embed=deferred)


async def search(service, lineage: str | None = None, at=None) -> list:
    response = await service.search(
        collection_name="default", query="calibration sentinel",
        lineage_ids=[lineage] if lineage else None, latency_mode="fast",
        tree_boost_enabled=False, temporal_mode="latest" if at is None else "point_in_time",
        at_time=at, at_tx_time=at,
    )
    return [item.chunk for item in response.hits]


async def background(service, lane: int, running, counts: Counter, commits: dict,
                     traffic: asyncio.Event, active: set[int]) -> None:
    index = 0
    while not running.is_set():
        await traffic.wait()
        if running.is_set():
            return
        active.add(lane)
        try:
            if lane < 2:
                await search(service)
                counts["reads"] += 1
            else:
                target = f"load-{lane}-{index}"
                deferred = (lane + index) % 2 == 0
                receipt = await upsert(service, target, f"calibration load sentinel {lane} {index}", deferred)
                commits[target] = receipt
                counts["async_writes" if deferred else "sync_writes"] += 1
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            counts["sqlite_lock_errors"] += 1
            continue
        finally:
            active.discard(lane)
            await asyncio.sleep(0.20)
        index += 1


async def crash_writer(config, target: str, kind: str, lease: float, directory: Path):
    with (directory / "worker.stderr").open("w+b") as stderr:
        child = await asyncio.create_subprocess_exec(
            sys.executable, str(WORKER), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=stderr,
        )
        try:
            message = {"config": config.model_dump(mode="json"), "target": target,
                       "kind": kind, "lease_seconds": lease}
            child.stdin.write(json.dumps(message).encode() + b"\n")
            await child.stdin.drain()
            child.stdin.close()
            raw = await asyncio.wait_for(child.stdout.readline(), 40)
            if not raw:
                stderr.seek(0)
                error = stderr.read().decode(errors="replace")
                if config.storage.postgres_dsn:
                    error = error.replace(config.storage.postgres_dsn, "<dsn>")
                raise RuntimeError("Worker exited before checkpoint: " + error)
        finally:
            killed_at = perf_counter()
            with suppress(ProcessLookupError):
                child.kill()
            await asyncio.wait_for(child.wait(), 10)
    if child.returncode != -signal.SIGKILL:
        raise RuntimeError(f"Expected SIGKILL, got {child.returncode}")
    data = json.loads(raw)
    return (DiffReceipt.model_validate(data["receipt"]), ChunkRecord.model_validate(data["chunk"]),
            killed_at, child.returncode)


async def round_trip(service, config, directory: Path, index: int, kind: str, lease: float, traffic, active: set[int]) -> dict:
    target = f"fault-{index}"
    old, pending, killed_at, returncode = await crash_writer(config, target, kind, lease, directory)
    storage = service.storage
    if config.storage.backend == "sqlite":
        # SQLite cannot sustain competing writer connections in this harness.
        traffic.clear()
        while active:
            await asyncio.sleep(0.01)
        await storage.close()
        await storage.init()
    pending_jobs = await storage.count_open_chunk_jobs(old.lineage_id, old.version)
    if pending.embed_status != "PENDING" or pending_jobs != 1:
        raise RuntimeError(f"Checkpoint was not durable: {pending.embed_status}, {pending_jobs}")
    # The async replacement deliberately leaves worker restart responsible for READY.
    latest = old
    if kind == "superseded":
        latest = await upsert(service, target, f"calibration corrected sentinel {target}", True)
    peer = DeltaRAGService(config)
    suppress_mock_usage(peer)
    try:
        async with asyncio.timeout(45):
            await peer.start()
            while True:
                chunks = await peer.storage.get_active_chunks_for_lineage(old.lineage_id)
                outstanding = await peer.storage.count_open_chunk_jobs(old.lineage_id, old.version)
                latest_jobs = await peer.storage.count_open_chunk_jobs(old.lineage_id, latest.version)
                if len(chunks) == 1 and chunks[0].embed_status == "READY" and not (outstanding or latest_jobs):
                    break
                await asyncio.sleep(0.02)
        ready, = chunks
        ready_s = perf_counter() - killed_at
        live = await search(peer, old.lineage_id)
        historical = await search(peer, old.lineage_id, old.committed_at)
        collection = await peer.storage.get_collection("default")
        lineages = await peer.storage.list_lineages(collection.collection_id)
        matches = [row.lineage_id for row in lineages if row.external_id == target]
        if kind == "superseded":
            accepted = await peer.storage.cas_write_embedding(
                chunk_id=pending.chunk_id, generation=pending.generation, exact_hash=pending.exact_hash,
                embedding=[0.25] * config.models.embedding.dimensions, anchor_id=pending.anchor_id,
            )
            after_late, = await peer.storage.get_active_chunks_for_lineage(old.lineage_id)
            late = int((after_late.chunk_id, after_late.version, after_late.embedding)
                       != (ready.chunk_id, ready.version, ready.embedding))
        else:
            accepted = None
            late = 0
        return {
            "round": index, "kind": kind, "ready_s": ready_s, "writer_exit": returncode,
            "checkpoint_open_jobs": pending_jobs, "remaining_old_jobs": outstanding,
            "old_version": old.version, "expected_version": latest.version, "ready_version": ready.version,
            "duplicate_lineages": int(matches != [old.lineage_id]),
            "ghost_hits": sum(item.version != latest.version for item in live),
            "future_hits": sum(item.version > old.version for item in historical),
            "missing_expected_retrieval": int([item.chunk_id for item in live] != [ready.chunk_id]
                                              or [item.chunk_id for item in historical] != [pending.chunk_id]),
            "late_cas_accepted": accepted,
            "stale_generation_writes": late,
            "job_recovery_failures": int(ready.version != latest.version or not ready.embedding),
            "acknowledged_target_versions_missing": sum([
                not await peer.storage.get_version_chunks_with_embeddings(item.lineage_id, item.version)
                for item in (old, latest) if item is old or latest.version != old.version
            ]),
        }
    finally:
        await peer.stop()
        traffic.set()


def percentile(samples: list[float], q: float) -> float:
    """Nearest-rank percentile, retaining observed sample values."""
    return sorted(samples)[math.ceil(q * len(samples)) - 1]


async def run(args, evidence: dict) -> None:
    with tempfile.TemporaryDirectory(prefix="deltarag-exp2-") as temp:
        directory = Path(temp)
        async with configuration(directory, args.dsn, evidence) as config:
            service = DeltaRAGService(config)
            suppress_mock_usage(service)
            await service.storage.init()
            defer_eager_jobs(service)
            running, counts, commits = asyncio.Event(), Counter(), {}
            traffic, active = asyncio.Event(), set()
            traffic.set()
            try:
                await upsert(service, "seed", "calibration seed sentinel")
                async with asyncio.TaskGroup() as load:
                    for lane in range(args.clients):
                        load.create_task(background(service, lane, running, counts, commits, traffic, active))
                    try:
                        await asyncio.sleep(0.3)
                        for index in range(args.rounds):
                            before = counts.copy()
                            row = await round_trip(service, config, directory, index,
                                                   KINDS[index % len(KINDS)], args.lease_seconds, traffic, active)
                            row["load"] = dict(counts - before)
                            evidence["rounds"].append(row)
                            print(json.dumps(row), flush=True)
                    finally:
                        running.set()
                        traffic.set()
                lost = 0
                for receipt in commits.values():
                    chunks = await service.storage.get_version_chunks_with_embeddings(
                        receipt.lineage_id, receipt.version,
                    )
                    lost += not chunks
                evidence.update(load=dict(counts), background_acked=len(commits), background_acked_lost=lost)
            finally:
                await service.stop()
    samples = [row["ready_s"] for row in evidence["rounds"]]
    evidence.update(p50_ready_s=percentile(samples, 0.5), p95_ready_s=percentile(samples, 0.95))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["sqlite", "postgres"], required=True)
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--clients", type=int, default=8)
    parser.add_argument("--lease-seconds", type=float, default=2)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    if args.rounds < 3 or args.clients < 4 or not 0 < args.lease_seconds <= 30:
        parser.error("Use at least 3 rounds, 4 clients and a lease in (0,30] seconds")
    args.dsn = os.environ.get("DELTARAG_TEST_POSTGRES_DSN") if args.backend == "postgres" else None
    if args.backend == "postgres" and not args.dsn:
        parser.error("Supply DELTARAG_TEST_POSTGRES_DSN for an isolated PostgreSQL test database")
    evidence = {"backend": args.backend, "rounds": [], "clients": args.clients, "lease_s": args.lease_seconds,
                "platform": platform.platform(), "python": platform.python_version(), "llm_tokens": 0,
                "sqlite_load_paused_during_recovery": args.backend == "sqlite",
                "embedding_provider": "mock", "failure_target": "DeltaRAG writer process"}
    try:
        asyncio.run(run(args, evidence))
    finally:
        write_json(args.output / f"{args.backend}.json", evidence)
        manifest(args.output, [Path(__file__).resolve(), WORKER, SCHEMA])


if __name__ == "__main__":
    main()
