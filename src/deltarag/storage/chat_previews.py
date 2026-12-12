"""Use durable chat ACLs as the preview ledger, including pre-upgrade rows."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from deltarag.storage.tenant_context import system_rls_bypass


class PreviewLimitExceeded(Exception):
    pass


class ChatPreviewStore:
    def __init__(
        self, connect: Callable[[bool], AbstractAsyncContextManager[Any]], *, postgres: bool,
    ) -> None:
        self.connect = connect
        self.postgres = postgres

    async def _execute(self, conn: Any, sql: str, args: tuple) -> Any:
        return await conn.execute(sql.replace("?", "%s") if self.postgres else sql, args)

    async def _lock_blob(self, conn: Any, uri: str) -> None:
        if self.postgres:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (uri,))

    @asynccontextmanager
    async def guard_collection(self, uri: str) -> AsyncIterator[bool]:
        # Re-check on the same connection as the lock, including other workspaces.
        with system_rls_bypass("Check references before collecting a chat preview"):
            async with self.connect(True) as conn:
                await self._lock_blob(conn, uri)
                query = (
                    "SELECT 1 FROM blob_acl WHERE blob_uri = ? "
                    "UNION ALL SELECT 1 FROM blob_refs WHERE blob_uri = ? AND ref_count > 0 "
                    "UNION ALL SELECT 1 FROM chunks_active WHERE blob_uri = ? OR hi_res_blob_uri = ? "
                    "UNION ALL SELECT 1 FROM chunks_staged WHERE blob_uri = ? OR hi_res_blob_uri = ? "
                    "UNION ALL SELECT 1 FROM chunks_history WHERE blob_uri = ? OR hi_res_blob_uri = ? LIMIT 1"
                )
                yield await (await self._execute(conn, query, (uri,) * 8)).fetchone() is None

    @asynccontextmanager
    async def reserve(
        self, conversation_id: str, tenant: str, owner: str, uris: set[str], limit: int,
    ) -> AsyncIterator[None]:
        # SQLite uses BEGIN IMMEDIATE. PostgreSQL serializes the count and batch
        # by tenant and locks the conversation against concurrent deletion.
        async with self.connect(True) as conn:
            if self.postgres:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("previews:" + tenant,),
                )
            query = "SELECT 1 FROM chat_conversations WHERE conversation_id = ? AND tenant_id = ?"
            if self.postgres:
                query += " FOR UPDATE"
            if not await (await self._execute(conn, query, (conversation_id, tenant))).fetchone():
                raise KeyError("Conversation not found.")
            now = datetime.now(UTC)
            for uri in sorted(uris):
                await self._lock_blob(conn, uri)
                await self._execute(
                    conn,
                    "INSERT INTO blob_acl (blob_uri, resource_kind, resource_id, tenant_id, owner_user_id, created_at) "
                    "VALUES (?, 'chat_attachment', ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (uri, conversation_id, tenant, owner, now if self.postgres else now.isoformat()),
                )
            count = await (await self._execute(
                conn, "SELECT count(*) AS n FROM blob_acl WHERE tenant_id = ? AND resource_kind = 'chat_attachment'",
                (tenant,),
            )).fetchone()
            if count["n"] > limit:
                raise PreviewLimitExceeded
            yield

    async def delete_conversation(self, conversation_id: str) -> list[str] | None:
        """Commit the conversation, share and ACL removal before any physical GC."""
        async with self.connect(True) as conn:
            args = (conversation_id,)
            await self._execute(conn, "DELETE FROM conversation_shares WHERE conversation_id = ?", args)
            removed = await self._execute(conn, "DELETE FROM chat_conversations WHERE conversation_id = ?", args)
            if not removed.rowcount:
                return None
            rows = await (await self._execute(
                conn, "DELETE FROM blob_acl WHERE resource_kind = 'chat_attachment' AND resource_id = ? "
                "RETURNING blob_uri", args,
            )).fetchall()
            return [row["blob_uri"] for row in rows]
