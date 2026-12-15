"""Persistent ingest state transitions shared by SQLite and PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from deltarag.models import IngestJobRecord, IngestJobStatus
from deltarag.storage.bitemporal import ensure_utc

# TOC jobs are eligible only once chunk jobs for the same revision have settled.
TOC_CHUNK_DEPENDENCIES_RESOLVED = """
    AND NOT EXISTS (
        SELECT 1 FROM embedding_jobs AS dep
        WHERE dep.collection_id = j.collection_id AND dep.lineage_id = j.lineage_id
          AND dep.version = j.version AND dep.job_kind = 'chunk'
          AND dep.status IN ('PENDING', 'RUNNING')
    )
"""

_LEGACY_TOC_WAIT = "Waiting for pending chunk embeddings."
_RECONCILABLE = """(
    j.status = 'COMMITTED'
    OR (j.status = 'FAILED' AND j.committed_at IS NOT NULL AND j.error_message = ?)
)"""


@dataclass(frozen=True)
class IngestLease:
    job: IngestJobRecord
    token: str


@dataclass
class IngestCommit:
    lease: IngestLease
    parse_started_at: datetime | None = None
    parse_finished_at: datetime | None = None
    parse_ms: float = 0.0
    reparsed_pages: int = 0
    skipped_pages: int = 0
    embedded_items: int = 0
    reused_chunks: int = 0
    pending_embed_chunks: int = 0
    failed_chunks: int = 0


def _ms(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds() * 1000)


def _record(row: Any) -> IngestJobRecord:
    fields = dict(row)
    for key in ("collection_id", "lineage_id"):
        if fields[key] is not None:
            fields[key] = str(fields[key])
    return IngestJobRecord.model_validate(fields)


class IngestJobStore:
    def __init__(
        self, connect: Callable[[bool], AbstractAsyncContextManager[Any]], *, postgres: bool,
    ) -> None:
        self.connect = connect
        self.postgres = postgres

    async def execute(self, conn: Any, query: str, args: tuple = ()) -> Any:
        if self.postgres:
            query = query.replace("?", "%s")
        else:
            args = tuple(ensure_utc(arg).isoformat(timespec="microseconds")
                         if isinstance(arg, datetime) else arg for arg in args)
        return await conn.execute(query, args)

    async def create_ingest_job(self, job: IngestJobRecord) -> IngestJobRecord:
        columns = IngestJobRecord.model_fields
        values = job.model_dump()
        async with self.connect(True) as conn:
            await self.execute(
                conn, f"INSERT INTO ingest_jobs ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)})",
                tuple(values[key] for key in columns),
            )
        return job

    async def claim_next_ingest_job(self, lease_seconds: float = 60) -> IngestLease | None:
        now, token = datetime.now(UTC), uuid4().hex
        row_lock = "FOR UPDATE OF queued SKIP LOCKED" if self.postgres else ""
        async with self.connect(True) as conn:
            row = await (await self.execute(conn, f"""
                UPDATE ingest_jobs SET status = 'PARSING', attempts = attempts + 1,
                    parse_started_at = NULL, parse_finished_at = NULL, parse_ms = NULL,
                    lease_token = ?, lease_until = ?, updated_at = ?
                WHERE job_id = (
                    SELECT queued.job_id FROM ingest_jobs queued
                    WHERE queued.status = 'QUEUED' AND queued.attempts < queued.max_attempts
                      AND NOT EXISTS (
                        SELECT 1 FROM ingest_jobs earlier
                        WHERE earlier.collection_id = queued.collection_id
                          AND earlier.external_id = queued.external_id
                          AND (earlier.enqueued_at, earlier.job_id) < (queued.enqueued_at, queued.job_id)
                          AND earlier.status IN ('QUEUED', 'PARSING')
                    )
                    ORDER BY queued.enqueued_at, queued.job_id LIMIT 1 {row_lock}
                )
                RETURNING *
            """, (token, now + timedelta(seconds=lease_seconds), now))).fetchone()
        return IngestLease(_record(row), token) if row else None

    async def update_ingest_job(
        self, lease: IngestLease, *, status: IngestJobStatus = "PARSING",
        error_message: str = "", lease_seconds: float | None = None,
        parse_started_at: datetime | None = None, parse_finished_at: datetime | None = None,
        parse_ms: float | None = None, reparsed_pages: int = 0, skipped_pages: int = 0,
    ) -> bool:
        now = datetime.now(UTC)
        async with self.connect(True) as conn:
            cur = await self.execute(conn, """
                UPDATE ingest_jobs SET status = ?, error_message = ?, updated_at = ?,
                    lease_token = ?, lease_until = CASE WHEN ? THEN COALESCE(?, lease_until) ELSE NULL END,
                    parse_started_at = COALESCE(?, parse_started_at),
                    parse_finished_at = COALESCE(?, parse_finished_at),
                    parse_ms = COALESCE(?, parse_ms),
                    reparsed_pages = CASE WHEN ? THEN ? ELSE reparsed_pages END,
                    skipped_pages = CASE WHEN ? THEN ? ELSE skipped_pages END
                WHERE job_id = ? AND collection_id = ? AND lease_token = ? AND status = 'PARSING'
                  AND lease_until > ?
            """, (
                status, error_message[:500], now,
                lease.token if status == "PARSING" else None,
                status == "PARSING",
                now + timedelta(seconds=lease_seconds) if lease_seconds is not None else None,
                parse_started_at, parse_finished_at, parse_ms,
                parse_finished_at is not None, reparsed_pages,
                parse_finished_at is not None, skipped_pages,
                lease.job.job_id, lease.job.collection_id, lease.token, now,
            ))
        return cur.rowcount == 1

    async def get_ingest_job(self, collection_id: str, job_id: str) -> IngestJobRecord | None:
        async with self.connect(False) as conn:
            row = await (await self.execute(conn, """
                SELECT * FROM ingest_jobs WHERE collection_id = ? AND job_id = ?
            """, (collection_id, job_id))).fetchone()
        return _record(row) if row else None

    async def list_ingest_jobs(self, collection_id: str, limit: int = 50) -> list[IngestJobRecord]:
        async with self.connect(False) as conn:
            rows = await (await self.execute(conn, """
                SELECT * FROM ingest_jobs WHERE collection_id = ?
                ORDER BY enqueued_at DESC, job_id DESC LIMIT ?
            """, (collection_id, limit))).fetchall()
        return [_record(row) for row in rows]

    async def ingest_metric_rows(self, collection_id: str) -> list[dict[str, Any]]:
        async with self.connect(False) as conn:
            rows = await (await self.execute(conn, """
                SELECT status, parse_ms, commit_visible_ms, vector_ready_ms, not_ready_duration_ms,
                       reparsed_pages, embedded_items
                FROM ingest_jobs WHERE collection_id = ?
            """, (collection_id,))).fetchall()
        return [dict(row) for row in rows]

    async def requeue_stale_ingest_jobs(self) -> int:
        now = datetime.now(UTC)
        async with self.connect(True) as conn:
            # A dead ingest worker cannot release its document lease. Drop that row with the
            # expired ingest lease, and drop any other lease the database clock has expired.
            clock = "NOW()" if self.postgres else "datetime('now')"
            await self.execute(conn, f"DELETE FROM document_write_leases WHERE lease_until <= {clock}")
            await self.execute(conn, """
                DELETE FROM document_write_leases
                WHERE EXISTS (
                    SELECT 1 FROM ingest_jobs
                    WHERE ingest_jobs.collection_id = document_write_leases.collection_id
                      AND ingest_jobs.external_id = document_write_leases.external_id
                      AND ingest_jobs.status = 'PARSING'
                      AND (ingest_jobs.lease_until IS NULL OR ingest_jobs.lease_until <= ?)
                )
            """, (now,))
            cur = await self.execute(conn, """
                UPDATE ingest_jobs SET
                    status = CASE WHEN attempts >= max_attempts THEN 'FAILED' ELSE 'QUEUED' END,
                    error_message = 'Ingest worker lease expired during processing.',
                    lease_token = NULL, lease_until = NULL, updated_at = ?
                WHERE status = 'PARSING' AND (lease_until IS NULL OR lease_until <= ?)
            """, (now, now))
        return cur.rowcount

    async def record_ingest_commit(
        self, conn: Any, commit: IngestCommit, lineage_id: str, version: int,
    ) -> None:
        now = datetime.now(UTC)
        elapsed = _ms(commit.lease.job.enqueued_at, now)
        ready = not commit.failed_chunks and not commit.pending_embed_chunks
        status = "READY" if ready else "FAILED" if commit.failed_chunks else "COMMITTED"
        cur = await self.execute(conn, """
            UPDATE ingest_jobs SET status = ?, lineage_id = ?, version = ?, committed_at = ?,
                parse_started_at = ?, parse_finished_at = ?, parse_ms = ?, commit_visible_ms = ?,
                vector_ready_at = ?, vector_ready_ms = ?, not_ready_duration_ms = ?,
                reparsed_pages = ?, skipped_pages = ?, embedded_items = ?, reused_chunks = ?,
                pending_embed_chunks = ?, error_message = ?, updated_at = ?,
                lease_token = NULL, lease_until = NULL
            WHERE job_id = ? AND collection_id = ? AND external_id = ?
              AND status = 'PARSING' AND lease_token = ? AND lease_until > ?
        """, (
            status, lineage_id, version, now, commit.parse_started_at, commit.parse_finished_at,
            commit.parse_ms, elapsed, now if ready else None, elapsed if ready else None,
            0.0 if ready else None, commit.reparsed_pages, commit.skipped_pages, commit.embedded_items,
            commit.reused_chunks, commit.pending_embed_chunks,
            "Some document chunks cannot be embedded." if commit.failed_chunks else "", now,
            commit.lease.job.job_id, commit.lease.job.collection_id, commit.lease.job.external_id,
            commit.lease.token, now,
        ))
        if cur.rowcount != 1:
            raise RuntimeError("Ingest lease lost before committing the document.")

    async def count_embedded_items(self, conn: Any, job_id: str, items: int) -> None:
        if items:
            await self.execute(conn, """
                UPDATE ingest_jobs SET embedded_items = embedded_items + ?
                WHERE status IN ('COMMITTED', 'FAILED') AND EXISTS (
                    SELECT 1 FROM embedding_jobs j WHERE j.job_id = ?
                      AND j.lineage_id = ingest_jobs.lineage_id AND j.version = ingest_jobs.version
                )
            """, (items, job_id))

    async def mark_ingest_jobs_vector_ready(self, lineage_id: str, version: int) -> int:
        row_lock = "FOR UPDATE" if self.postgres else ""
        async with self.connect(True) as conn:
            rows = await (await self.execute(conn, f"""
                SELECT j.* FROM ingest_jobs j
                WHERE j.lineage_id = ? AND j.version = ? AND {_RECONCILABLE} {row_lock}
            """, (lineage_id, version, _LEGACY_TOC_WAIT))).fetchall()
            if not rows:
                return 0
            live = "upper_inf(tx_period)" if self.postgres else "tx_to = '9999-12-31T23:59:59+00:00'"
            readiness_query = " UNION ALL ".join(
                f"SELECT embed_status AS status FROM {table} WHERE lineage_id = ? AND version = ? AND {live}"
                for table in ("chunks_active", "chunks_staged", "chunks_history")
            )
            readiness = await (await self.execute(
                conn, f"SELECT status, COUNT(*) AS n FROM ({readiness_query}) facts GROUP BY status",
                (lineage_id, version) * 3,
            )).fetchall()
            embeds = await (await self.execute(conn, """
                SELECT status, (job_kind = 'toc' AND last_error = ?) AS legacy_wait,
                       MAX(updated_at) AS updated_at, MAX(last_error) AS last_error
                FROM embedding_jobs WHERE lineage_id = ? AND version = ?
                GROUP BY status, legacy_wait
            """, (_LEGACY_TOC_WAIT, lineage_id, version))).fetchall()
            pending = sum(row["n"] for row in readiness if row["status"] == "PENDING")
            failure = next(
                (row["last_error"] or "Some document embeddings could not be built."
                 for row in embeds if row["status"] == "FAILED" and not row["legacy_wait"]),
                None,
            )
            if failure is None and any(row["status"] == "FAILED" for row in readiness):
                failure = "Some document chunks could not be embedded."
            if not readiness:
                failure = "Committed revision is no longer available."
            if failure is None and (pending or any(row["status"] != "DONE" for row in embeds)):
                now = datetime.now(UTC)
                if any(row["status"] == "FAILED" and row["legacy_wait"] for row in embeds):
                    # Older workers spent retry attempts waiting for chunks. Requeue only
                    # that exact false failure; real provider failures remain terminal.
                    await self.execute(conn, """
                        UPDATE embedding_jobs
                        SET status = 'PENDING', attempts = 0, next_retry_at = ?,
                            lease_token = NULL, lease_until = NULL, last_error = '', updated_at = ?
                        WHERE lineage_id = ? AND version = ? AND job_kind = 'toc'
                          AND status = 'FAILED' AND last_error = ?
                    """, (now, now, lineage_id, version, _LEGACY_TOC_WAIT))
                await self.execute(conn, f"""
                    UPDATE ingest_jobs AS j
                    SET status = 'COMMITTED', error_message = '', pending_embed_chunks = ?, updated_at = ?
                    WHERE j.lineage_id = ? AND j.version = ? AND {_RECONCILABLE}
                      AND (j.status = 'FAILED' OR j.pending_embed_chunks <> ?)
                """, (pending, now, lineage_id, version, _LEGACY_TOC_WAIT, pending))
                return 0
            for row in rows:
                await self._finish_vector_state(conn, _record(row), embeds, failure, pending)
        return len(rows)

    async def _finish_vector_state(
        self, conn: Any, job: IngestJobRecord, embeds: list[Any], failure: str | None, pending: int,
    ) -> None:
        committed = job.committed_at
        assert committed is not None
        ready_at = committed
        for row in embeds:
            stamp = row["updated_at"]
            ready_at = max(ready_at, datetime.fromisoformat(stamp) if isinstance(stamp, str) else stamp)
        await self.execute(conn, """
            UPDATE ingest_jobs SET status = ?, error_message = ?, pending_embed_chunks = ?,
                vector_ready_at = ?, vector_ready_ms = ?, not_ready_duration_ms = ?, updated_at = ?
            WHERE job_id = ? AND status = ?
        """, (
            "FAILED" if failure is not None else "READY", failure or "", pending,
            ready_at if failure is None else None,
            _ms(job.enqueued_at, ready_at) if failure is None else None,
            _ms(committed, ready_at) if failure is None else None,
            datetime.now(UTC), job.job_id, job.status,
        ))

    async def pending_ingest_revisions(self) -> list[tuple[str, str, int]]:
        async with self.connect(False) as conn:
            rows = await (await self.execute(conn, f"""
                SELECT DISTINCT c.tenant_id, j.lineage_id, j.version
                FROM ingest_jobs j JOIN collections c ON c.collection_id = j.collection_id
                WHERE {_RECONCILABLE}
            """, (_LEGACY_TOC_WAIT,))).fetchall()
        return [(row["tenant_id"], str(row["lineage_id"]), row["version"]) for row in rows]

    async def has_live_ingest_payload(self, job_id: str) -> bool:
        async with self.connect(False) as conn:
            row = await (await self.execute(conn, """
                SELECT 1 FROM ingest_jobs WHERE job_id = ? AND status IN ('QUEUED', 'PARSING')
            """, (job_id,))).fetchone()
        return row is not None
