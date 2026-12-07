from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pymupdf
import pytest
import test_storage_contract
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.models import IngestJobRecord

storage_service = test_storage_contract.service


def write_pdf(path: Path, revision: str, *, pages: int = 8) -> None:
    """Write a real layout-bearing PDF pair with one localized content change."""
    with pymupdf.open() as document:
        for n in range(1, pages + 1):
            page = document.new_page()
            page.insert_text((50, 70), f"{n}. Operations Chapter {n}", fontsize=21)
            page.insert_text(
                (50, 116), f"Chapter {n} records a distinct operations policy for service owners.",
            )
            page.insert_text(
                (50, 144),
                f"Checkpoint {revision if n == 3 else f'FIXED{n}'} defines the minimum retention period.",
            )
        document.save(path, no_new_id=True)


async def wait_for_job(svc, job_id, *statuses):
    async with asyncio.timeout(12):
        while True:
            job = await svc.get_ingest_job("default", job_id)
            if job.status in statuses:
                return job
            if job.status == "FAILED":
                pytest.fail(f"Unexpected ingest failure: {job.error_message}")
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_http_returns_before_parser_and_reports_transitions(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    parse_release = threading.Event()
    embed_release = asyncio.Event()
    parse_started = threading.Event()
    embedding_started = asyncio.Event()
    path = tmp_path / "guide.pdf"
    write_pdf(path, "ORCHIDFIRST")
    real_parse = svc.parser.parse_file
    real_embed = svc.embedder.embed_items

    def pause_parse(*args, **kwargs):
        parse_started.set()
        assert parse_release.wait(8)
        return real_parse(*args, **kwargs)

    inputs_seen = []

    async def pause_embed(inputs):
        embedding_started.set()
        await embed_release.wait()
        inputs_seen.extend(inputs)
        return await real_embed(inputs)

    async def query_embed(modal):
        return (await real_embed([modal]))[0]

    monkeypatch.setattr(svc.embedder, "embed_query", query_embed)
    monkeypatch.setattr(svc.parser, "parse_file", pause_parse)
    monkeypatch.setattr(svc.embedder, "embed_items", pause_embed)
    monkeypatch.setattr("deltarag.parsers.docling_parser.is_docling_installed", lambda: False)
    try:
        transport = httpx.ASGITransport(app=create_app(svc))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)
            start = time.perf_counter()
            response = await client.post(
                "/api/v1/collections/default/documents/upsert-file-async",
                files={"file": ("../../guide.pdf", path.read_bytes(), "application/pdf")},
                data={"external_id": "guide"},
            )
            assert response.status_code == 202, response.text
            assert (time.perf_counter() - start) * 1000 < 1000
            queued = IngestJobRecord.model_validate(response.json())
            assert queued.status == "QUEUED" and queued.source_filename == "guide.pdf"
            assert queued.initiator_user_id and not queued.committed_at
            assert (await client.get(f"/blobs/.ingest-uploads/{queued.payload_uri[9:]}")).status_code == 404
            assert await asyncio.to_thread(parse_started.wait, 3)
            active = await wait_for_job(svc, queued.job_id, "PARSING")
            assert active.parse_started_at and active.parse_finished_at is None
            parse_release.set()
            await asyncio.wait_for(embedding_started.wait(), timeout=8)
            committed = await wait_for_job(svc, queued.job_id, "COMMITTED")
            assert committed.version == 1 and committed.pending_embed_chunks
            assert committed.parse_started_at < committed.parse_finished_at < committed.committed_at
            assert 0 < committed.parse_ms < committed.commit_visible_ms
            assert committed.vector_ready_ms is None and committed.not_ready_duration_ms is None
            lexical = await svc.search(collection_name="default", query="ORCHIDFIRST", latency_mode="fast")
            assert lexical.channels.lexical and lexical.hits
            assert lexical.index_freshness == "partial_pending"
            await asyncio.sleep(0.03)
            embed_release.set()
            ready = await wait_for_job(svc, queued.job_id, "READY")
            assert ready.vector_ready_at > ready.committed_at
            assert ready.vector_ready_ms - ready.commit_visible_ms == pytest.approx(ready.not_ready_duration_ms)
            assert ready.not_ready_duration_ms >= 30
            assert ready.pending_embed_chunks == 0 and ready.embedded_items == len(inputs_seen) > 0
            assert ready.commit_visible_ms == pytest.approx(
                (ready.committed_at - ready.enqueued_at).total_seconds() * 1000,
            )
            detail = await client.get(f"/api/v1/collections/default/ingest-jobs/{ready.job_id}")
            assert detail.status_code == 200 and detail.json()["status"] == "READY"
            report = (await client.get("/api/v1/collections/default/ingest-jobs?limit=1")).json()
            assert report["jobs"][0]["job_id"] == ready.job_id
            assert report["metrics"]["vector_ready_ms"]["p95"] == ready.vector_ready_ms
            await svc.ensure_collection("other")
            assert (await client.get(f"/api/v1/collections/other/ingest-jobs/{ready.job_id}")).status_code == 404
            legacy = await client.post(
                "/api/v1/collections/default/documents/upsert-file",
                files={"file": ("legacy.md", b"# Legacy\n\nPreserve this response contract.", "text/markdown")},
            )
            assert legacy.status_code == 200 and legacy.json()["summary"]["embed_status"] == "READY"
            assert "job_id" not in legacy.json()
    finally:
        parse_release.set()
        embed_release.set()
        await svc.stop()


