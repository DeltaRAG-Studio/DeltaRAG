"""Recoverable Qdrant projection of the PostgreSQL active vector partition."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from deltarag.config import StorageConfig
from deltarag.storage.adapters import QdrantVectorAdapter
from deltarag.storage.postgres_vectors import parse_vector

if TYPE_CHECKING:
    from psycopg import AsyncConnection

BATCH_SIZE = 128


@dataclass
class ProjectionState:
    generation: int
    versions: dict[str, str]


class QdrantProjection:
    def __init__(self, cfg: StorageConfig) -> None:
        self.adapter = QdrantVectorAdapter(
            url=cfg.qdrant_url,
            api_key=cfg.resolved_qdrant_api_key(),
            collection_prefix=cfg.qdrant_collection_prefix,
            timeout=5.0,
            deleted_threshold=cfg.qdrant_deleted_threshold,
            vacuum_min_vector_number=cfg.qdrant_vacuum_min_vector_number,
        )
        self.states: dict[str, ProjectionState] = {}
        self.lock = asyncio.Lock()

    async def install(self, conn: AsyncConnection) -> None:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS qdrant_active_generation (
                singleton boolean PRIMARY KEY CHECK (singleton),
                generation bigint NOT NULL
            )
        """)
        await conn.execute("""
            INSERT INTO qdrant_active_generation VALUES (true, 0) ON CONFLICT DO NOTHING
        """)
        await conn.execute("""
            CREATE OR REPLACE FUNCTION bump_qdrant_active_generation() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                UPDATE qdrant_active_generation SET generation = generation + 1 WHERE singleton;
                RETURN NULL;
            END
            $$
        """)
        await conn.execute("""
            CREATE OR REPLACE TRIGGER track_qdrant_active_changes
                AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON chunks_active
                FOR EACH STATEMENT EXECUTE FUNCTION bump_qdrant_active_generation()
        """)

    @staticmethod
    def name(collection_id: str, dimension: int) -> str:
        return f"active_{collection_id}_{dimension}"

    async def generation(self, conn: AsyncConnection) -> int:
        cursor = await conn.execute(
            "SELECT generation FROM qdrant_active_generation WHERE singleton"
        )
        row = await cursor.fetchone()
        return row["generation"]

    async def sync(self, conn: AsyncConnection, collection_id: str, dimension: int) -> int:
        name = self.name(collection_id, dimension)
        generation = await self.generation(conn)
        previous = self.states.get(name)
        if previous is not None and generation == previous.generation:
            return generation
        await self.adapter.ensure_collection(name, dimension)
        cursor = await conn.execute(
            """
            SELECT a.chunk_id::text AS point_id, a.xmin::text AS row_version
            FROM chunks_active a
            JOIN collections c ON c.collection_id = a.collection_id
            WHERE a.collection_id = %s::uuid AND a.embed_status = 'READY'
              AND a.embedding IS NOT NULL AND c.embedding_dim = %s
              AND vector_norm(a.embedding) > 0
            """,
            (collection_id, dimension),
        )
        versions = {row["point_id"]: row["row_version"] for row in await cursor.fetchall()}
        old_ids = (
            set(await self.adapter.scroll_ids(name)) if previous is None else set(previous.versions)
        )
        changed = [
            point
            for point, row_version in versions.items()
            if previous is None or previous.versions.get(point) != row_version
        ]
        for start in range(0, len(changed), BATCH_SIZE):
            await self._upsert_batch(conn, name, dimension, changed[start : start + BATCH_SIZE])
        removed = sorted(old_ids.difference(versions))
        for start in range(0, len(removed), BATCH_SIZE):
            await self.adapter.delete_points(name, removed[start : start + BATCH_SIZE])
        self.states[name] = ProjectionState(generation, versions)
        return generation

    async def _upsert_batch(
        self, conn: AsyncConnection, name: str, dimension: int, point_ids: list[str]
    ) -> None:
        cursor = await conn.execute(
            """
            SELECT chunk_id::text AS point_id, modality, embedding,
                   extract(epoch FROM lower(valid_period)) AS valid_from,
                   CASE WHEN upper_inf(valid_period) THEN NULL
                        ELSE extract(epoch FROM upper(valid_period)) END AS valid_to
            FROM chunks_active
            WHERE chunk_id = ANY(%s::uuid[])
            """,
            (point_ids,),
        )
        points = []
        for row in await cursor.fetchall():
            high = row["valid_to"]
            points.append(
                {
                    "id": row["point_id"],
                    "vector": parse_vector(row["embedding"], dimension),
                    "payload": {
                        "modality": row["modality"],
                        "valid_from": float(row["valid_from"]),
                        "valid_to": float(high) if high is not None else 253402300799.0,
                    },
                }
            )
        await self.adapter.upsert_points(name, points)

    async def search(
        self,
        storage: Any,
        collection_id: str,
        vector: list[float],
        top_k: int,
        modality: str | None,
        as_of: datetime,
    ) -> list | None:
        name = self.name(collection_id, len(vector))
        async with self.lock:
            try:
                async with storage.acquire_connection() as conn, conn.transaction():
                    await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    if storage.rls_enabled:
                        cursor = await conn.execute(
                            "SELECT 1 FROM collections WHERE collection_id = %s::uuid", (collection_id,)
                        )
                        if await cursor.fetchone() is None:
                            return []
                    generation = await self.sync(conn, collection_id, len(vector))
                now = as_of.timestamp()
                matches = await self.adapter.search_points(
                    name,
                    vector,
                    top_k=top_k,
                    filters={
                        "modality": modality,
                        "valid_from": {"lte": now},
                        "valid_to": {"gt": now},
                    },
                )
                async with storage.acquire_connection() as conn, conn.transaction():
                    await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    if generation != await self.generation(conn):
                        return None
                    cursor = await conn.execute(
                        """
                        SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                        FROM chunks_active c JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                        WHERE c.collection_id = %s::uuid AND c.chunk_id = ANY(%s::uuid[])
                          AND c.embed_status = 'READY' AND c.valid_period @> %s::timestamptz
                        """,
                        (collection_id, [point for point, _, _ in matches], as_of),
                    )
                    rows = {str(row["chunk_id"]): row for row in await cursor.fetchall()}
                return [
                    (storage._row_to_chunk(rows[point], status="CURRENT"), score)
                    for point, score, _ in matches
                    if point in rows
                ]
            except Exception:
                self.states.pop(name, None)
                raise
