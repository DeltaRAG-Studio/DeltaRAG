"""Database lease that serializes one document's read-modify-write across processes."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any
from uuid import uuid4

from deltarag.storage.bitemporal import ensure_utc

DOCUMENT_LEASE_SECONDS = 60.0


class DocumentLeaseStore:
    def __init__(
        self,
        connect: Callable[[bool], AbstractAsyncContextManager[Any]],
        *,
        postgres: bool,
    ) -> None:
        self.connect = connect
        self.postgres = postgres

    def _clock(self) -> str:
        return "NOW()" if self.postgres else "datetime('now')"

    def _deadline(self) -> str:
        if self.postgres:
            return "NOW() + (? * INTERVAL '1 second')"
        return "datetime('now', ?)"

    def _duration(self, lease_seconds: float) -> float | str:
        if self.postgres:
            return lease_seconds
        return f"{lease_seconds:+.3f} seconds"

    async def execute(self, conn: Any, query: str, args: tuple = ()) -> Any:
        if self.postgres:
            query = query.replace("?", "%s")
        else:
            args = tuple(
                ensure_utc(arg).isoformat(timespec="microseconds")
                if isinstance(arg, datetime)
                else arg
                for arg in args
            )
        return await conn.execute(query, args)

    async def claim(
        self,
        collection_id: str,
        external_id: str,
        lease_seconds: float,
    ) -> str | None:
        token = uuid4().hex
        clock, deadline = self._clock(), self._deadline()
        async with self.connect(True) as conn:
            row = await (
                await self.execute(
                    conn,
                    f"""
                INSERT INTO document_write_leases (collection_id, external_id, token, lease_until)
                VALUES (?, ?, ?, {deadline})
                ON CONFLICT (collection_id, external_id) DO UPDATE
                SET token = excluded.token, lease_until = excluded.lease_until
                WHERE document_write_leases.lease_until <= {clock}
                RETURNING token
            """,
                    (collection_id, external_id, token, self._duration(lease_seconds)),
                )
            ).fetchone()
        if row is None:
            return None
        claimed = row["token"] if hasattr(row, "keys") else row[0]
        return token if claimed == token else None

    async def renew(
        self,
        collection_id: str,
        external_id: str,
        token: str,
        lease_seconds: float,
    ) -> bool:
        clock, deadline = self._clock(), self._deadline()
        async with self.connect(True) as conn:
            cursor = await self.execute(
                conn,
                f"""
                UPDATE document_write_leases SET lease_until = {deadline}
                WHERE collection_id = ? AND external_id = ? AND token = ? AND lease_until > {clock}
            """,
                (self._duration(lease_seconds), collection_id, external_id, token),
            )
        return cursor.rowcount == 1

    async def release(self, collection_id: str, external_id: str, token: str) -> None:
        async with self.connect(True) as conn:
            await self.execute(
                conn,
                """
                DELETE FROM document_write_leases
                WHERE collection_id = ? AND external_id = ? AND token = ?
            """,
                (collection_id, external_id, token),
            )