@pytest.mark.asyncio
async def test_pdf_revision_reuses_pages_and_vectors(storage_service, tmp_path, monkeypatch):
    svc = storage_service
    await svc.ensure_collection("default")
    first, second = tmp_path / "one.pdf", tmp_path / "two.pdf"
    write_pdf(first, "ORCHIDFIRST")
    write_pdf(second, "ORCHIDSECOND")
    monkeypatch.setattr("deltarag.parsers.docling_parser.is_docling_installed", lambda: False)
    await svc._ingest_worker.start()
    try:
        jobs = []
        for path in (first, second, second):
            queued = await svc.enqueue_file_ingest(collection_name="default", external_id="guide", file_path=path)
            jobs.append(await wait_for_job(svc, queued.job_id, "READY"))
        initial, revision, identical = jobs
        assert (initial.reparsed_pages, initial.skipped_pages) == (8, 0)
        assert (revision.reparsed_pages, revision.skipped_pages) == (1, 7)
        assert revision.reused_chunks >= 7 and 0 < revision.embedded_items < initial.embedded_items
        assert identical.reparsed_pages == 0 and identical.skipped_pages == 8
        assert identical.embedded_items == identical.not_ready_duration_ms == 0
        assert identical.commit_visible_ms == identical.vector_ready_ms
        metrics = await svc.ingest_job_metrics("default")
        assert metrics.total == 3 and metrics.counts["READY"] == 3
        assert metrics.avg_reparsed_pages == 3
        assert metrics.avg_embedded_items == pytest.approx(sum(job.embedded_items for job in jobs) / 3)
        for field in ("parse_ms", "commit_visible_ms", "vector_ready_ms", "not_ready_duration_ms"):
            _, b, c = sorted(getattr(job, field) for job in jobs)
            aggregate = getattr(metrics, field)
            assert aggregate.p50 == b
            assert aggregate.p95 == pytest.approx(b + 0.9 * (c - b))
        assert len(await svc.list_ingest_jobs("default", limit=1)) == 1
    finally:
        await svc._ingest_worker.stop()


