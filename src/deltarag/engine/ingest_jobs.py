"""Durable uploads and the background worker for the existing incremental pipeline."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import TYPE_CHECKING, Any, BinaryIO
from uuid import uuid4

from deltarag.engine.model_usage import model_usage_scope
from deltarag.engine.publication import check_publication
from deltarag.models import (
    CollectionInfo,
    IngestJobMetrics,
    IngestJobRecord,
    IngestLatencyPercentiles,
    PublicationStatus,
)
from deltarag.storage.bitemporal import ensure_utc
from deltarag.storage.ingest_jobs import IngestLease
from deltarag.storage.tenant_context import system_rls_bypass, tenant_scope, unbound_tenant_scope

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

logger = logging.getLogger(__name__)
_LEASE_SECONDS = 60
_ORPHAN_AGE_SECONDS = 86_400
_PAYLOAD_NAME = re.compile(r"(?P<id>[a-f0-9]{32})\.[a-z0-9]{1,16}")


def ingest_percentiles(values: list[float]) -> IngestLatencyPercentiles:
    values.sort()

    def percentile(fraction: float) -> float | None:
        if not values:
            return None
        position = (len(values) - 1) * fraction
        low = int(position)
        high = min(low + 1, len(values) - 1)
        return values[low] + (values[high] - values[low]) * (position - low)

    return IngestLatencyPercentiles(p50=percentile(0.50), p95=percentile(0.95))


def summarize_ingest_metrics(rows: list[dict[str, Any]]) -> IngestJobMetrics:
    counts = dict.fromkeys(("QUEUED", "PARSING", "COMMITTED", "READY", "FAILED"), 0)
    for row in rows:
        counts[row["status"]] += 1
    timings = {
        field: ingest_percentiles([row[field] for row in rows if row[field] is not None])
        for field in ("parse_ms", "commit_visible_ms", "vector_ready_ms", "not_ready_duration_ms")
    }
    parsed = [row["reparsed_pages"] for row in rows if row["parse_ms"] is not None]
    embedded = [row["embedded_items"] for row in rows if row["commit_visible_ms"] is not None]
    return IngestJobMetrics(
        total=len(rows), counts=counts, **timings,
        avg_reparsed_pages=mean(parsed) if parsed else None,
        avg_embedded_items=mean(embedded) if embedded else None,
    )


def _persist_upload(
    path: Path, source: Path | BinaryIO,
) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".partial")
    try:
        with os.fdopen(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
            with source.open("rb") if isinstance(source, Path) else contextlib.nullcontext(source) as stream:
                shutil.copyfileobj(stream, out)
            out.flush()
            os.fsync(out.fileno())
        partial.replace(path)
        if os.name == "posix":
            try:
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                path.unlink(missing_ok=True)
                raise
    finally:
        partial.unlink(missing_ok=True)


class IngestWorker:
    def __init__(self, service: DeltaRAGService, root: Path) -> None:
        self.service = service
        self.storage = service.storage
        self.root = root.resolve()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def _payload_path(self, uri: str, job_id: str) -> Path:
        name = uri.removeprefix("ingest://")
        matched = _PAYLOAD_NAME.fullmatch(name)
        if not uri.startswith("ingest://") or matched is None or matched["id"] != job_id:
            raise ValueError("Invalid ingest payload identifier.")
        candidate = self.root / name
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(self.root):
            raise ValueError("Invalid ingest payload path.")
        return candidate

    async def enqueue(
        self, collection: CollectionInfo, external_id: str, source: Path | BinaryIO,
        filename: str, title: str | None, valid_from: datetime | None, valid_to: datetime | None,
        async_embed: bool, initiator_user_id: str, publication_status: PublicationStatus | None,
    ) -> IngestJobRecord:
        filename = Path(filename.replace("\\", "/")).name or "upload.txt"
        check_publication(collection, publication_status, valid_from, filename, title or "")
        suffix = Path(filename).suffix.lower() or ".txt"
        if not re.fullmatch(r"\.[a-z0-9]{1,16}", suffix):
            raise ValueError("Invalid upload file extension.")
        if valid_from is not None:
            valid_from = ensure_utc(valid_from)
        if valid_to is not None:
            valid_to = ensure_utc(valid_to)
            if valid_to <= (valid_from or datetime.now(UTC)):
                raise ValueError("valid_to must be strictly greater than valid_from.")
        job_id = uuid4().hex
        uri = f"ingest://{job_id}{suffix}"
        path = self._payload_path(uri, job_id)
        # Shield the copy and row creation together so a disconnected client can't leave a
        # QUEUED job pointing at a partial file or trigger cleanup while the copy still runs.
        task = asyncio.create_task(self._publish(
            path, source, collection.collection_id, external_id, filename,
            title or Path(filename).stem, uri, job_id, valid_from, valid_to, async_embed,
            initiator_user_id, publication_status,
        ))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await task
            raise

    async def _publish(
        self, path: Path, source: Path | BinaryIO, collection_id: str, external_id: str,
        filename: str, title: str, uri: str, job_id: str, valid_from: datetime | None,
        valid_to: datetime | None, async_embed: bool, initiator_user_id: str,
        publication_status: PublicationStatus | None,
    ) -> IngestJobRecord:
        await asyncio.to_thread(_persist_upload, path, source)
        now = datetime.now(UTC)
        record = IngestJobRecord(
            job_id=job_id, collection_id=collection_id, external_id=external_id, title=title,
            publication_status=publication_status,
            source_filename=filename, payload_uri=uri, valid_from=valid_from, valid_to=valid_to,
            async_embed=async_embed, initiator_user_id=initiator_user_id,
            enqueued_at=now, updated_at=now,
        )
        try:
            job = await self.storage.create_ingest_job(record)
        except Exception:
            # Keep the payload when the transaction outcome cannot be established.
            persisted = await self.storage.get_ingest_job(collection_id, job_id)
            if persisted is None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
                raise
            job = persisted
        self._wake.set()
        return job

    async def start(self) -> None:
        if self._task is None or self._task.done():
            with system_rls_bypass("Recover stale ingest leases at startup"):
                await self.storage.requeue_stale_ingest_jobs()
            with unbound_tenant_scope():
                self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        maintenance_at = sweep_at = 0.0
        while True:
            try:
                now = time.monotonic()
                if now >= maintenance_at:
                    with system_rls_bypass("Recover stale leases and locate committed ingest jobs"):
                        await self.storage.requeue_stale_ingest_jobs()
                        pending = await self.storage.ingest_jobs.pending_ingest_revisions()
                    for tenant_id, lineage_id, version in pending:
                        with tenant_scope(tenant_id):
                            await self.storage.mark_ingest_jobs_vector_ready(lineage_id, version)
                    maintenance_at = now + 1.0
                if now >= sweep_at:
                    await self._clean_orphans()
                    sweep_at = now + 300.0
                self._wake.clear()
                with system_rls_bypass("Claim next ingest job across workspaces"):
                    lease = await self.storage.claim_next_ingest_job(_LEASE_SECONDS)
                if lease is None:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), timeout=0.25)
                else:
                    await self._process(lease)
            except Exception:
                logger.exception("Ingest worker iteration failed")
                await asyncio.sleep(0.5)

    async def _keep_lease(self, lease: IngestLease) -> None:
        while True:
            await asyncio.sleep(_LEASE_SECONDS / 3)
            if not await self.storage.update_ingest_job(lease, lease_seconds=_LEASE_SECONDS):
                return

    async def _process(self, lease: IngestLease) -> None:
        with system_rls_bypass("Resolve the workspace of a claimed ingest job"):
            collection = await self.storage.get_collection_by_id(lease.job.collection_id)
        if collection is None:
            return  # Deleting a collection cascades to its ingest jobs.
        with tenant_scope(collection.tenant_id):
            await self._process_in_workspace(lease, collection)

    async def _process_in_workspace(self, lease: IngestLease, collection: CollectionInfo) -> None:
        job = lease.job
        heartbeat = asyncio.create_task(self._keep_lease(lease))
        path = None
        cleanup = False
        try:
            path = self._payload_path(job.payload_uri, job.job_id)
            self.service._assert_vision_capable(collection)
            engine = self.service.diff_engine_for(self.service.embedder_for_collection(collection))
            with model_usage_scope(
                self.service.usage, collection.tenant_id, collection.name, user_id=job.initiator_user_id,
            ):
                await engine.upsert(
                    collection=collection, external_id=job.external_id, title=job.title,
                    publication_status=job.publication_status, source_filename=job.source_filename,
                    file_path=path, valid_from=job.valid_from, valid_to=job.valid_to,
                    async_embed=job.async_embed, ingest_lease=lease,
                )
            cleanup = True
        except asyncio.CancelledError:
            exhausted = job.attempts >= job.max_attempts
            updated = await self.storage.update_ingest_job(
                lease, status="FAILED" if exhausted else "QUEUED",
                error_message="Ingest interrupted by shutdown.",
            )
            cleanup = exhausted and updated
            raise
        except Exception as exc:
            logger.exception("Ingest job %s failed", job.job_id)
            detail = f"{type(exc).__name__}: {exc}"
            if path is not None:
                detail = detail.replace(str(path), job.source_filename)
            cleanup = await self.storage.update_ingest_job(lease, status="FAILED", error_message=detail)
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.gather(heartbeat, return_exceptions=True)
            if cleanup and path is not None:
                await asyncio.to_thread(path.unlink, missing_ok=True)

    async def _clean_orphans(self) -> None:
        cutoff = time.time() - _ORPHAN_AGE_SECONDS

        def candidates() -> list[Path]:
            result = []
            for path in self.root.glob("*"):
                name = path.name.removesuffix(".partial")
                if _PAYLOAD_NAME.fullmatch(name) and not path.is_symlink():
                    with contextlib.suppress(FileNotFoundError):
                        if path.stat().st_mtime <= cutoff:
                            result.append(path)
            return result

        for path in await asyncio.to_thread(candidates):
            with system_rls_bypass("Check all ingest leases before removing orphaned uploads"):
                live = await self.storage.ingest_jobs.has_live_ingest_payload(path.name.split(".")[0])
            if not live:
                await asyncio.to_thread(path.unlink, missing_ok=True)
