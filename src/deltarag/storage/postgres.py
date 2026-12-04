from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from deltarag.models import (
    BBox,
    ChunkRecord,
    CollectionInfo,
    ConcurrencyConflictError,
    CrossRefEdge,
    DiffEvent,
    DiffSummary,
    DocLineage,
    DocVersion,
    LineageEdge,
    Modality,
    TocNode,
    TocNodeVector,
)
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc, partition_for_valid, subtract_valid
from deltarag.storage.sqlite import _bm25_score_rows


def _vec_literal(vec: list[float] | None) -> str | None:
    if vec is None:
        return None
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


def _parse_vec(val: Any) -> list[float] | None:
    if val is None:
        return None
    if isinstance(val, list):
        return [float(x) for x in val]
    if isinstance(val, str):
        s = val.strip("[]")
        if not s:
            return []
        return [float(x) for x in s.split(",")]
    return list(val)


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class PostgresStorage(StorageBackend):
    """Production PostgreSQL (ParadeDB / PG 18+) v0.2 Three-Partition Bi-Temporal Storage."""

    backend_name = "postgres"

    def __init__(self, dsn: str, default_dim: int = 1024) -> None:
        self.dsn = dsn
        self.default_dim = default_dim
        self._pool: AsyncConnectionPool | None = None

    @property
    def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("PostgresStorage not initialized; call await init() first.")
        return self._pool

    async def init(self) -> None:
        self._pool = AsyncConnectionPool(
            conninfo=self.dsn,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        await self._pool.open()
        async with self.pool.connection() as conn:
            await conn.execute("SELECT 1")
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_settings (
                    key        TEXT PRIMARY KEY,
                    value_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_conversations (
                    conversation_id TEXT PRIMARY KEY,
                    collection_name TEXT NOT NULL DEFAULT 'default',
                    title           TEXT NOT NULL DEFAULT 'New Chat',
                    model           TEXT NOT NULL DEFAULT '',
                    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_messages (
                    message_id       TEXT PRIMARY KEY,
                    conversation_id  TEXT NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
                    role             TEXT NOT NULL,
                    content          TEXT NOT NULL DEFAULT '',
                    thinking         TEXT NOT NULL DEFAULT '',
                    tool_calls_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
                    attachments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                    model            TEXT NOT NULL DEFAULT '',
                    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
                    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS doc_version_chunks (
                    id              BIGSERIAL PRIMARY KEY,
                    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                    version         INT NOT NULL,
                    chunk_id        UUID NOT NULL,
                    anchor_id       UUID NOT NULL,
                    modality        TEXT NOT NULL,
                    exact_hash      TEXT NOT NULL,
                    perceptual_hash TEXT,
                    section_path    TEXT NOT NULL DEFAULT '',
                    text_content    TEXT NOT NULL DEFAULT '',
                    blob_uri        TEXT,
                    page_num        INT,
                    bbox            JSONB,
                    UNIQUE(lineage_id, version, chunk_id)
                )
                """
            )
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_version_chunks_lookup
                ON doc_version_chunks (lineage_id, version)
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS embedding_cache (
                    cache_key         TEXT PRIMARY KEY,
                    model_fingerprint TEXT NOT NULL,
                    dimensions        INT NOT NULL,
                    embedding         VECTOR NOT NULL,
                    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.execute(
                "ALTER TABLE doc_versions ADD COLUMN IF NOT EXISTS page_fingerprints JSONB NOT NULL DEFAULT '{}'::jsonb"
            )
            await conn.execute(
                "ALTER TABLE chunk_lineage_edges DROP CONSTRAINT IF EXISTS chunk_lineage_edges_relation_type_check"
            )
            await conn.execute(
                """
                ALTER TABLE chunk_lineage_edges
                ADD CONSTRAINT chunk_lineage_edges_relation_type_check
                CHECK (relation_type IN ('modified', 'shifted', 'split', 'merged'))
                """
            )
            # Normalize any legacy explicit 'infinity' range upper bounds to SQL NULL so upper_inf() is always true
            for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                await conn.execute(
                    f"""
                    UPDATE {tbl}
                    SET valid_period = tstzrange(lower(valid_period), NULL, '[)')
                    WHERE NOT upper_inf(valid_period) AND upper(valid_period) = 'infinity'::timestamptz
                    """
                )
                await conn.execute(
                    f"""
                    UPDATE {tbl}
                    SET tx_period = tstzrange(lower(tx_period), NULL, '[)')
                    WHERE NOT upper_inf(tx_period) AND upper(tx_period) = 'infinity'::timestamptz
                    """
                )
            await conn.commit()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _row_to_chunk(
        self,
        row: dict[str, Any],
        *,
        status: str,
        include_embedding: bool = False,
    ) -> ChunkRecord:
        bbox = BBox.model_validate(row["bbox"]) if row.get("bbox") else None
        vf = row.get("valid_from")
        vt = row.get("valid_to")
        if vf is None and row.get("valid_period") is not None:
            vf = row["valid_period"].lower
            vt = row["valid_period"].upper
        tf = row.get("tx_from")
        tt = row.get("tx_to")
        if tf is None and row.get("tx_period") is not None:
            tf = row["tx_period"].lower
            tt = row["tx_period"].upper

        return ChunkRecord(
            chunk_id=str(row["chunk_id"]),
            collection_id=str(row["collection_id"]),
            lineage_id=str(row["lineage_id"]),
            anchor_id=str(row["anchor_id"]),
            version=int(row["version"]),
            generation=int(row.get("generation", 1)),
            modality=row["modality"],
            exact_hash=row["exact_hash"],
            perceptual_hash=row.get("perceptual_hash"),
            section_path=row.get("section_path") or "",
            text_content=row.get("text_content") or "",
            blob_uri=row.get("blob_uri"),
            hi_res_blob_uri=row.get("hi_res_blob_uri"),
            page_num=row.get("page_num"),
            bbox=bbox,
            valid_from=_utc(vf),
            valid_to=_utc(vt) if vt else None,
            tx_from=_utc(tf) if tf else None,
            tx_to=_utc(tt) if tt else None,
            status=status,  # type: ignore[arg-type]
            embed_status=row.get("embed_status", "READY"),
            doc_title=row.get("doc_title") or "",
            external_id=row.get("external_id") or "",
            embedding=_parse_vec(row.get("embedding")) if include_embedding else None,
        )

    async def _enrich_collection(self, conn: AsyncConnection, row: dict[str, Any]) -> CollectionInfo:
        cid = row["collection_id"]
        r1 = await (await conn.execute("SELECT COUNT(*) AS c FROM chunks_active WHERE collection_id = %s", (cid,))).fetchone()
        r2 = await (await conn.execute("SELECT COUNT(*) AS c FROM chunks_staged WHERE collection_id = %s", (cid,))).fetchone()
        r3 = await (await conn.execute("SELECT COUNT(*) AS c FROM chunks_history WHERE collection_id = %s", (cid,))).fetchone()
        r4 = await (
            await conn.execute(
                "SELECT COUNT(*) AS c FROM doc_lineages WHERE collection_id = %s AND is_deleted = FALSE",
                (cid,),
            )
        ).fetchone()
        return CollectionInfo(
            collection_id=str(cid),
            name=row["name"],
            description=row["description"],
            embed_provider=row["embed_provider"],
            embed_model=row["embed_model"],
            embedding_dim=int(row["embedding_dim"]),
            churn_deletes=int(row["churn_deletes"]),
            active_chunks=int(r1["c"]),
            staged_chunks=int(r2["c"]),
            history_chunks=int(r3["c"]),
            document_count=int(r4["c"]),
            created_at=_utc(row["created_at"]),
        )

    async def create_collection(
        self,
        name: str,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        description: str = "",
    ) -> CollectionInfo:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """
                INSERT INTO collections (name, description, embed_provider, embed_model, embedding_dim)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING *
                """,
                (name, description, embed_provider, embed_model, embedding_dim),
            )
            row = await cur.fetchone()
            await conn.commit()
            assert row is not None
            return await self._enrich_collection(conn, row)

    async def get_collection(self, name: str) -> CollectionInfo | None:
        async with self.pool.connection() as conn:
            row = await (await conn.execute("SELECT * FROM collections WHERE name = %s", (name,))).fetchone()
            return await self._enrich_collection(conn, row) if row else None

    async def list_collections(self) -> list[CollectionInfo]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("SELECT * FROM collections ORDER BY created_at DESC")).fetchall()
            return [await self._enrich_collection(conn, r) for r in rows]

    async def delete_collection(self, name: str) -> list[str]:
        async with self.pool.connection() as conn:
            row = await (await conn.execute("SELECT collection_id FROM collections WHERE name = %s", (name,))).fetchone()
            if not row:
                return []
            cid = row["collection_id"]
            bcur = await conn.execute(
                """
                SELECT blob_uri FROM chunks_active WHERE collection_id = %s AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_staged WHERE collection_id = %s AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_history WHERE collection_id = %s AND blob_uri IS NOT NULL
                """,
                (cid, cid, cid),
            )
            blobs = [r["blob_uri"] for r in await bcur.fetchall()]
            await conn.execute("DELETE FROM collections WHERE collection_id = %s", (cid,))
            purged = await self._decrement_blobs(conn, blobs)
            await conn.commit()
            return purged

    async def _decrement_blobs(self, conn: AsyncConnection, blob_uris: list[str]) -> list[str]:
        purged: list[str] = []
        counts: dict[str, int] = {}
        for u in blob_uris:
            if u:
                counts[u] = counts.get(u, 0) + 1
        for uri, cnt in counts.items():
            row = await (
                await conn.execute(
                    "UPDATE blob_refs SET ref_count = ref_count - %s WHERE blob_uri = %s RETURNING ref_count",
                    (cnt, uri),
                )
            ).fetchone()
            if row and int(row["ref_count"]) <= 0:
                await conn.execute("DELETE FROM blob_refs WHERE blob_uri = %s", (uri,))
                purged.append(uri)
        return purged

    async def _row_to_lineage(self, conn: AsyncConnection, row: dict[str, Any]) -> DocLineage:
        lid = row["lineage_id"]
        mcur = await conn.execute(
            "SELECT modality, COUNT(*) AS c FROM chunks_active WHERE lineage_id = %s GROUP BY modality",
            (lid,),
        )
        mcounts = {r["modality"]: int(r["c"]) for r in await mcur.fetchall()}
        scur = await conn.execute(
            "SELECT COUNT(*) AS c FROM chunks_staged WHERE lineage_id = %s", (lid,)
        )
        staged_c = int((await scur.fetchone())["c"])
        toc_raw = row["active_toc"] or []
        return DocLineage(
            lineage_id=str(lid),
            collection_id=str(row["collection_id"]),
            external_id=row["external_id"],
            title=row["title"],
            source_format=row["source_format"],
            current_version=int(row["current_version"]),
            is_deleted=bool(row["is_deleted"]),
            page_fingerprints=row["page_fingerprints"] or {},
            active_toc=[TocNode.model_validate(n) for n in toc_raw],
            active_text_chunks=mcounts.get("text", 0),
            active_visual_chunks=mcounts.get("visual_region", 0),
            staged_chunks=staged_c,
            updated_at=_utc(row["updated_at"]),
        )

    async def get_lineage_by_external_id(self, collection_id: str, external_id: str) -> DocLineage | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM doc_lineages WHERE collection_id = %s AND external_id = %s",
                    (collection_id, external_id),
                )
            ).fetchone()
            return await self._row_to_lineage(conn, row) if row else None

    async def get_lineage(self, lineage_id: str) -> DocLineage | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM doc_lineages WHERE lineage_id = %s", (lineage_id,))
            ).fetchone()
            return await self._row_to_lineage(conn, row) if row else None

    async def list_lineages(self, collection_id: str, include_deleted: bool = True) -> list[DocLineage]:
        sql = "SELECT * FROM doc_lineages WHERE collection_id = %s"
        if not include_deleted:
            sql += " AND is_deleted = FALSE"
        sql += " ORDER BY updated_at DESC"
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql, (collection_id,))).fetchall()
            return [await self._row_to_lineage(conn, r) for r in rows]

    async def get_active_chunks_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """
                SELECT c.*, c.embedding::text AS embedding, l.title AS doc_title, l.external_id AS external_id
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.lineage_id = %s
                ORDER BY c.page_num ASC, c.id ASC
                """,
                (lineage_id,),
            )
            return [
                self._row_to_chunk(r, status="CURRENT", include_embedding=True)
                for r in await cur.fetchall()
            ]

    async def get_live_facts_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        out: list[ChunkRecord] = []
        async with self.pool.connection() as conn:
            for table, status in [
                ("chunks_active", "CURRENT"),
                ("chunks_staged", "STAGED"),
                ("chunks_history", "SUPERSEDED"),
            ]:
                cur = await conn.execute(
                    f"""
                    SELECT c.*, c.embedding::text AS embedding, l.title AS doc_title, l.external_id AS external_id
                    FROM {table} c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.lineage_id = %s::uuid AND upper_inf(c.tx_period)
                    ORDER BY lower(c.valid_period) ASC, c.page_num ASC, c.id ASC
                    """,
                    (lineage_id,),
                )
                out.extend(
                    self._row_to_chunk(r, status=status, include_embedding=True)
                    for r in await cur.fetchall()
                )
        return out

    async def get_chunks_for_version(self, lineage_id: str, version: int) -> list[ChunkRecord]:
        ver = await self.get_version(lineage_id, version)
        if not ver:
            return []
        lin = await self.get_lineage(lineage_id)
        doc_title = lin.title if lin else ""
        external_id = lin.external_id if lin else ""
        collection_id = lin.collection_id if lin else ""

        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """
                SELECT * FROM doc_version_chunks
                WHERE lineage_id = %s::uuid AND version = %s
                ORDER BY page_num ASC, id ASC
                """,
                (lineage_id, version),
            )
            snap_rows = await cur.fetchall()
            if snap_rows:
                return [
                    ChunkRecord(
                        chunk_id=str(r["chunk_id"]),
                        collection_id=collection_id,
                        lineage_id=lineage_id,
                        anchor_id=str(r["anchor_id"]),
                        version=version,
                        generation=version,
                        modality=r["modality"],
                        exact_hash=r["exact_hash"],
                        perceptual_hash=r.get("perceptual_hash"),
                        section_path=r.get("section_path") or "",
                        text_content=r.get("text_content") or "",
                        blob_uri=r.get("blob_uri"),
                        page_num=r.get("page_num"),
                        bbox=BBox.model_validate(r["bbox"]) if r.get("bbox") else None,
                        valid_from=ver.valid_from or ver.committed_at,
                        valid_to=ver.valid_to,
                        tx_from=ver.committed_at,
                        status="CURRENT" if (lin and version == lin.current_version) else "SUPERSEDED",
                        doc_title=doc_title,
                        external_id=external_id,
                    )
                    for r in snap_rows
                ]

            if ver.diff_summary.total_new_units == 0:
                return []

            ts_tx = _utc(ver.committed_at)
            out: list[ChunkRecord] = []
            for table, status in [
                ("chunks_active", "CURRENT"),
                ("chunks_staged", "STAGED"),
                ("chunks_history", "SUPERSEDED"),
            ]:
                cur = await conn.execute(
                    f"""
                    SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                    FROM {table} c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.lineage_id = %s::uuid AND c.tx_period @> %s::timestamptz
                    """,
                    (lineage_id, ts_tx),
                )
                out.extend(self._row_to_chunk(r, status=status) for r in await cur.fetchall())
        out.sort(key=lambda c: (c.page_num or 0, c.section_path, c.chunk_id))
        return out

    async def _row_to_version(self, row: dict[str, Any]) -> DocVersion:
        edges = await self.list_lineage_edges(str(row["lineage_id"]), int(row["version"]))
        return DocVersion(
            version_id=str(row["version_id"]),
            lineage_id=str(row["lineage_id"]),
            version=int(row["version"]),
            committed_at=_utc(row["committed_at"]),
            valid_from=_utc(row["valid_from"]) if row.get("valid_from") else None,
            valid_to=_utc(row["valid_to"]) if row.get("valid_to") else None,
            toc_tree=[TocNode.model_validate(n) for n in (row["toc_tree"] or [])],
            diff_summary=DiffSummary.model_validate(row["diff_summary"] or {}),
            diff_events=[DiffEvent.model_validate(e) for e in (row["diff_events"] or [])],
            lineage_edges=edges,
        )

    async def get_version(self, lineage_id: str, version: int) -> DocVersion | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM doc_versions WHERE lineage_id = %s AND version = %s",
                    (lineage_id, version),
                )
            ).fetchone()
            return await self._row_to_version(row) if row else None

    async def list_versions(self, lineage_id: str) -> list[DocVersion]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM doc_versions WHERE lineage_id = %s ORDER BY version DESC",
                    (lineage_id,),
                )
            ).fetchall()
            return [await self._row_to_version(r) for r in rows]

    async def list_lineage_edges(
        self,
        lineage_id: str,
        version: int | None = None,
        *,
        from_version_exclusive: int | None = None,
        to_version_inclusive: int | None = None,
    ) -> list[LineageEdge]:
        async with self.pool.connection() as conn:
            if from_version_exclusive is not None and to_version_inclusive is not None:
                rows = await (
                    await conn.execute(
                        """
                        SELECT * FROM chunk_lineage_edges
                        WHERE lineage_id = %s::uuid AND version > %s AND version <= %s
                        ORDER BY version ASC
                        """,
                        (lineage_id, from_version_exclusive, to_version_inclusive),
                    )
                ).fetchall()
            elif version is not None:
                rows = await (
                    await conn.execute(
                        "SELECT * FROM chunk_lineage_edges WHERE lineage_id = %s::uuid AND version = %s",
                        (lineage_id, version),
                    )
                ).fetchall()
            else:
                rows = await (
                    await conn.execute(
                        "SELECT * FROM chunk_lineage_edges WHERE lineage_id = %s::uuid ORDER BY version DESC",
                        (lineage_id,),
                    )
                ).fetchall()
            return [
                LineageEdge(
                    edge_id=str(r["edge_id"]),
                    parent_chunk_id=str(r["parent_chunk_id"]),
                    child_chunk_id=str(r["child_chunk_id"]),
                    relation_type=r["relation_type"],
                    similarity=float(r["similarity"]),
                    containment_score=float(r["containment_score"])
                    if r["containment_score"] is not None
                    else None,
                    parent_section=r["parent_section"],
                    child_section=r["child_section"],
                )
                for r in rows
            ]

    async def get_cached_embeddings(self, cache_keys: list[str]) -> dict[str, list[float]]:
        if not cache_keys:
            return {}
        unique_keys = list(dict.fromkeys(cache_keys))
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT cache_key, embedding::text AS embedding FROM embedding_cache WHERE cache_key = ANY(%s)",
                    (unique_keys,),
                )
            ).fetchall()
        out: dict[str, list[float]] = {}
        for r in rows:
            vec = _parse_vec(r["embedding"])
            if vec is not None:
                out[r["cache_key"]] = vec
        return out

    async def put_cached_embeddings(
        self,
        entries: list[tuple[str, str, int, list[float]]],
    ) -> None:
        if not entries:
            return
        async with self.pool.connection() as conn, conn.transaction():
            for key, model_fp, dim, vec in entries:
                await conn.execute(
                    """
                    INSERT INTO embedding_cache (cache_key, model_fingerprint, dimensions, embedding)
                    VALUES (%s, %s, %s, %s::vector)
                    ON CONFLICT (cache_key) DO NOTHING
                    """,
                    (key, model_fp, dim, _vec_literal(vec)),
                )

    async def get_cross_refs_for_chunks(self, chunk_ids: list[str]) -> dict[str, list[CrossRefEdge]]:
        if not chunk_ids:
            return {}
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM cross_ref_edges WHERE source_chunk_id = ANY(%s::uuid[])",
                    (chunk_ids,),
                )
            ).fetchall()
            out: dict[str, list[CrossRefEdge]] = {}
            for r in rows:
                e = CrossRefEdge(
                    source_chunk_id=str(r["source_chunk_id"]),
                    target_ref_text=r["target_ref_text"],
                    target_section_path=r["target_section_path"],
                    ref_type=r["ref_type"],
                )
                out.setdefault(e.source_chunk_id, []).append(e)
            return out

    async def get_recent_commits(self, collection_id: str, limit: int = 20) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT v.version_id::text, v.lineage_id::text, v.version, v.committed_at, v.valid_from, v.diff_summary,
                           l.external_id, l.title, l.source_format
                    FROM doc_versions v
                    JOIN doc_lineages l ON v.lineage_id = l.lineage_id
                    WHERE l.collection_id = %s
                    ORDER BY v.committed_at DESC
                    LIMIT %s
                    """,
                    (collection_id, limit),
                )
            ).fetchall()
            return [
                {
                    "version_id": r["version_id"],
                    "lineage_id": r["lineage_id"],
                    "external_id": r["external_id"],
                    "title": r["title"],
                    "source_format": r["source_format"],
                    "version": int(r["version"]),
                    "committed_at": _utc(r["committed_at"]).isoformat(),
                    "valid_from": _utc(r["valid_from"]).isoformat() if r.get("valid_from") else None,
                    "diff_summary": r["diff_summary"] or {},
                }
                for r in rows
            ]

    async def _insert_chunk_row(
        self,
        conn: AsyncConnection,
        table: str,
        *,
        chunk_id: str,
        collection_id: str,
        lineage_id: str,
        anchor_id: str,
        version: int,
        generation: int,
        modality: str,
        exact_hash: str,
        perceptual_hash: str | None,
        section_path: str,
        text_content: str,
        blob_uri: str | None,
        hi_res_blob_uri: str | None,
        page_num: int | None,
        bbox_json: str | None,
        valid_from: datetime,
        valid_to: datetime | None,
        tx_from: datetime,
        tx_to: datetime | None,
        embed_status: str,
        embedding_lit: str | None,
    ) -> None:
        await conn.execute(
            f"""
            INSERT INTO {table} (
                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                exact_hash, perceptual_hash, section_path, text_content,
                blob_uri, hi_res_blob_uri, page_num, bbox,
                valid_period, tx_period, embed_status, embedding
            ) VALUES (
                %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s::jsonb,
                tstzrange(%s::timestamptz, %s::timestamptz, '[)'),
                tstzrange(%s::timestamptz, %s::timestamptz, '[)'),
                %s, %s::vector
            )
            """,
            (
                chunk_id,
                collection_id,
                lineage_id,
                anchor_id,
                version,
                generation,
                modality,
                exact_hash,
                perceptual_hash,
                section_path,
                text_content,
                blob_uri,
                hi_res_blob_uri,
                page_num,
                bbox_json,
                ensure_utc(valid_from),
                ensure_utc(valid_to) if valid_to is not None else None,
                ensure_utc(tx_from),
                ensure_utc(tx_to) if tx_to is not None else None,
                embed_status,
                embedding_lit,
            ),
        )

    async def _increment_blob_ref(self, conn: AsyncConnection, uri: str | None) -> None:
        if not uri:
            return
        await conn.execute(
            "UPDATE blob_refs SET ref_count = ref_count + 1 WHERE blob_uri = %s",
            (uri,),
        )

    async def _apply_interval_subtraction(
        self,
        conn: AsyncConnection,
        *,
        collection_id: str,
        chunk_ids: list[str],
        cut_vf: datetime,
        cut_vt: datetime | None,
        tx_now: datetime,
    ) -> int:
        if not chunk_ids:
            return 0
        ts_tx = ensure_utc(tx_now)
        active_removed = 0

        for src_table in ("chunks_active", "chunks_staged", "chunks_history"):
            rows = await (
                await conn.execute(
                    f"""
                    SELECT *, embedding::text AS embedding_txt
                    FROM {src_table}
                    WHERE chunk_id = ANY(%s::uuid[]) AND upper_inf(tx_period)
                    """,
                    (chunk_ids,),
                )
            ).fetchall()
            for r in rows:
                vp = r["valid_period"]
                tp = r["tx_period"]
                old_vf = ensure_utc(vp.lower)
                old_vt = None if vp.upper_inf else ensure_utc(vp.upper)
                old_tf = ensure_utc(tp.lower)
                residuals = subtract_valid(old_vf, old_vt, cut_vf, cut_vt)
                if residuals is None:
                    continue

                bbox_val = json.dumps(r["bbox"], ensure_ascii=False) if r.get("bbox") is not None else None
                if src_table == "chunks_history":
                    await conn.execute(
                        """
                        UPDATE chunks_history
                        SET tx_period = tstzrange(lower(tx_period), %s, '[)')
                        WHERE chunk_id = %s::uuid
                        """,
                        (ts_tx, r["chunk_id"]),
                    )
                else:
                    await self._insert_chunk_row(
                        conn,
                        "chunks_history",
                        chunk_id=str(r["chunk_id"]),
                        collection_id=str(r["collection_id"]),
                        lineage_id=str(r["lineage_id"]),
                        anchor_id=str(r["anchor_id"]),
                        version=int(r["version"]),
                        generation=int(r["generation"]),
                        modality=r["modality"],
                        exact_hash=r["exact_hash"],
                        perceptual_hash=r["perceptual_hash"],
                        section_path=r["section_path"],
                        text_content=r["text_content"],
                        blob_uri=r["blob_uri"],
                        hi_res_blob_uri=r["hi_res_blob_uri"],
                        page_num=r["page_num"],
                        bbox_json=bbox_val,
                        valid_from=old_vf,
                        valid_to=old_vt,
                        tx_from=old_tf,
                        tx_to=ts_tx,
                        embed_status=r["embed_status"],
                        embedding_lit=r["embedding_txt"],
                    )
                    await conn.execute(
                        f"DELETE FROM {src_table} WHERE chunk_id = %s::uuid",
                        (r["chunk_id"],),
                    )
                    if src_table == "chunks_active":
                        active_removed += 1

                for res_vf, res_vt in residuals:
                    dest_table = partition_for_valid(res_vf, res_vt, ts_tx)
                    await self._insert_chunk_row(
                        conn,
                        dest_table,
                        chunk_id=str(uuid.uuid4()),
                        collection_id=str(r["collection_id"]),
                        lineage_id=str(r["lineage_id"]),
                        anchor_id=str(r["anchor_id"]),
                        version=int(r["version"]),
                        generation=int(r["generation"]),
                        modality=r["modality"],
                        exact_hash=r["exact_hash"],
                        perceptual_hash=r["perceptual_hash"],
                        section_path=r["section_path"],
                        text_content=r["text_content"],
                        blob_uri=r["blob_uri"],
                        hi_res_blob_uri=r["hi_res_blob_uri"],
                        page_num=r["page_num"],
                        bbox_json=bbox_val,
                        valid_from=res_vf,
                        valid_to=res_vt,
                        tx_from=ts_tx,
                        tx_to=None,
                        embed_status=r["embed_status"],
                        embedding_lit=r["embedding_txt"],
                    )
                    await self._increment_blob_ref(conn, r["blob_uri"])
                    await self._increment_blob_ref(conn, r["hi_res_blob_uri"])

        if active_removed > 0:
            await conn.execute(
                "UPDATE collections SET churn_deletes = churn_deletes + %s WHERE collection_id = %s::uuid",
                (active_removed, collection_id),
            )
        return active_removed

    async def commit_delta(
        self,
        *,
        collection_id: str,
        external_id: str,
        title: str,
        source_format: str,
        page_fingerprints: dict[str, str],
        toc_tree: list[TocNode],
        toc_vectors: list[TocNodeVector],
        diff_summary: DiffSummary,
        diff_events: list[DiffEvent],
        lineage_edges: list[LineageEdge],
        cross_refs: list[CrossRefEdge],
        expired_chunk_ids: list[str],
        shifted_updates: list[dict[str, Any]],
        inserted_chunks: list[ChunkRecord],
        new_blobs: list[tuple[str, str, int]],
        committed_at: datetime,
        valid_from: datetime,
        valid_to: datetime | None = None,
        is_staged: bool = False,
        expected_base_version: int | None = None,
        version_snapshot_chunks: list[ChunkRecord] | None = None,
        use_commit_time_as_valid_from: bool = False,
    ) -> tuple[DocLineage, int]:
        _ = is_staged
        toc_json = json.dumps([n.model_dump() for n in toc_tree], ensure_ascii=False)
        fps_json = json.dumps(page_fingerprints, ensure_ascii=False)

        async with self.pool.connection() as conn:
            async with conn.transaction():
                existing = await (
                    await conn.execute(
                        """
                        SELECT * FROM doc_lineages
                        WHERE collection_id = %s::uuid AND external_id = %s
                        FOR UPDATE
                        """,
                        (collection_id, external_id),
                    )
                ).fetchone()

                actual_base = int(existing["current_version"]) if existing else 0
                if expected_base_version is not None and actual_base != expected_base_version:
                    raise ConcurrencyConflictError(
                        f"Optimistic concurrency conflict on '{external_id}': "
                        f"expected base v{expected_base_version}, found v{actual_base}."
                    )

                ts_tx = max(datetime.now(UTC), ensure_utc(committed_at))
                if existing and existing.get("updated_at"):
                    prev_upd = ensure_utc(existing["updated_at"])
                    if ts_tx <= prev_upd:
                        ts_tx = prev_upd + timedelta(microseconds=1)

                ts_vf = ts_tx if use_commit_time_as_valid_from else ensure_utc(valid_from)
                ts_vt = ensure_utc(valid_to) if valid_to is not None else None
                if ts_vt is not None and ts_vt <= ts_vf:
                    ts_vf = ensure_utc(valid_from)
                covers_now = partition_for_valid(ts_vf, ts_vt, ts_tx) == "chunks_active"

                if existing:
                    lineage_id = str(existing["lineage_id"])
                    new_ver = actual_base + 1
                    if covers_now:
                        lrow = await (
                            await conn.execute(
                                """
                                UPDATE doc_lineages
                                SET title = %s, source_format = %s, current_version = %s,
                                    is_deleted = FALSE, page_fingerprints = %s::jsonb,
                                    active_toc = %s::jsonb, updated_at = %s
                                WHERE lineage_id = %s::uuid
                                RETURNING *
                                """,
                                (title, source_format, new_ver, fps_json, toc_json, ts_tx, lineage_id),
                            )
                        ).fetchone()
                    else:
                        lrow = await (
                            await conn.execute(
                                """
                                UPDATE doc_lineages
                                SET title = %s, current_version = %s, updated_at = %s
                                WHERE lineage_id = %s::uuid
                                RETURNING *
                                """,
                                (title, new_ver, ts_tx, lineage_id),
                            )
                        ).fetchone()
                else:
                    lrow = await (
                        await conn.execute(
                            """
                            INSERT INTO doc_lineages (
                                collection_id, external_id, title, source_format,
                                current_version, is_deleted, page_fingerprints, active_toc, updated_at
                            ) VALUES (%s::uuid, %s, %s, %s, 1, FALSE, %s::jsonb, %s::jsonb, %s)
                            ON CONFLICT (collection_id, external_id) DO NOTHING
                            RETURNING *
                            """,
                            (collection_id, external_id, title, source_format, fps_json, toc_json, ts_tx),
                        )
                    ).fetchone()
                    if lrow is None:
                        raise ConcurrencyConflictError(
                            f"Concurrent initial creation conflict on '{external_id}'."
                        )
                    lineage_id = str(lrow["lineage_id"])
                    new_ver = 1

                assert lrow is not None

                for uri, sha, size in new_blobs:
                    await conn.execute(
                        """
                        INSERT INTO blob_refs (blob_uri, sha256, byte_size, ref_count)
                        VALUES (%s, %s, %s, 1)
                        ON CONFLICT (blob_uri) DO UPDATE SET ref_count = blob_refs.ref_count + 1
                        """,
                        (uri, sha, size),
                    )

                await self._apply_interval_subtraction(
                    conn,
                    collection_id=collection_id,
                    chunk_ids=expired_chunk_ids,
                    cut_vf=ts_vf,
                    cut_vt=ts_vt,
                    tx_now=ts_tx,
                )

                for upd in shifted_updates:
                    bbox_json = upd["bbox"].model_dump_json() if upd.get("bbox") else None
                    await conn.execute(
                        "UPDATE chunks_active SET page_num = %s, section_path = %s, bbox = %s::jsonb WHERE chunk_id = %s::uuid",
                        (upd.get("page_num"), upd.get("section_path", ""), bbox_json, upd["chunk_id"]),
                    )

                for ch in inserted_chunks:
                    ch_vf = ts_vf if use_commit_time_as_valid_from else ensure_utc(ch.valid_from)
                    ch_vt = ts_vt if use_commit_time_as_valid_from else (ensure_utc(ch.valid_to) if ch.valid_to is not None else None)
                    dest_tbl = partition_for_valid(ch_vf, ch_vt, ts_tx)
                    await self._insert_chunk_row(
                        conn,
                        dest_tbl,
                        chunk_id=ch.chunk_id,
                        collection_id=collection_id,
                        lineage_id=lineage_id,
                        anchor_id=ch.anchor_id,
                        version=new_ver,
                        generation=ch.generation,
                        modality=ch.modality,
                        exact_hash=ch.exact_hash,
                        perceptual_hash=ch.perceptual_hash,
                        section_path=ch.section_path,
                        text_content=ch.text_content,
                        blob_uri=ch.blob_uri,
                        hi_res_blob_uri=ch.hi_res_blob_uri,
                        page_num=ch.page_num,
                        bbox_json=ch.bbox.model_dump_json() if ch.bbox else None,
                        valid_from=ch_vf,
                        valid_to=ch_vt,
                        tx_from=ts_tx,
                        tx_to=None,
                        embed_status=ch.embed_status,
                        embedding_lit=_vec_literal(ch.embedding),
                    )

                if version_snapshot_chunks:
                    for snap in version_snapshot_chunks:
                        await conn.execute(
                            """
                            INSERT INTO doc_version_chunks (
                                lineage_id, version, chunk_id, anchor_id, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, page_num, bbox
                            ) VALUES (
                                %s::uuid, %s, %s::uuid, %s::uuid, %s,
                                %s, %s, %s, %s,
                                %s, %s, %s::jsonb
                            )
                            ON CONFLICT (lineage_id, version, chunk_id) DO NOTHING
                            """,
                            (
                                lineage_id,
                                new_ver,
                                snap.chunk_id,
                                snap.anchor_id,
                                snap.modality,
                                snap.exact_hash,
                                snap.perceptual_hash,
                                snap.section_path,
                                snap.text_content,
                                snap.blob_uri,
                                snap.page_num,
                                snap.bbox.model_dump_json() if snap.bbox else None,
                            ),
                        )

                for edge in lineage_edges:
                    await conn.execute(
                        """
                        INSERT INTO chunk_lineage_edges (
                            edge_id, collection_id, lineage_id, version,
                            parent_chunk_id, child_chunk_id, relation_type,
                            similarity, containment_score, parent_section, child_section
                        ) VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s::uuid, %s::uuid, %s, %s, %s, %s, %s)
                        """,
                        (
                            edge.edge_id,
                            collection_id,
                            lineage_id,
                            new_ver,
                            edge.parent_chunk_id,
                            edge.child_chunk_id,
                            edge.relation_type,
                            edge.similarity,
                            edge.containment_score,
                            edge.parent_section,
                            edge.child_section,
                        ),
                    )

                for xref in cross_refs:
                    await conn.execute(
                        """
                        INSERT INTO cross_ref_edges (
                            collection_id, lineage_id, version,
                            source_chunk_id, target_ref_text, target_section_path, ref_type
                        ) VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s, %s)
                        """,
                        (
                            collection_id,
                            lineage_id,
                            new_ver,
                            xref.source_chunk_id,
                            xref.target_ref_text,
                            xref.target_section_path,
                            xref.ref_type,
                        ),
                    )

                for tv in toc_vectors:
                    await conn.execute(
                        """
                        INSERT INTO toc_node_vectors (
                            collection_id, lineage_id, version, section_path, title, level,
                            keyphrases, anchor_embedding, text_medoids, visual_medoids
                        ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::vector, %s::jsonb, %s::jsonb)
                        ON CONFLICT (lineage_id, version, section_path) DO UPDATE SET
                            keyphrases = EXCLUDED.keyphrases,
                            anchor_embedding = EXCLUDED.anchor_embedding,
                            text_medoids = EXCLUDED.text_medoids,
                            visual_medoids = EXCLUDED.visual_medoids
                        """,
                        (
                            collection_id,
                            lineage_id,
                            new_ver,
                            tv.section_path,
                            tv.title,
                            tv.level,
                            json.dumps(tv.keyphrases, ensure_ascii=False),
                            _vec_literal(tv.anchor_embedding),
                            json.dumps(tv.text_medoids),
                            json.dumps(tv.visual_medoids),
                        ),
                    )

                await conn.execute(
                    """
                    INSERT INTO doc_versions (
                        version_id, lineage_id, version, committed_at, valid_from, valid_to,
                        page_fingerprints, toc_tree, diff_summary, diff_events
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb)
                    """,
                    (
                        str(uuid.uuid4()),
                        lineage_id,
                        new_ver,
                        ts_tx,
                        ts_vf,
                        ts_vt,
                        fps_json,
                        toc_json,
                        diff_summary.model_dump_json(),
                        json.dumps([e.model_dump() for e in diff_events], ensure_ascii=False),
                    ),
                )

            lineage = await self._row_to_lineage(conn, lrow)
            return lineage, new_ver

    async def cas_write_embedding(
        self,
        *,
        chunk_id: str,
        generation: int,
        exact_hash: str,
        embedding: list[float],
        is_staged: bool = False,
        anchor_id: str | None = None,
    ) -> bool:
        _ = is_staged
        vlit = _vec_literal(embedding)
        updated = 0
        async with self.pool.connection() as conn, conn.transaction():
            for table in ("chunks_active", "chunks_staged", "chunks_history"):
                if anchor_id:
                    cur = await conn.execute(
                        f"""
                        UPDATE {table}
                        SET embedding = %s::vector, embed_status = 'READY'
                        WHERE (chunk_id = %s::uuid OR anchor_id = %s::uuid)
                          AND generation = %s
                          AND exact_hash = %s
                          AND upper_inf(tx_period)
                        """,
                        (vlit, chunk_id, anchor_id, generation, exact_hash),
                    )
                else:
                    cur = await conn.execute(
                        f"""
                        UPDATE {table}
                        SET embedding = %s::vector, embed_status = 'READY'
                        WHERE chunk_id = %s::uuid
                          AND generation = %s
                          AND exact_hash = %s
                          AND upper_inf(tx_period)
                        """,
                        (vlit, chunk_id, generation, exact_hash),
                    )
                updated += cur.rowcount
        return updated >= 1

    async def filter_active_chunk_ids(
        self,
        collection_id: str,
        chunk_ids: list[str],
        *,
        as_of_valid: datetime | None = None,
    ) -> set[str]:
        if not chunk_ids:
            return set()
        ts_now = ensure_utc(as_of_valid or datetime.now(UTC))
        unique_ids = list(dict.fromkeys(chunk_ids))
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT c.chunk_id::text AS chunk_id
                    FROM chunks_active c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = %s::uuid
                      AND l.is_deleted = FALSE
                      AND upper_inf(c.tx_period)
                      AND c.valid_period @> %s::timestamptz
                      AND c.chunk_id = ANY(%s::uuid[])
                    """,
                    (collection_id, ts_now, unique_ids),
                )
            ).fetchall()
            return {r["chunk_id"] for r in rows}

    async def get_active_version_for_lineage(
        self, lineage_id: str, as_of: datetime | None = None
    ) -> int | None:
        ts_now = ensure_utc(as_of or datetime.now(UTC))
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT version FROM doc_versions
                    WHERE lineage_id = %s::uuid
                      AND valid_from <= %s
                      AND (valid_to IS NULL OR valid_to > %s)
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (lineage_id, ts_now, ts_now),
                )
            ).fetchone()
            if row and row["version"] is not None:
                return int(row["version"])
            row2 = await (
                await conn.execute(
                    "SELECT MAX(version) AS v FROM chunks_active WHERE lineage_id = %s::uuid",
                    (lineage_id,),
                )
            ).fetchone()
            return int(row2["v"]) if row2 and row2["v"] is not None else None

    async def activate_due_staged(self, now: datetime) -> int:
        ts_now = ensure_utc(now)
        affected_lineages: set[str] = set()
        promoted = 0

        async with self.pool.connection() as conn:
            # Fast-path read check to avoid write transaction when nothing is due
            due_s = await (
                await conn.execute(
                    "SELECT 1 FROM chunks_staged WHERE lower(valid_period) <= %s AND upper_inf(tx_period) LIMIT 1",
                    (ts_now,),
                )
            ).fetchone()
            exp_a = await (
                await conn.execute(
                    "SELECT 1 FROM chunks_active WHERE NOT upper_inf(valid_period) AND upper(valid_period) <= %s AND upper_inf(tx_period) LIMIT 1",
                    (ts_now,),
                )
            ).fetchone()
            if due_s is None and exp_a is None:
                return 0

            async with conn.transaction():
                # 1. Retire active rows whose valid window ended by ts_now
                r1 = await (
                    await conn.execute(
                        """
                        WITH retired AS (
                            DELETE FROM chunks_active
                            WHERE NOT upper_inf(valid_period) AND upper(valid_period) <= %s AND upper_inf(tx_period)
                            RETURNING *
                        ), ins AS (
                            INSERT INTO chunks_history (
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            FROM retired
                            RETURNING lineage_id::text AS lid
                        )
                        SELECT DISTINCT lid FROM ins
                        """,
                        (ts_now,),
                    )
                ).fetchall()
                for r in r1:
                    affected_lineages.add(r["lid"])

                # 2. Archive staged rows whose entire finite window already passed (late activation!)
                r2 = await (
                    await conn.execute(
                        """
                        WITH expired_staged AS (
                            DELETE FROM chunks_staged
                            WHERE NOT upper_inf(valid_period) AND upper(valid_period) <= %s AND upper_inf(tx_period)
                            RETURNING *
                        ), ins AS (
                            INSERT INTO chunks_history (
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            FROM expired_staged
                            RETURNING lineage_id::text AS lid
                        )
                        SELECT DISTINCT lid FROM ins
                        """,
                        (ts_now,),
                    )
                ).fetchall()
                for r in r2:
                    affected_lineages.add(r["lid"])

                # 3. Promote due staged rows whose valid window covers ts_now
                r3 = await (
                    await conn.execute(
                        """
                        WITH due AS (
                            DELETE FROM chunks_staged
                            WHERE lower(valid_period) <= %s
                              AND (upper_inf(valid_period) OR upper(valid_period) > %s)
                              AND upper_inf(tx_period)
                            RETURNING *
                        ), ins AS (
                            INSERT INTO chunks_active (
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                valid_period, tx_period, embed_status, embedding
                            FROM due
                            RETURNING lineage_id::text AS lid
                        )
                        SELECT lid FROM ins
                        """,
                        (ts_now, ts_now),
                    )
                ).fetchall()
                promoted = len(r3)
                for r in r3:
                    affected_lineages.add(r["lid"])

                # 4. Sync BOTH active_toc AND page_fingerprints from authoritative active doc_version
                for lid in affected_lineages:
                    trow = await (
                        await conn.execute(
                            """
                            SELECT toc_tree, page_fingerprints FROM doc_versions
                            WHERE lineage_id = %s::uuid
                              AND valid_from <= %s
                              AND (valid_to IS NULL OR valid_to > %s)
                            ORDER BY version DESC
                            LIMIT 1
                            """,
                            (lid, ts_now, ts_now),
                        )
                    ).fetchone()
                    if trow:
                        await conn.execute(
                            """
                            UPDATE doc_lineages
                            SET active_toc = %s::jsonb, page_fingerprints = %s::jsonb, updated_at = %s
                            WHERE lineage_id = %s::uuid
                            """,
                            (
                                json.dumps(trow["toc_tree"], ensure_ascii=False),
                                json.dumps(trow.get("page_fingerprints") or {}, ensure_ascii=False),
                                ts_now,
                                lid,
                            ),
                        )
                    else:
                        await conn.execute(
                            "UPDATE doc_lineages SET page_fingerprints = '{}'::jsonb, updated_at = %s WHERE lineage_id = %s::uuid",
                            (ts_now, lid),
                        )
        return promoted

    async def soft_delete_lineage(self, lineage_id: str, deleted_at: datetime) -> int:
        async with self.pool.connection() as conn, conn.transaction():
            lrow = await (
                await conn.execute(
                    "SELECT collection_id, updated_at FROM doc_lineages WHERE lineage_id = %s::uuid FOR UPDATE",
                    (lineage_id,),
                )
            ).fetchone()
            if not lrow:
                return 0
            cid = str(lrow["collection_id"])
            ts = max(datetime.now(UTC), ensure_utc(deleted_at))
            if lrow.get("updated_at"):
                prev_upd = ensure_utc(lrow["updated_at"])
                if ts <= prev_upd:
                    ts = prev_upd + timedelta(microseconds=1)
            rows = await (
                await conn.execute(
                    """
                    SELECT chunk_id::text AS chunk_id FROM chunks_active WHERE lineage_id = %s::uuid AND upper_inf(tx_period)
                    UNION ALL
                    SELECT chunk_id::text AS chunk_id FROM chunks_staged WHERE lineage_id = %s::uuid AND upper_inf(tx_period)
                    UNION ALL
                    SELECT chunk_id::text AS chunk_id FROM chunks_history WHERE lineage_id = %s::uuid AND upper_inf(tx_period)
                    """,
                    (lineage_id, lineage_id, lineage_id),
                )
            ).fetchall()
            live_ids = [r["chunk_id"] for r in rows]
            moved = await self._apply_interval_subtraction(
                conn,
                collection_id=cid,
                chunk_ids=live_ids,
                cut_vf=ts,
                cut_vt=None,
                tx_now=ts,
            )
            await conn.execute(
                """
                UPDATE doc_lineages
                SET is_deleted = TRUE, current_version = current_version + 1,
                    page_fingerprints = '{}'::jsonb, updated_at = %s
                WHERE lineage_id = %s::uuid
                """,
                (ts, lineage_id),
            )
            return moved

    async def hard_delete_lineage(self, lineage_id: str) -> tuple[int, list[str]]:
        async with self.pool.connection() as conn, conn.transaction():
            bcur = await conn.execute(
                """
                SELECT blob_uri FROM chunks_active WHERE lineage_id = %s::uuid AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_staged WHERE lineage_id = %s::uuid AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_history WHERE lineage_id = %s::uuid AND blob_uri IS NOT NULL
                """,
                (lineage_id, lineage_id, lineage_id),
            )
            blobs = [r["blob_uri"] for r in await bcur.fetchall()]
            total = 0
            for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                r = await (
                    await conn.execute(
                        f"SELECT COUNT(*) AS c FROM {tbl} WHERE lineage_id = %s::uuid",
                        (lineage_id,),
                    )
                ).fetchone()
                total += int(r["c"])
            await conn.execute("DELETE FROM doc_lineages WHERE lineage_id = %s::uuid", (lineage_id,))
            purged = await self._decrement_blobs(conn, blobs)
            return total, purged

    async def vector_search_active(
        self,
        collection_id: str,
        query_vec: list[float],
        top_k: int = 20,
        *,
        modality: Modality | None = None,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        vlit = _vec_literal(query_vec)
        ts_now = _utc(as_of_valid or datetime.now(UTC))
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
            mod_clause = "AND c.modality = %s" if modality else ""
            params: list[Any] = [vlit, collection_id, ts_now]
            if modality:
                params.append(modality)
            params.extend([vlit, top_k])
            cur = await conn.execute(
                f"""
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id,
                       1.0 - (c.embedding <=> %s::vector) AS score
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.collection_id = %s::uuid
                  AND c.embed_status = 'READY'
                  AND c.valid_period @> %s::timestamptz
                  {mod_clause}
                ORDER BY c.embedding <=> %s::vector
                LIMIT %s
                """,
                params,
            )
            return [
                (self._row_to_chunk(r, status="CURRENT"), round(float(r["score"]), 6))
                for r in await cur.fetchall()
            ]

    async def bm25_search_active(
        self,
        collection_id: str,
        query_text: str,
        top_k: int = 20,
        *,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        if not query_text.strip():
            return []
        ts_now = _utc(as_of_valid or datetime.now(UTC))
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id,
                       paradedb.score(c.id) AS score
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.collection_id = %s::uuid
                  AND c.valid_period @> %s::timestamptz
                  AND (c.text_content @@@ %s OR c.section_path @@@ %s)
                ORDER BY score DESC
                LIMIT %s
                """,
                (collection_id, ts_now, query_text, query_text, top_k),
            )
            return [
                (self._row_to_chunk(r, status="CURRENT"), round(float(r["score"]), 6))
                for r in await cur.fetchall()
            ]

    async def search_point_in_time(
        self,
        collection_id: str,
        query_vec: list[float],
        query_text: str,
        at_valid_time: datetime,
        *,
        at_tx_time: datetime | None = None,
        top_k: int = 20,
    ) -> tuple[
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
    ]:
        ts_v = ensure_utc(at_valid_time)
        ts_tx = ensure_utc(at_tx_time) if at_tx_time is not None else None
        vlit = _vec_literal(query_vec)

        tx_filter = "AND tx_period @> %s::timestamptz" if ts_tx is not None else "AND upper_inf(tx_period)"
        params_union: list[Any] = []
        for _ in range(3):
            params_union.extend([collection_id, ts_v])
            if ts_tx is not None:
                params_union.append(ts_tx)

        pit_cte = f"""
            WITH pit AS (
                SELECT *, 'CURRENT'::text AS status FROM chunks_active
                WHERE collection_id = %s::uuid AND valid_period @> %s::timestamptz {tx_filter}
                UNION ALL
                SELECT *, 'STAGED'::text AS status FROM chunks_staged
                WHERE collection_id = %s::uuid AND valid_period @> %s::timestamptz {tx_filter}
                UNION ALL
                SELECT *, 'SUPERSEDED'::text AS status FROM chunks_history
                WHERE collection_id = %s::uuid AND valid_period @> %s::timestamptz {tx_filter}
            )
        """

        async with self.pool.connection() as conn:
            text_hits: list[tuple[ChunkRecord, float]] = []
            vis_hits: list[tuple[ChunkRecord, float]] = []
            if query_vec:
                # Channel 1: Independent Text Vector top-k
                t_cur = await conn.execute(
                    f"""
                    {pit_cte}
                    SELECT p.*, l.title AS doc_title, l.external_id AS external_id,
                           1.0 - (p.embedding <=> %s::vector) AS score
                    FROM pit p
                    JOIN doc_lineages l ON p.lineage_id = l.lineage_id
                    WHERE p.modality = 'text' AND p.embed_status = 'READY' AND p.embedding IS NOT NULL
                    ORDER BY p.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    [*params_union, vlit, vlit, top_k],
                )
                text_hits = [
                    (self._row_to_chunk(r, status=r["status"]), round(float(r["score"]), 6))
                    for r in await t_cur.fetchall()
                ]

                # Channel 2: Independent Visual Vector top-k
                v_cur = await conn.execute(
                    f"""
                    {pit_cte}
                    SELECT p.*, l.title AS doc_title, l.external_id AS external_id,
                           1.0 - (p.embedding <=> %s::vector) AS score
                    FROM pit p
                    JOIN doc_lineages l ON p.lineage_id = l.lineage_id
                    WHERE p.modality = 'visual_region' AND p.embed_status = 'READY' AND p.embedding IS NOT NULL
                    ORDER BY p.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    [*params_union, vlit, vlit, top_k],
                )
                vis_hits = [
                    (self._row_to_chunk(r, status=r["status"]), round(float(r["score"]), 6))
                    for r in await v_cur.fetchall()
                ]

            # Channel 3: Independent Lexical BM25 over ALL PIT-valid rows (never truncated by cosine!)
            lex_hits: list[tuple[ChunkRecord, float]] = []
            if query_text.strip():
                l_cur = await conn.execute(
                    f"""
                    {pit_cte}
                    SELECT p.*, l.title AS doc_title, l.external_id AS external_id
                    FROM pit p
                    JOIN doc_lineages l ON p.lineage_id = l.lineage_id
                    """,
                    params_union,
                )
                lex_rows = [self._row_to_chunk(r, status=r["status"]) for r in await l_cur.fetchall()]
                lex_hits = _bm25_score_rows(
                    query_text,
                    [(c, f"{c.section_path} {c.text_content}") for c in lex_rows],
                )[:top_k]

            return text_hits, vis_hits, lex_hits

    async def get_active_toc_vectors(self, collection_id: str) -> list[TocNodeVector]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT tv.*, tv.anchor_embedding::text AS anchor_embedding
                    FROM toc_node_vectors tv
                    JOIN (
                        SELECT ca.lineage_id, MAX(ca.version) AS active_ver
                        FROM chunks_active ca
                        JOIN doc_lineages l ON ca.lineage_id = l.lineage_id
                        WHERE ca.collection_id = %s::uuid AND l.is_deleted = FALSE
                        GROUP BY ca.lineage_id
                    ) act ON tv.lineage_id = act.lineage_id AND tv.version = act.active_ver
                    WHERE tv.collection_id = %s::uuid
                    """,
                    (collection_id, collection_id),
                )
            ).fetchall()
            return [
                TocNodeVector(
                    lineage_id=str(r["lineage_id"]),
                    collection_id=str(r["collection_id"]),
                    version=int(r["version"]),
                    section_path=r["section_path"],
                    title=r["title"],
                    level=int(r["level"]),
                    keyphrases=r["keyphrases"] or [],
                    anchor_embedding=_parse_vec(r["anchor_embedding"]),
                    text_medoids=r["text_medoids"] or [],
                    visual_medoids=r["visual_medoids"] or [],
                )
                for r in rows
            ]

    async def get_chunks_by_sections(
        self,
        collection_id: str,
        section_keys: list[tuple[str, str]],
        *,
        as_of_valid: datetime | None = None,
        limit_per_section: int = 2,
    ) -> list[ChunkRecord]:
        if not section_keys:
            return []
        ts_now = ensure_utc(as_of_valid or datetime.now(UTC))
        out: list[ChunkRecord] = []
        seen: set[str] = set()
        async with self.pool.connection() as conn:
            for lid, sec_path in section_keys:
                rows = await (
                    await conn.execute(
                        """
                        SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                        FROM chunks_active c
                        JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                        WHERE c.collection_id = %s::uuid
                          AND c.lineage_id = %s::uuid
                          AND (c.section_path = %s OR c.section_path LIKE %s)
                          AND c.valid_period @> %s::timestamptz
                        ORDER BY c.page_num ASC, c.id ASC
                        LIMIT %s
                        """,
                        (collection_id, lid, sec_path, f"{sec_path} > %", ts_now, limit_per_section),
                    )
                ).fetchall()
                for r in rows:
                    ch = self._row_to_chunk(r, status="CURRENT")
                    if ch.chunk_id not in seen:
                        seen.add(ch.chunk_id)
                        out.append(ch)
        return out

    async def upsert_toc_vectors_for_version(
        self,
        *,
        collection_id: str,
        lineage_id: str,
        version: int,
        toc_vectors: list[TocNodeVector],
    ) -> None:
        if not toc_vectors:
            return
        async with self.pool.connection() as conn, conn.transaction():
            for tv in toc_vectors:
                await conn.execute(
                    """
                    INSERT INTO toc_node_vectors (
                        collection_id, lineage_id, version, section_path, title, level,
                        keyphrases, anchor_embedding, text_medoids, visual_medoids
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::vector, %s::jsonb, %s::jsonb)
                    ON CONFLICT (lineage_id, version, section_path) DO UPDATE SET
                        keyphrases = EXCLUDED.keyphrases,
                        anchor_embedding = EXCLUDED.anchor_embedding,
                        text_medoids = EXCLUDED.text_medoids,
                        visual_medoids = EXCLUDED.visual_medoids
                    """,
                    (
                        collection_id,
                        lineage_id,
                        version,
                        tv.section_path,
                        tv.title,
                        tv.level,
                        json.dumps(tv.keyphrases, ensure_ascii=False),
                        _vec_literal(tv.anchor_embedding),
                        json.dumps(tv.text_medoids),
                        json.dumps(tv.visual_medoids),
                    ),
                )

    async def has_pending_embeddings(self, collection_id: str) -> bool:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT 1 FROM chunks_active WHERE collection_id = %s::uuid AND embed_status = 'PENDING' LIMIT 1",
                    (collection_id,),
                )
            ).fetchone()
            return row is not None

    async def get_anchor_chain(self, collection_id: str, anchor_id: str) -> list[ChunkRecord]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT c.*, 'SUPERSEDED'::text AS status, l.title AS doc_title, l.external_id AS external_id
                    FROM chunks_history c JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = %s::uuid AND c.anchor_id = %s::uuid
                    UNION ALL
                    SELECT c.*, 'CURRENT'::text AS status, l.title AS doc_title, l.external_id AS external_id
                    FROM chunks_active c JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = %s::uuid AND c.anchor_id = %s::uuid
                    UNION ALL
                    SELECT c.*, 'STAGED'::text AS status, l.title AS doc_title, l.external_id AS external_id
                    FROM chunks_staged c JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = %s::uuid AND c.anchor_id = %s::uuid
                    ORDER BY version ASC
                    """,
                    (collection_id, anchor_id, collection_id, anchor_id, collection_id, anchor_id),
                )
            ).fetchall()
            return [self._row_to_chunk(r, status=r["status"]) for r in rows]

    async def get_section_chunks(
        self, lineage_id: str, version: int, section_path_prefix: str = ""
    ) -> list[ChunkRecord]:
        chunks = await self.get_chunks_for_version(lineage_id, version)
        if not section_path_prefix:
            return chunks
        pref = section_path_prefix.strip().lower()
        return [c for c in chunks if c.section_path.lower().startswith(pref)]

    async def compact_index(self, collection_id: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        async with self.pool.connection() as conn:
            await conn.set_autocommit(True)
            await conn.execute("REINDEX INDEX CONCURRENTLY idx_active_hnsw_text")
            await conn.execute("REINDEX INDEX CONCURRENTLY idx_active_hnsw_visual")
            await conn.execute(
                "UPDATE collections SET churn_deletes = 0 WHERE collection_id = %s::uuid",
                (collection_id,),
            )
        elapsed = (time.perf_counter() - t0) * 1000.0
        return {
            "backend": "postgres",
            "action": "REINDEX INDEX CONCURRENTLY (text + visual HNSW)",
            "elapsed_ms": round(elapsed, 2),
        }

    async def update_collection_embed_spec(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
    ) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                UPDATE collections
                SET embed_provider = %s, embed_model = %s, embedding_dim = %s
                WHERE collection_id = %s::uuid
                """,
                (embed_provider, embed_model, embedding_dim, collection_id),
            )

    async def get_setting(self, key: str) -> tuple[dict[str, Any], datetime] | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT value_json, updated_at FROM system_settings WHERE key = %s",
                    (key,),
                )
            ).fetchone()
            if row is None:
                return None
            val = row["value_json"]
            if isinstance(val, str):
                val = json.loads(val)
            return dict(val or {}), _utc(row["updated_at"])

    async def put_setting(self, key: str, value: dict[str, Any]) -> datetime:
        now = datetime.now(UTC)
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO system_settings (key, value_json, updated_at)
                VALUES (%s, %s::jsonb, %s)
                ON CONFLICT (key) DO UPDATE SET
                    value_json = EXCLUDED.value_json,
                    updated_at = EXCLUDED.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )
        return now

    async def create_conversation(
        self,
        *,
        conversation_id: str,
        collection_name: str,
        title: str,
        model: str = "",
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO chat_conversations (
                    conversation_id, collection_name, title, model, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (conversation_id, collection_name, title, model, now, now),
            )
        iso = now.isoformat()
        return {
            "conversation_id": conversation_id,
            "collection_name": collection_name,
            "title": title,
            "model": model,
            "created_at": iso,
            "updated_at": iso,
            "message_count": 0,
        }

    async def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT c.*, COUNT(m.message_id) AS message_count
                    FROM chat_conversations c
                    LEFT JOIN chat_messages m ON c.conversation_id = m.conversation_id
                    GROUP BY c.conversation_id
                    ORDER BY c.updated_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            ).fetchall()
            return [
                {
                    "conversation_id": r["conversation_id"],
                    "collection_name": r["collection_name"],
                    "title": r["title"],
                    "model": r["model"],
                    "created_at": _utc(r["created_at"]).isoformat(),
                    "updated_at": _utc(r["updated_at"]).isoformat(),
                    "message_count": int(r["message_count"]),
                }
                for r in rows
            ]

    async def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        async with self.pool.connection() as conn:
            r = await (
                await conn.execute(
                    "SELECT * FROM chat_conversations WHERE conversation_id = %s",
                    (conversation_id,),
                )
            ).fetchone()
            if not r:
                return None
            return {
                "conversation_id": r["conversation_id"],
                "collection_name": r["collection_name"],
                "title": r["title"],
                "model": r["model"],
                "created_at": _utc(r["created_at"]).isoformat(),
                "updated_at": _utc(r["updated_at"]).isoformat(),
            }

    async def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        model: str | None = None,
        collection_name: str | None = None,
    ) -> dict[str, Any] | None:
        existing = await self.get_conversation(conversation_id)
        if not existing:
            return None
        new_title = title if title is not None else existing["title"]
        new_model = model if model is not None else existing["model"]
        new_col = collection_name if collection_name is not None else existing["collection_name"]
        now = datetime.now(UTC)
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                UPDATE chat_conversations
                SET title = %s, model = %s, collection_name = %s, updated_at = %s
                WHERE conversation_id = %s
                """,
                (new_title, new_model, new_col, now, conversation_id),
            )
        return {
            **existing,
            "title": new_title,
            "model": new_model,
            "collection_name": new_col,
            "updated_at": now.isoformat(),
        }

    async def delete_conversation(self, conversation_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM chat_conversations WHERE conversation_id = %s",
                (conversation_id,),
            )
            return cur.rowcount > 0

    async def delete_chat_message(self, conversation_id: str, message_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM chat_messages WHERE conversation_id = %s AND message_id = %s",
                (conversation_id, message_id),
            )
            return cur.rowcount > 0

    async def list_chat_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT * FROM chat_messages
                    WHERE conversation_id = %s
                    ORDER BY created_at ASC
                    """,
                    (conversation_id,),
                )
            ).fetchall()
            return [
                {
                    "message_id": r["message_id"],
                    "conversation_id": r["conversation_id"],
                    "role": r["role"],
                    "content": r["content"],
                    "thinking": r["thinking"],
                    "tool_calls": r["tool_calls_json"] or [],
                    "attachments": r["attachments_json"] or [],
                    "model": r["model"],
                    "reasoning_effort": r["reasoning_effort"],
                    "created_at": _utc(r["created_at"]).isoformat(),
                }
                for r in rows
            ]

    async def append_chat_message(
        self,
        *,
        message_id: str,
        conversation_id: str,
        role: str,
        content: str,
        thinking: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        model: str = "",
        reasoning_effort: str = "medium",
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        tc = tool_calls or []
        att = attachments or []
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, conversation_id, role, content, thinking,
                    tool_calls_json, attachments_json, model, reasoning_effort, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                """,
                (
                    message_id,
                    conversation_id,
                    role,
                    content,
                    thinking,
                    json.dumps(tc, ensure_ascii=False),
                    json.dumps(att, ensure_ascii=False),
                    model,
                    reasoning_effort,
                    now,
                ),
            )
            await conn.execute(
                "UPDATE chat_conversations SET updated_at = %s WHERE conversation_id = %s",
                (now, conversation_id),
            )
        return {
            "message_id": message_id,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "thinking": thinking,
            "tool_calls": tc,
            "attachments": att,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "created_at": now.isoformat(),
        }