@pytest.mark.asyncio
async def test_sigkill_during_parsing_recovers_without_duplicate_commit(tmp_path):
    cfg = _make_service(tmp_path).cfg
    path = tmp_path / "guide.txt"
    path.write_text("This recovery probe should be committed exactly once after restart.")
    program = """
import asyncio, json, sys, threading
from deltarag.config import DeltaRAGConfig
from deltarag.engine import ingest_jobs
from deltarag.engine.service import DeltaRAGService

async def main():
    ingest_jobs._LEASE_SECONDS = 0.4
    svc = DeltaRAGService(DeltaRAGConfig.model_validate_json(sys.argv[1]))
    await svc.start()
    entered = threading.Event()
    def halt_inside_parser(*args, **kwargs):
        entered.set()
        threading.Event().wait()
    svc.parser.parse_text = halt_inside_parser
    jobs = [
        await svc.enqueue_file_ingest(collection_name="default", external_id=key,
                                      file_path=sys.argv[2], async_embed=False)
        for key in ("recover", "also-queued")
    ]
    assert await asyncio.to_thread(entered.wait, 5)
    claimed = await svc.get_ingest_job("default", jobs[0].job_id)
    assert claimed.status == "PARSING"
    print(json.dumps([job.job_id for job in jobs]), flush=True)
    await asyncio.Event().wait()

asyncio.run(main())
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-c", program, cfg.model_dump_json(), str(path),
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        line = await asyncio.wait_for(child.stdout.readline(), timeout=12)
        assert line, f"worker exited without reaching parsing: {child.returncode}"
        interrupted_id, queued_id = json.loads(line)
    finally:
        if child.returncode is None:
            child.kill()
        await child.wait()
    path.unlink()
    restarted = DeltaRAGService(cfg)
    await restarted.start()
    try:
        ready = await wait_for_job(restarted, interrupted_id, "READY")
        assert ready.attempts == 2 and ready.version == 1
        assert ready.not_ready_duration_ms == 0.0 and ready.vector_ready_ms == ready.commit_visible_ms
        assert (await wait_for_job(restarted, queued_id, "READY")).attempts == 1
        assert len(await restarted.storage.list_versions(ready.lineage_id)) == 1
        assert not restarted._ingest_worker._payload_path(ready.payload_uri, ready.job_id).exists()
    finally:
        await restarted.stop()


@pytest.mark.asyncio
async def test_failed_parser_and_expired_claim_limit(storage_service, tmp_path, monkeypatch):
    svc = storage_service
    col = await svc.ensure_collection("default")
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"damaged document bytes")
    monkeypatch.setattr("deltarag.parsers.docling_parser.is_docling_installed", lambda: False)
    queued = await svc.enqueue_file_ingest(collection_name="default", external_id="bad", file_path=bad)
    now = datetime.now(UTC) - timedelta(seconds=1)
    exhausted = IngestJobRecord(
        job_id="exhausted", external_id="earlier", collection_id=col.collection_id,
        title="Expired", source_filename="earlier.pdf", payload_uri="ingest://exhausted.pdf",
        enqueued_at=now, updated_at=now, max_attempts=1,
    )
    await svc.storage.create_ingest_job(exhausted)
    lease = await svc.storage.claim_next_ingest_job(lease_seconds=0.001)
    assert lease.job.job_id == exhausted.job_id
    await asyncio.sleep(0.005)
    await svc._ingest_worker.start()
    try:
        failed = await wait_for_job(svc, queued.job_id, "FAILED")
        assert failed.error_message and str(tmp_path) not in failed.error_message
        assert failed.parse_ms is not None and failed.committed_at is None
        assert (await wait_for_job(svc, exhausted.job_id, "FAILED")).attempts == 1
        assert (await svc.ingest_job_metrics("default")).counts["FAILED"] == 2
    finally:
        await svc._ingest_worker.stop()


@pytest.mark.asyncio
async def test_claim_serializes_one_document_across_connections(storage_service, tmp_path):
    svc = storage_service
    collection = await svc.ensure_collection("default")
    path = tmp_path / "same.txt"
    path.write_text("Serialized queued revisions for the same lineage.")
    first, second, other = [
        await svc.enqueue_file_ingest(collection_name="default", external_id=key, file_path=path)
        for key in ("one", "one", "two")
    ]
    peer = DeltaRAGService(svc.cfg)
    await peer.storage.init()
    try:
        leases = await asyncio.gather(
            svc.storage.claim_next_ingest_job(), peer.storage.claim_next_ingest_job(),
        )
        assert {lease.job.job_id for lease in leases} == {first.job_id, other.job_id}
        assert await peer.storage.claim_next_ingest_job() is None
        assert (await svc.storage.get_ingest_job(collection.collection_id, second.job_id)).status == "QUEUED"
        first_lease = next(lease for lease in leases if lease.job.job_id == first.job_id)
        assert await svc.storage.update_ingest_job(first_lease, status="FAILED", error_message="probe")
        assert not await peer.storage.update_ingest_job(first_lease)
        assert (await peer.storage.claim_next_ingest_job()).job.job_id == second.job_id
    finally:
        await peer.storage.close()
