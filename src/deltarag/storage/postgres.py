from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from deltarag.config import StorageConfig, validate_postgres_rls_role
from deltarag.metadata_filter import MetadataFilter, exists_clause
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
from deltarag.retrieval_budget import bounded_scan, check_query, postgres_lexical_query
from deltarag.storage.base import (
    COLLECTION_WITHOUT_CHUNKS,
    StorageBackend,
    compute_collection_reuse_stats,
)
from deltarag.storage.bitemporal import ensure_utc, partition_for_valid, subtract_valid
from deltarag.storage.chat_previews import ChatPreviewStore
from deltarag.storage.document_leases import DocumentLeaseStore
from deltarag.storage.ingest_jobs import (
    TOC_CHUNK_DEPENDENCIES_RESOLVED,
    IngestCommit,
    IngestJobStore,
)
from deltarag.storage.ingest_schema import ingest_jobs_ddl
from deltarag.storage.migrations import POSTGRES_BASE_SCHEMA, run_schema_migrations
from deltarag.storage.postgres_rls import (
    check_postgres_rls_role,
    install_postgres_rls,
    postgres_connection,
    setting_rls_scope,
)
from deltarag.storage.postgres_vectors import parse_vector, vector_literal
from deltarag.storage.qdrant_projection import QdrantProjection
from deltarag.storage.sqlite import _bm25_score_rows
from deltarag.storage.tenant_context import system_rls_bypass
from deltarag.storage.visualization import CollectionVisualization, read_collection_visualization

logger = logging.getLogger(__name__)


def _ocr_kwargs(row: Any) -> dict[str, Any]:
    def pick(name: str, default: Any) -> Any:
        keys = set(row.keys()) if hasattr(row, "keys") else None
        if keys is not None and name not in keys:
            return default
        try:
            return row[name]
        except (KeyError, IndexError):
            return default

    confidence = pick("ocr_confidence", None)
    return {
        "ocr_model": pick("ocr_model", "") or "",
        "ocr_confidence": None if confidence is None else float(confidence),
        "needs_visual_verification": bool(pick("needs_visual_verification", False)),
    }


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class PostgresStorage(StorageBackend):
    """Production PostgreSQL (ParadeDB / PG 18+) v0.2 Three-Partition Bi-Temporal Storage."""

    backend_name = "postgres"

    def __init__(
        self, dsn: str, default_dim: int = 1024, *, qdrant_cfg: StorageConfig | None = None,
        rls_enabled: bool = False, rls_role: str = "",
        pool_min_size: int = 1, pool_max_size: int = 10,
    ) -> None:
        self.dsn = dsn
        self.rls_enabled = rls_enabled
        self.rls_role = validate_postgres_rls_role(rls_role)
        self.rls_enforced = False
        self.rls_warning = ""
        self.default_dim = default_dim
        self.pool_min_size = pool_min_size
        self.pool_max_size = pool_max_size
        self._pool: AsyncConnectionPool | None = None
        self.qdrant = QdrantProjection(qdrant_cfg) if qdrant_cfg else None
        self.ingest_jobs = IngestJobStore(self._ingest_connection, postgres=True)
        self.document_leases = DocumentLeaseStore(self._ingest_connection, postgres=True)
        self.chat_previews = ChatPreviewStore(self._ingest_connection, postgres=True)

    @property
    def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("PostgresStorage not initialized; call await init() first.")
        return self._pool

    def acquire_connection(self, *, migration: bool = False, autocommit: bool = False):
        return postgres_connection(
            self.pool, enabled=self.rls_enabled, role="" if migration else self.rls_role,
            autocommit=autocommit,
        )

    @asynccontextmanager
    async def _ingest_connection(self, write: bool):
        async with self.acquire_connection() as conn, conn.transaction():
            yield conn

    async def init(self) -> None:
        self._pool = AsyncConnectionPool(
            conninfo=self.dsn,
            min_size=self.pool_min_size,
            max_size=self.pool_max_size,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        await self._pool.open(wait=True)
        try:
            with system_rls_bypass("PostgreSQL startup schema migrations"):
                await self._initialize_schema()
        except BaseException:
            await self.close()
            raise

    async def _initialize_schema(self) -> None:
        async with self.acquire_connection(migration=True) as conn:
            await conn.execute("SELECT 1")
            if self.rls_enabled:
                if self.rls_role:
                    await conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(self.rls_role)))
                self.rls_warning = await check_postgres_rls_role(conn, configured_role=self.rls_role)
                if self.rls_role:
                    await conn.execute("RESET ROLE")
            else:
                cursor = await conn.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass('collections')"
                )
                row = await cursor.fetchone()
                if row and row["relrowsecurity"]:
                    raise RuntimeError(
                        "PostgreSQL RLS policies are active; set DELTARAG_POSTGRES_RLS_ENABLED=true."
                    )
            await run_schema_migrations(
                conn, postgres=True, bootstrap=lambda: self._bootstrap_schema(conn),
            )
            if self.qdrant is not None:
                await self.qdrant.install(conn)
            if self.rls_enabled:
                await install_postgres_rls(conn)
        self.rls_enforced = self.rls_enabled and not self.rls_warning

    async def _bootstrap_schema(self, conn: AsyncConnection) -> None:
        cursor = await conn.execute("SELECT to_regclass('collections') AS base_table")
        if not (await cursor.fetchone())["base_table"]:
            await conn.execute(POSTGRES_BASE_SCHEMA.read_text(encoding="utf-8"))
        await conn.execute(ingest_jobs_ddl(postgres=True))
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
                tenant_id       TEXT NOT NULL DEFAULT 'default',
                owner_user_id   TEXT NOT NULL DEFAULT '',
                title           TEXT NOT NULL DEFAULT 'New Chat',
                model           TEXT NOT NULL DEFAULT '',
                created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_shares (
                token           TEXT PRIMARY KEY,
                conversation_id TEXT UNIQUE NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
                tenant_id       TEXT NOT NULL DEFAULT 'default',
                scope           TEXT NOT NULL DEFAULT 'workspace',
                tenant_ids      JSONB NOT NULL DEFAULT '[]'::jsonb,
                allow_clone     BOOLEAN NOT NULL DEFAULT TRUE,
                created_by      TEXT NOT NULL DEFAULT '',
                created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_keys (
                key_id       TEXT PRIMARY KEY,
                name         TEXT NOT NULL,
                key_hash     TEXT UNIQUE NOT NULL,
                prefix       TEXT NOT NULL,
                tenant_id    TEXT NOT NULL DEFAULT 'default',
                created_by   TEXT NOT NULL DEFAULT '',
                scopes       JSONB NOT NULL DEFAULT '[]'::jsonb,
                last_used_at TIMESTAMPTZ,
                created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                revoked_at   TIMESTAMPTZ
            )
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id)"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS usage_events (
                event_id      TEXT PRIMARY KEY,
                tenant_id     TEXT NOT NULL DEFAULT 'default',
                user_id       TEXT NOT NULL DEFAULT '',
                source        TEXT NOT NULL,
                provider      TEXT NOT NULL DEFAULT '',
                model         TEXT NOT NULL DEFAULT '',
                operation     TEXT NOT NULL DEFAULT '',
                prompt_tokens BIGINT NOT NULL DEFAULT 0,
                output_tokens BIGINT NOT NULL DEFAULT 0,
                total_tokens  BIGINT NOT NULL DEFAULT 0,
                estimated     BOOLEAN NOT NULL DEFAULT TRUE,
                ref_id        TEXT NOT NULL DEFAULT '',
                collection    TEXT NOT NULL DEFAULT '',
                metadata      JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_tenant_time ON usage_events(tenant_id, created_at)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_user_time ON usage_events(user_id, created_at)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_source ON usage_events(source, created_at)"
        )
        await conn.execute(
            "ALTER TABLE collections ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default'"
        )
        await conn.execute(
            "ALTER TABLE collections ADD COLUMN IF NOT EXISTS created_by TEXT NOT NULL DEFAULT ''"
        )
        for column, ddl in (
            ("embedding_dim_custom", "BOOLEAN NOT NULL DEFAULT FALSE"),
            ("embedding_profile_id", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_provider", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_model", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_profile_id", "TEXT NOT NULL DEFAULT ''"),
            ("requires_vision", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ):
            await conn.execute(f"ALTER TABLE collections ADD COLUMN IF NOT EXISTS {column} {ddl}")
        await conn.execute(
            "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default'"
        )
        await conn.execute(
            "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS owner_user_id TEXT NOT NULL DEFAULT ''"
        )
        await conn.execute(
            """
            ALTER TABLE toc_node_vectors
            ADD COLUMN IF NOT EXISTS structure_confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0
            """
        )
        for ocr_table in (
            "chunks_active",
            "chunks_staged",
            "chunks_history",
            "doc_version_chunks",
        ):
            await conn.execute(
                f"ALTER TABLE {ocr_table} ADD COLUMN IF NOT EXISTS ocr_model TEXT NOT NULL DEFAULT ''"
            )
            await conn.execute(
                f"ALTER TABLE {ocr_table} ADD COLUMN IF NOT EXISTS ocr_confidence DOUBLE PRECISION"
            )
            await conn.execute(
                f"""
                ALTER TABLE {ocr_table}
                ADD COLUMN IF NOT EXISTS needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE
                """
            )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_conv_tenant_updated ON chat_conversations (tenant_id, updated_at DESC)"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS blob_acl (
                blob_uri       TEXT NOT NULL,
                resource_kind  TEXT NOT NULL,
                resource_id    TEXT NOT NULL,
                tenant_id      TEXT NOT NULL DEFAULT 'default',
                owner_user_id  TEXT NOT NULL DEFAULT '',
                created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (blob_uri, resource_kind, resource_id)
            )
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_blob_acl_uri ON blob_acl (blob_uri)"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS embedding_jobs (
                job_id          TEXT PRIMARY KEY,
                dedup_key       TEXT UNIQUE NOT NULL,
                job_kind        TEXT NOT NULL DEFAULT 'chunk',
                collection_id   UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version         INT NOT NULL,
                anchor_id       TEXT NOT NULL DEFAULT '',
                chunk_id        TEXT NOT NULL DEFAULT '',
                generation      INT NOT NULL DEFAULT 1,
                exact_hash      TEXT NOT NULL DEFAULT '',
                embedding_spec  TEXT NOT NULL,
                modality        TEXT NOT NULL DEFAULT 'text',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                cache_key       TEXT NOT NULL DEFAULT '',
                is_staged       BOOLEAN NOT NULL DEFAULT FALSE,
                status          TEXT NOT NULL DEFAULT 'PENDING',
                attempts        INT NOT NULL DEFAULT 0,
                max_attempts    INT NOT NULL DEFAULT 5,
                next_retry_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                lease_token     TEXT,
                lease_until     TIMESTAMPTZ,
                last_error      TEXT NOT NULL DEFAULT '',
                created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        await conn.execute(
            "ALTER TABLE embedding_jobs ADD COLUMN IF NOT EXISTS usage_user_id TEXT NOT NULL DEFAULT ''"
        )
        await conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_embed_jobs_due
            ON embedding_jobs (embedding_spec, job_kind, status, next_retry_at)
            """
        )
        await conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_embed_jobs_lineage_ver
            ON embedding_jobs (lineage_id, version, job_kind, status)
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
                follow_ups_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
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
                ocr_model       TEXT NOT NULL DEFAULT '',
                ocr_confidence  DOUBLE PRECISION,
                needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE,
                UNIQUE(lineage_id, version, chunk_id)
            )
            """
        )
        await conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_dvc_lineage_ver_chunk
            ON doc_version_chunks (lineage_id, version, chunk_id)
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
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS follow_ups_json JSONB NOT NULL DEFAULT '[]'::jsonb"
        )
        await conn.execute(
            "ALTER TABLE doc_versions ADD COLUMN IF NOT EXISTS page_fingerprints JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
        await conn.execute("ALTER TABLE doc_versions ADD COLUMN IF NOT EXISTS source_markdown TEXT")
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
        for tbl in ("chunks_active", "chunks_staged"):
            await conn.execute(
                f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {tbl}_embed_status_check"
            )
            await conn.execute(
                f"""
                ALTER TABLE {tbl}
                ADD CONSTRAINT {tbl}_embed_status_check
                CHECK (embed_status IN ('PENDING', 'READY', 'FAILED'))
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
            ocr_model=row.get("ocr_model") or "",
            ocr_confidence=(
                None if row.get("ocr_confidence") is None else float(row.get("ocr_confidence"))
            ),
            needs_visual_verification=bool(row.get("needs_visual_verification") or False),
            embedding=parse_vector(row.get("embedding"), row["embedding_dim"])
            if include_embedding
            else None,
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
        ver_rows = await (
            await conn.execute(
                """
                SELECT v.version, v.diff_summary
                FROM doc_versions v
                JOIN doc_lineages l ON v.lineage_id = l.lineage_id
                WHERE l.collection_id = %s
                """,
                (cid,),
            )
        ).fetchall()
        avg_reuse, inc_commits, total_commits, reuse_scope = compute_collection_reuse_stats(
            (r["version"], r["diff_summary"]) for r in ver_rows
        )
        return CollectionInfo(
            collection_id=str(cid),
            name=row["name"],
            tenant_id=row.get("tenant_id") or "default",
            description=row["description"],
            created_by=row.get("created_by") or "",
            embed_provider=row["embed_provider"],
            embed_model=row["embed_model"],
            embedding_dim=int(row["embedding_dim"]),
            embedding_dim_custom=bool(row.get("embedding_dim_custom")),
            embedding_profile_id=row.get("embedding_profile_id") or "",
            rerank_provider=row.get("rerank_provider") or "",
            rerank_model=row.get("rerank_model") or "",
            rerank_profile_id=row.get("rerank_profile_id") or "",
            formal_only=bool(row["formal_only"]),
            requires_vision=bool(row.get("requires_vision") or False),
            has_vectors=(int(r1["c"]) + int(r2["c"]) + int(r3["c"])) > 0,
            churn_deletes=int(row["churn_deletes"]),
            active_chunks=int(r1["c"]),
            staged_chunks=int(r2["c"]),
            history_chunks=int(r3["c"]),
            document_count=int(r4["c"]),
            avg_reuse_ratio=avg_reuse,
            incremental_commits=inc_commits,
            total_commits=total_commits,
            reuse_scope=reuse_scope,
            created_at=_utc(row["created_at"]),
        )

    async def create_collection(
        self,
        name: str,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        description: str = "",
        *,
        tenant_id: str = "default",
        created_by: str = "",
        embedding_dim_custom: bool = False,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool = False,
        formal_only: bool = False,
    ) -> CollectionInfo:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                """
                INSERT INTO collections (
                    name, tenant_id, description, created_by, embed_provider, embed_model,
                    embedding_dim, embedding_dim_custom, embedding_profile_id, rerank_provider, rerank_model,
                    rerank_profile_id, requires_vision, formal_only
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (name) DO NOTHING
                RETURNING *
                """,
                (
                    name,
                    tenant_id,
                    description,
                    created_by,
                    embed_provider,
                    embed_model,
                    embedding_dim,
                    embedding_dim_custom,
                    embedding_profile_id,
                    rerank_provider,
                    rerank_model,
                    rerank_profile_id,
                    requires_vision,
                    formal_only,
                ),
            )
            row = await cur.fetchone()
            if row is None:
                cursor = await conn.execute("SELECT * FROM collections WHERE name = %s", (name,))
                row = await cursor.fetchone()
                if row is None:
                    raise ValueError(f"Collection name '{name}' is already in use.")
            await conn.commit()
            return await self._enrich_collection(conn, row)

    async def update_collection_tenant(self, name: str, tenant_id: str) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                "UPDATE collections SET tenant_id = %s WHERE name = %s",
                (tenant_id, name),
            )
            await conn.commit()

    async def update_collection_profile(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> CollectionInfo | None:
        async with self.acquire_connection() as conn:
            current = await (
                await conn.execute("SELECT description FROM collections WHERE name = %s", (name,))
            ).fetchone()
            if current is None:
                return None
            target = new_name or name
            if target != name:
                clash = await (
                    await conn.execute("SELECT 1 AS ok FROM collections WHERE name = %s", (target,))
                ).fetchone()
                if clash is not None:
                    raise ValueError(f"Collection name '{target}' is already in use.")
            await conn.execute(
                "UPDATE collections SET name = %s, description = %s WHERE name = %s",
                (target, current["description"] if description is None else description, name),
            )
            if target != name:
                await conn.execute(
                    "UPDATE chat_conversations SET collection_name = %s WHERE collection_name = %s",
                    (target, name),
                )
            await conn.commit()
        return await self.get_collection(target)

    async def find_collection_owner(self, name: str) -> str | None:
        async with self.acquire_connection() as conn:
            cursor = await conn.execute("SELECT tenant_id FROM collections WHERE name = %s", (name,))
            row = await cursor.fetchone()
            return row["tenant_id"] if row else None

    async def get_collection(self, name: str) -> CollectionInfo | None:
        async with self.acquire_connection() as conn:
            row = await (await conn.execute("SELECT * FROM collections WHERE name = %s", (name,))).fetchone()
            return await self._enrich_collection(conn, row) if row else None

    async def visualize_collection(
        self, name: str, tenant_id: str, max_chunks: int,
    ) -> CollectionVisualization | None:
        async with self.acquire_connection() as conn:
            await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return await read_collection_visualization(conn, name, tenant_id, max_chunks, postgres=True)

    async def get_collection_by_id(self, collection_id: str) -> CollectionInfo | None:
        async with self.acquire_connection() as conn:
            row = await (await conn.execute(
                "SELECT * FROM collections WHERE collection_id = %s::uuid", (collection_id,)
            )).fetchone()
            return await self._enrich_collection(conn, row) if row else None

    async def list_collections(self) -> list[CollectionInfo]:
        async with self.acquire_connection() as conn:
            rows = await (await conn.execute("SELECT * FROM collections ORDER BY created_at DESC")).fetchall()
            return [await self._enrich_collection(conn, r) for r in rows]

    async def list_embedding_bindings(self) -> list[tuple[str, int]]:
        async with self.acquire_connection() as conn:
            cursor = await conn.execute("SELECT DISTINCT embedding_profile_id, embedding_dim FROM collections")
            return [(row["embedding_profile_id"], row["embedding_dim"]) for row in await cursor.fetchall()]

    async def delete_collection(self, name: str) -> list[str]:
        async with self.acquire_connection() as conn:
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
            await conn.execute(
                "DELETE FROM blob_acl WHERE (resource_kind = 'doc_chunk' AND resource_id = %s) "
                "OR (resource_kind = 'editor_image' AND resource_id LIKE %s)",
                (str(cid), f"{cid}:%"),
            )
            await conn.execute("DELETE FROM collections WHERE collection_id = %s", (cid,))
            purged = await self._decrement_blobs(conn, blobs)
            await conn.commit()
            return purged

    async def clear_collection(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool | None = None,
    ) -> list[str]:
        async with self.acquire_connection() as conn, conn.transaction():
            await conn.execute(
                "SELECT collection_id FROM collections WHERE collection_id = %s::uuid FOR UPDATE",
                (collection_id,),
            )
            cur = await conn.execute(
                """
                SELECT blob_uri, hi_res_blob_uri FROM chunks_active WHERE collection_id = %s::uuid
                UNION ALL
                SELECT blob_uri, hi_res_blob_uri FROM chunks_staged WHERE collection_id = %s::uuid
                UNION ALL
                SELECT blob_uri, hi_res_blob_uri FROM chunks_history WHERE collection_id = %s::uuid
                """,
                (collection_id, collection_id, collection_id),
            )
            blobs = [uri for row in await cur.fetchall() for uri in row.values() if uri]
            await conn.execute(
                "DELETE FROM doc_lineages WHERE collection_id = %s::uuid", (collection_id,)
            )
            await conn.execute("DELETE FROM ingest_jobs WHERE collection_id = %s::uuid", (collection_id,))
            await conn.execute(
                "UPDATE collections SET churn_deletes = 0, embed_provider = %s, "
                "embed_model = %s, embedding_dim = CASE WHEN embedding_dim_custom "
                "THEN embedding_dim ELSE %s END, embedding_profile_id = %s, "
                "rerank_provider = %s, rerank_model = %s, rerank_profile_id = %s"
                + (", requires_vision = %s" if requires_vision is not None else "")
                + " WHERE collection_id = %s::uuid",
                (
                    embed_provider,
                    embed_model,
                    embedding_dim,
                    embedding_profile_id,
                    rerank_provider,
                    rerank_model,
                    rerank_profile_id,
                    *([requires_vision] if requires_vision is not None else []),
                    collection_id,
                ),
            )
            await conn.execute(
                "DELETE FROM blob_acl WHERE resource_kind = 'doc_chunk' AND resource_id = %s",
                (collection_id,),
            )
            return await self._decrement_blobs(conn, blobs)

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
            source_digest=str(row.get("source_digest") or ""),
            source_blob_uri=str(row.get("source_blob_uri") or ""),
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
        async with self.acquire_connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM doc_lineages WHERE collection_id = %s AND external_id = %s",
                    (collection_id, external_id),
                )
            ).fetchone()
            return await self._row_to_lineage(conn, row) if row else None

    async def get_lineage(self, lineage_id: str) -> DocLineage | None:
        async with self.acquire_connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM doc_lineages WHERE lineage_id = %s", (lineage_id,))
            ).fetchone()
            return await self._row_to_lineage(conn, row) if row else None

    async def rename_lineage_external_id(
        self, collection_id: str, lineage_id: str, external_id: str,
    ) -> None:
        other = await self.get_lineage_by_external_id(collection_id, external_id)
        if other is not None and other.lineage_id != lineage_id:
            raise ConcurrencyConflictError(f"'{external_id}' already exists.")
        async with self.acquire_connection() as conn, conn.transaction():
            await conn.execute(
                """
                UPDATE doc_lineages
                SET external_id = %s
                WHERE lineage_id = %s::uuid AND collection_id = %s::uuid
                """,
                (external_id, lineage_id, collection_id),
            )

    async def list_lineages(self, collection_id: str, include_deleted: bool = True) -> list[DocLineage]:
        sql = "SELECT * FROM doc_lineages WHERE collection_id = %s"
        if not include_deleted:
            sql += " AND is_deleted = FALSE"
        sql += " ORDER BY updated_at DESC"
        async with self.acquire_connection() as conn:
            rows = await (await conn.execute(sql, (collection_id,))).fetchall()
            return [await self._row_to_lineage(conn, r) for r in rows]

    async def get_active_chunks_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                """
                SELECT c.*, c.embedding::text AS embedding, l.title AS doc_title,
                       l.external_id AS external_id, k.embedding_dim
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                JOIN collections k ON c.collection_id = k.collection_id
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
        async with self.acquire_connection() as conn:
            for table, status in [
                ("chunks_active", "CURRENT"),
                ("chunks_staged", "STAGED"),
                ("chunks_history", "SUPERSEDED"),
            ]:
                cur = await conn.execute(
                    f"""
                    SELECT c.*, c.embedding::text AS embedding, l.title AS doc_title,
                           l.external_id AS external_id, k.embedding_dim
                    FROM {table} c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    JOIN collections k ON c.collection_id = k.collection_id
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

        async with self.acquire_connection() as conn:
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
                        ocr_model=r.get("ocr_model") or "",
                        ocr_confidence=(
                            None if r.get("ocr_confidence") is None else float(r.get("ocr_confidence"))
                        ),
                        needs_visual_verification=bool(r.get("needs_visual_verification") or False),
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
        async with self.acquire_connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT version_id, lineage_id, version, committed_at, valid_from, valid_to, "
                "page_fingerprints, toc_tree, diff_summary, diff_events FROM doc_versions WHERE lineage_id = %s AND version = %s",
                    (lineage_id, version),
                )
            ).fetchone()
            return await self._row_to_version(row) if row else None

    async def get_version_markdown(self, lineage_id: str, version: int) -> str | None:
        async with self.acquire_connection() as conn:
            cursor = await conn.execute(
                "SELECT source_markdown FROM doc_versions WHERE lineage_id = %s::uuid AND version = %s",
                (lineage_id, version),
            )
            row = await cursor.fetchone()
            return row["source_markdown"] if row else None

    async def version_attributes(self, lineage_id: str, version: int) -> list[tuple[str, str, str]]:
        async with self.acquire_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT a.attr_key, a.value_text, a.value_kind
                FROM doc_version_attributes a
                JOIN doc_versions v ON v.version_id = a.version_id
                WHERE v.lineage_id = %s::uuid AND v.version = %s
                ORDER BY a.attr_key
                """,
                (lineage_id, version),
            )
            return [
                (row["attr_key"], row["value_text"], row["value_kind"])
                for row in await cursor.fetchall()
            ]

    async def snapshot_version_number(
        self, lineage_id: str, valid: datetime, tx: datetime
    ) -> int | None:
        """Latest eligible edition number. Callers must still verify membership."""
        sql = """
            SELECT version FROM doc_versions
            WHERE lineage_id = %s::uuid AND committed_at <= %s
              AND (valid_from IS NULL OR valid_from <= %s)
              AND (valid_to IS NULL OR valid_to > %s)
            ORDER BY version DESC LIMIT 1
        """
        when = ensure_utc(valid)
        async with self.acquire_connection() as conn:
            cur = await conn.execute(sql, (lineage_id, ensure_utc(tx), when, when))
            row = await cur.fetchone()
        return row["version"] if row else None

    async def list_versions(self, lineage_id: str) -> list[DocVersion]:
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT version_id, lineage_id, version, committed_at, valid_from, valid_to, "
                "page_fingerprints, toc_tree, diff_summary, diff_events FROM doc_versions WHERE lineage_id = %s ORDER BY version DESC",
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
        async with self.acquire_connection() as conn:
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
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT cache_key, dimensions, embedding::text AS embedding
                    FROM embedding_cache WHERE cache_key = ANY(%s)
                    """,
                    (unique_keys,),
                )
            ).fetchall()
        out: dict[str, list[float]] = {}
        for r in rows:
            vec = parse_vector(r["embedding"], r["dimensions"])
            if vec is not None:
                out[r["cache_key"]] = vec
        return out

    async def put_cached_embeddings(
        self,
        entries: list[tuple[str, str, int, list[float]]],
    ) -> None:
        if not entries:
            return
        async with self.acquire_connection() as conn, conn.transaction():
            for key, model_fp, dim, vec in entries:
                await conn.execute(
                    """
                    INSERT INTO embedding_cache (cache_key, model_fingerprint, dimensions, embedding)
                    VALUES (%s, %s, %s, %s::vector)
                    ON CONFLICT (cache_key) DO NOTHING
                    """,
                    (key, model_fp, dim, vector_literal(vec)),
                )

    async def get_cross_refs_for_chunks(self, chunk_ids: list[str]) -> dict[str, list[CrossRefEdge]]:
        if not chunk_ids:
            return {}
        async with self.acquire_connection() as conn:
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
        async with self.acquire_connection() as conn:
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
        ocr_model: str = "",
        ocr_confidence: float | None = None,
        needs_visual_verification: bool = False,
    ) -> None:
        await conn.execute(
            f"""
            INSERT INTO {table} (
                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                exact_hash, perceptual_hash, section_path, text_content,
                blob_uri, hi_res_blob_uri, page_num, bbox,
                valid_period, tx_period, embed_status, embedding,
                ocr_model, ocr_confidence, needs_visual_verification
            ) VALUES (
                %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s::jsonb,
                tstzrange(%s::timestamptz, %s::timestamptz, '[)'),
                tstzrange(%s::timestamptz, %s::timestamptz, '[)'),
                %s, %s::vector,
                %s, %s, %s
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
                ocr_model or "",
                ocr_confidence,
                needs_visual_verification,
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
                        **_ocr_kwargs(r),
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
                        **_ocr_kwargs(r),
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
        expected_embedding: tuple[str, str, int] | None = None,
        version_snapshot_chunks: list[ChunkRecord] | None = None,
        use_commit_time_as_valid_from: bool = False,
        embedding_jobs: list[dict[str, Any]] | None = None,
        toc_backfill_spec: dict[str, Any] | None = None,
        source_markdown: str | None = None,
        ingest_commit: IngestCommit | None = None,
        attributes: list[tuple[str, str, str]] | None = None,
        source_digest: str = "",
    ) -> tuple[DocLineage, int]:
        _ = is_staged
        toc_json = json.dumps([n.model_dump() for n in toc_tree], ensure_ascii=False)
        fps_json = json.dumps(page_fingerprints, ensure_ascii=False)

        async with self.acquire_connection() as conn:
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

                if expected_embedding is not None:
                    binding = await conn.execute(
                        "SELECT embed_provider, embed_model, embedding_dim FROM collections "
                        "WHERE collection_id = %s::uuid FOR NO KEY UPDATE",
                        (collection_id,),
                    )
                    row = await binding.fetchone()
                    if row is None or tuple(row.values()) != expected_embedding:
                        raise ValueError("The collection embedding settings changed during ingestion. Retry the upsert.")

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
                                    active_toc = %s::jsonb, updated_at = %s, source_digest = %s
                                WHERE lineage_id = %s::uuid
                                RETURNING *
                                """,
                                (title, source_format, new_ver, fps_json, toc_json, ts_tx, source_digest, lineage_id),
                            )
                        ).fetchone()
                    else:
                        lrow = await (
                            await conn.execute(
                                """
                                UPDATE doc_lineages
                                SET title = %s, current_version = %s, updated_at = %s, source_digest = %s
                                WHERE lineage_id = %s::uuid
                                RETURNING *
                                """,
                                (title, new_ver, ts_tx, source_digest, lineage_id),
                            )
                        ).fetchone()
                else:
                    lrow = await (
                        await conn.execute(
                            """
                            INSERT INTO doc_lineages (
                                collection_id, external_id, title, source_format,
                                current_version, is_deleted, page_fingerprints, active_toc, updated_at,
                                source_digest
                            ) VALUES (%s::uuid, %s, %s, %s, 1, FALSE, %s::jsonb, %s::jsonb, %s, %s)
                            ON CONFLICT (collection_id, external_id) DO NOTHING
                            RETURNING *
                            """,
                            (collection_id, external_id, title, source_format, fps_json, toc_json, ts_tx, source_digest),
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
                        embedding_lit=vector_literal(ch.embedding),
                        ocr_model=ch.ocr_model,
                        ocr_confidence=ch.ocr_confidence,
                        needs_visual_verification=ch.needs_visual_verification,
                    )

                if version_snapshot_chunks:
                    for snap in version_snapshot_chunks:
                        await conn.execute(
                            """
                            INSERT INTO doc_version_chunks (
                                lineage_id, version, chunk_id, anchor_id, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, page_num, bbox,
                                ocr_model, ocr_confidence, needs_visual_verification
                            ) VALUES (
                                %s::uuid, %s, %s::uuid, %s::uuid, %s,
                                %s, %s, %s, %s,
                                %s, %s, %s::jsonb,
                                %s, %s, %s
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
                                snap.ocr_model,
                                snap.ocr_confidence,
                                snap.needs_visual_verification,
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
                            structure_confidence, keyphrases, anchor_embedding, text_medoids, visual_medoids
                        ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s::jsonb, %s::vector, %s::jsonb, %s::jsonb)
                        ON CONFLICT (lineage_id, version, section_path) DO UPDATE SET
                            structure_confidence = EXCLUDED.structure_confidence,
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
                            tv.structure_confidence,
                            json.dumps(tv.keyphrases, ensure_ascii=False),
                            vector_literal(tv.anchor_embedding),
                            json.dumps(tv.text_medoids),
                            json.dumps(tv.visual_medoids),
                        ),
                    )

                version_id = str(uuid.uuid4())
                await conn.execute(
                    """
                    INSERT INTO doc_versions (
                        version_id, lineage_id, version, committed_at, valid_from, valid_to,
                        page_fingerprints, toc_tree, diff_summary, diff_events, source_markdown
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s)
                    """,
                    (
                        version_id,
                        lineage_id,
                        new_ver,
                        ts_tx,
                        ts_vf,
                        ts_vt,
                        fps_json,
                        toc_json,
                        diff_summary.model_dump_json(),
                        json.dumps([e.model_dump() for e in diff_events], ensure_ascii=False),
                        source_markdown,
                    ),
                )
                for key, value, kind in attributes or ():
                    await conn.execute(
                        """
                        INSERT INTO doc_version_attributes (version_id, attr_key, value_text, value_kind)
                        VALUES (%s::uuid, %s, %s, %s)
                        """,
                        (version_id, key, value, kind),
                    )

                if new_blobs:
                    col_row = await (
                        await conn.execute(
                            "SELECT tenant_id FROM collections WHERE collection_id = %s::uuid",
                            (collection_id,),
                        )
                    ).fetchone()
                    col_tid = col_row["tenant_id"] if col_row else "default"
                    for b_uri, _, _ in new_blobs:
                        await conn.execute(
                            "DELETE FROM blob_acl WHERE blob_uri = %s AND resource_kind = 'editor_image' "
                            "AND tenant_id = %s AND resource_id = %s || ':' || owner_user_id",
                            (b_uri, col_tid, collection_id),
                        )
                        await conn.execute(
                            """
                            INSERT INTO blob_acl (
                                blob_uri, resource_kind, resource_id, tenant_id, owner_user_id, created_at
                            ) VALUES (%s, 'doc_chunk', %s, %s, '', %s)
                            ON CONFLICT (blob_uri, resource_kind, resource_id) DO NOTHING
                            """,
                            (b_uri, collection_id, col_tid, ts_tx),
                        )

                if embedding_jobs:
                    for job in embedding_jobs:
                        dedup_key = (
                            f"chunk:{collection_id}:{lineage_id}:{job['anchor_id']}:"
                            f"{job['generation']}:{job['exact_hash']}:{job['embedding_spec']}"
                        )
                        await conn.execute(
                            """
                            INSERT INTO embedding_jobs (
                                job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                                anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                                modality, text_content, blob_uri, cache_key, is_staged,
                                status, attempts, max_attempts, next_retry_at,
                                lease_token, lease_until, last_error, created_at, updated_at, usage_user_id
                            ) VALUES (
                                %s, %s, 'chunk', %s::uuid, %s::uuid, %s,
                                %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s,
                                'PENDING', 0, %s, %s,
                                NULL, NULL, '', %s, %s, %s
                            )
                            ON CONFLICT (dedup_key) DO NOTHING
                            """,
                            (
                                str(uuid.uuid4()),
                                dedup_key,
                                collection_id,
                                lineage_id,
                                new_ver,
                                job["anchor_id"],
                                job["chunk_id"],
                                int(job["generation"]),
                                job["exact_hash"],
                                job["embedding_spec"],
                                job.get("modality", "text"),
                                job.get("text_content", ""),
                                job.get("blob_uri"),
                                job.get("cache_key", ""),
                                bool(job.get("is_staged")),
                                int(job.get("max_attempts", 5)),
                                ts_tx,
                                ts_tx,
                                ts_tx,
                                str(job.get("usage_user_id", "")),
                            ),
                        )

                if toc_backfill_spec:
                    spec_str = str(toc_backfill_spec["embedding_spec"])
                    toc_dedup = f"toc:{collection_id}:{lineage_id}:{new_ver}:{spec_str}"
                    await conn.execute(
                        """
                        INSERT INTO embedding_jobs (
                            job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                            anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                            modality, text_content, blob_uri, cache_key, is_staged,
                            status, attempts, max_attempts, next_retry_at,
                            lease_token, lease_until, last_error, created_at, updated_at, usage_user_id
                        ) VALUES (
                            %s, %s, 'toc', %s::uuid, %s::uuid, %s,
                            '', '', %s, '', %s,
                            'text', %s, NULL, '', FALSE,
                            'PENDING', 0, %s, %s,
                            NULL, NULL, '', %s, %s, %s
                        )
                        ON CONFLICT (dedup_key) DO NOTHING
                        """,
                        (
                            str(uuid.uuid4()),
                            toc_dedup,
                            collection_id,
                            lineage_id,
                            new_ver,
                            new_ver,
                            spec_str,
                            str(toc_backfill_spec.get("doc_title", title)),
                            int(toc_backfill_spec.get("max_attempts", 5)),
                            ts_tx,
                            ts_tx,
                            ts_tx,
                            str(toc_backfill_spec.get("usage_user_id", "")),
                        ),
                    )

                if ingest_commit is not None:
                    await self.ingest_jobs.record_ingest_commit(conn, ingest_commit, lineage_id, new_ver)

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
        vlit = vector_literal(embedding)
        updated = 0
        async with self.acquire_connection() as conn, conn.transaction():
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
        async with self.acquire_connection() as conn:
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
        async with self.acquire_connection() as conn:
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

        async with self.acquire_connection() as conn:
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
                                ocr_model, ocr_confidence, needs_visual_verification,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                ocr_model, ocr_confidence, needs_visual_verification,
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
                                ocr_model, ocr_confidence, needs_visual_verification,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                ocr_model, ocr_confidence, needs_visual_verification,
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
                                ocr_model, ocr_confidence, needs_visual_verification,
                                valid_period, tx_period, embed_status, embedding
                            )
                            SELECT
                                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, hi_res_blob_uri, page_num, bbox,
                                ocr_model, ocr_confidence, needs_visual_verification,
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
        async with self.acquire_connection() as conn, conn.transaction():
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
        async with self.acquire_connection() as conn, conn.transaction():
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
        metadata_filter: MetadataFilter | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        ts_now = _utc(as_of_valid or datetime.now(UTC))
        if self.qdrant is not None and metadata_filter is None:
            try:
                result = await self.qdrant.search(self, collection_id, query_vec, top_k, modality, ts_now)
                if result is not None:
                    return result
            except Exception as exc:
                logger.warning("Qdrant recall unavailable; falling back to PostgreSQL: %s", exc)
        vlit = vector_literal(query_vec)
        async with self.acquire_connection() as conn, conn.transaction():
            if metadata_filter is not None:
                # The HNSW scan applies LIMIT before a versioned EXISTS predicate,
                # which drops every match that is not already in the global top ranks.
                await conn.execute("SET LOCAL enable_indexscan = off")
                await conn.execute("SET LOCAL enable_bitmapscan = off")
            else:
                await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
            mod_clause = "AND c.modality = %s" if modality else ""
            params: list[Any] = [vlit, collection_id, ts_now]
            if modality:
                params.append(modality)
            filter_sql = ""
            if metadata_filter is not None:
                filter_sql, extra = exists_clause(metadata_filter, "c", "%s")
                params.extend(extra)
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
                  {filter_sql}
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
        metadata_filter: MetadataFilter | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        # Search words as literals so field syntax, wildcards, and Boolean operators
        # from user input cannot change the Tantivy query grammar.
        if metadata_filter is not None:
            return await self._bm25_filtered(
                collection_id, query_text, top_k, as_of_valid=as_of_valid, metadata_filter=metadata_filter,
            )
        lexical_query = postgres_lexical_query(query_text)
        if not lexical_query:
            return []
        ts_now = _utc(as_of_valid or datetime.now(UTC))
        async with self.acquire_connection() as conn:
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
                (collection_id, ts_now, lexical_query, lexical_query, top_k),
            )
            return [
                (self._row_to_chunk(r, status="CURRENT"), round(float(r["score"]), 6))
                for r in await cur.fetchall()
            ]

    async def _bm25_filtered(
        self,
        collection_id: str,
        query_text: str,
        top_k: int,
        *,
        as_of_valid: datetime | None,
        metadata_filter: MetadataFilter,
    ) -> list[tuple[ChunkRecord, float]]:
        """Score the attribute match in Python.

        ParadeDB applies the Tantivy top-k before a SQL EXISTS predicate, so a
        filtered ``@@@`` query can discard the only matching document.
        """
        check_query(query_text)
        if not query_text.strip():
            return []
        ts_now = _utc(as_of_valid or datetime.now(UTC))
        clause, extra = exists_clause(metadata_filter, "c", "%s")
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                f"""
                SELECT c.chunk_id, c.collection_id, c.lineage_id, c.anchor_id, c.version,
                       c.generation, c.modality, c.exact_hash, c.perceptual_hash, c.section_path,
                       c.text_content, c.blob_uri, c.hi_res_blob_uri, c.page_num, c.bbox,
                       c.valid_period, c.tx_period, c.embed_status, c.ocr_model, c.ocr_confidence,
                       c.needs_visual_verification, l.title AS doc_title, l.external_id AS external_id
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.collection_id = %s::uuid
                  AND c.valid_period @> %s::timestamptz
                  {clause}
                """,
                (collection_id, ts_now, *extra),
            )
            rows = await cur.fetchall()

        def rank_rows():
            pairs = [
                (
                    self._row_to_chunk(row, status="CURRENT"),
                    f"{row['section_path'] or ''} {row['text_content'] or ''}",
                )
                for row in rows
            ]
            return _bm25_score_rows(query_text, pairs)[:top_k]

        return await asyncio.to_thread(rank_rows)

    @bounded_scan
    async def search_point_in_time(
        self,
        collection_id: str,
        query_vec: list[float],
        query_text: str,
        at_valid_time: datetime,
        *,
        at_tx_time: datetime | None = None,
        top_k: int = 20,
        metadata_filter: MetadataFilter | None = None,
    ) -> tuple[
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
    ]:
        check_query(query_text)
        ts_v = ensure_utc(at_valid_time)
        ts_tx = ensure_utc(at_tx_time) if at_tx_time is not None else None
        vlit = vector_literal(query_vec)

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
        filter_sql, filter_params = ("", [])
        if metadata_filter is not None:
            filter_sql, filter_params = exists_clause(metadata_filter, "p", "%s")

        async with self.acquire_connection() as conn:
            if metadata_filter is not None:
                await conn.execute("SET LOCAL enable_indexscan = off")
                await conn.execute("SET LOCAL enable_bitmapscan = off")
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
                    {filter_sql}
                    ORDER BY p.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    [*params_union, vlit, *filter_params, vlit, top_k],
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
                    {filter_sql}
                    ORDER BY p.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    [*params_union, vlit, *filter_params, vlit, top_k],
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
                    SELECT p.chunk_id, p.collection_id, p.lineage_id, p.anchor_id, p.version,
                           p.generation, p.modality, p.exact_hash, p.perceptual_hash,
                           p.section_path, p.text_content, p.blob_uri, p.hi_res_blob_uri,
                           p.page_num, p.bbox, p.valid_period, p.tx_period, p.embed_status,
                           p.ocr_model, p.ocr_confidence, p.needs_visual_verification, p.status,
                           l.title AS doc_title, l.external_id AS external_id
                    FROM pit p
                    JOIN doc_lineages l ON p.lineage_id = l.lineage_id
                    WHERE TRUE
                    {filter_sql}
                    """,
                    [*params_union, *filter_params],
                )
                rows = await l_cur.fetchall()

                def rank_rows():
                    chunks = (self._row_to_chunk(row, status=row["status"]) for row in rows)
                    return _bm25_score_rows(
                        query_text, [(chunk, f"{chunk.section_path} {chunk.text_content}") for chunk in chunks],
                    )[:top_k]

                lex_hits = await asyncio.to_thread(rank_rows)

            return text_hits, vis_hits, lex_hits

    async def get_active_toc_vectors(self, collection_id: str) -> list[TocNodeVector]:
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT tv.*, tv.anchor_embedding::text AS anchor_embedding, k.embedding_dim
                    FROM toc_node_vectors tv
                    JOIN collections k ON tv.collection_id = k.collection_id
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
        return self._decode_toc_vectors(rows)

    async def get_toc_vectors_for_versions(
        self, collection_id: str, versions: set[tuple[str, int]]
    ) -> list[TocNodeVector]:
        if not versions:
            return []
        lineages, revisions = zip(*sorted(versions), strict=True)
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                """
                SELECT tv.*, tv.anchor_embedding::text AS anchor_embedding, k.embedding_dim
                FROM toc_node_vectors tv
                JOIN collections k ON tv.collection_id = k.collection_id
                JOIN unnest(%s::uuid[], %s::integer[]) requested(lineage_id, version)
                  ON tv.lineage_id = requested.lineage_id AND tv.version = requested.version
                WHERE tv.collection_id = %s::uuid
                """,
                (list(lineages), list(revisions), collection_id),
            )
            rows = await cur.fetchall()
        return self._decode_toc_vectors(rows)

    @staticmethod
    def _decode_toc_vectors(rows: list[dict[str, Any]]) -> list[TocNodeVector]:
        return [
            TocNodeVector(
                lineage_id=str(r["lineage_id"]),
                collection_id=str(r["collection_id"]),
                version=int(r["version"]),
                section_path=r["section_path"],
                title=r["title"],
                level=int(r["level"]),
                keyphrases=r["keyphrases"] or [],
                anchor_embedding=parse_vector(r["anchor_embedding"], r["embedding_dim"]),
                text_medoids=r["text_medoids"] or [],
                visual_medoids=r["visual_medoids"] or [],
                structure_confidence=float(r.get("structure_confidence") if r.get("structure_confidence") is not None else 1.0),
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
        async with self.acquire_connection() as conn:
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
        async with self.acquire_connection() as conn, conn.transaction():
            for tv in toc_vectors:
                await conn.execute(
                    """
                    INSERT INTO toc_node_vectors (
                        collection_id, lineage_id, version, section_path, title, level,
                        structure_confidence, keyphrases, anchor_embedding, text_medoids, visual_medoids
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s::jsonb, %s::vector, %s::jsonb, %s::jsonb)
                    ON CONFLICT (lineage_id, version, section_path) DO UPDATE SET
                        structure_confidence = EXCLUDED.structure_confidence,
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
                        tv.structure_confidence,
                        json.dumps(tv.keyphrases, ensure_ascii=False),
                        vector_literal(tv.anchor_embedding),
                        json.dumps(tv.text_medoids),
                        json.dumps(tv.visual_medoids),
                    ),
                )

    async def has_pending_embeddings(self, collection_id: str) -> bool:
        async with self.acquire_connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT 1 FROM chunks_active WHERE collection_id = %s::uuid AND embed_status = 'PENDING' LIMIT 1",
                    (collection_id,),
                )
            ).fetchone()
            return row is not None

    async def embedding_readiness(self, collection_id: str) -> dict[str, int]:
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT embed_status, modality, COUNT(*) AS n
                    FROM chunks_active
                    WHERE collection_id = %s::uuid
                    GROUP BY embed_status, modality
                    """,
                    (collection_id,),
                )
            ).fetchall()
        counts: dict[str, int] = {}
        for row in rows:
            status = (row["embed_status"] or "").lower() or "unknown"
            modality = row["modality"] or "text"
            counts[f"{status}_{modality}"] = int(row["n"])
        return counts

    async def get_anchor_chain(self, collection_id: str, anchor_id: str) -> list[ChunkRecord]:
        async with self.acquire_connection() as conn:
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

    async def get_lineage_chunks_at(
        self, lineage_id: str, at_time: datetime, at_tx_time: datetime | None, *, limit: int | None = None
    ) -> list[ChunkRecord]:
        valid = ensure_utc(at_time)
        tx = ensure_utc(at_tx_time) if at_tx_time is not None else None
        predicate = "c.tx_period @> %s::timestamptz" if tx else "upper_inf(c.tx_period)"
        args = [lineage_id, valid, *([tx] if tx else [])]
        queries = [
            f"""
            SELECT c.*, '{status}' AS snapshot_status,
                   l.title AS doc_title, l.external_id AS external_id
            FROM {table} c JOIN doc_lineages l ON l.lineage_id = c.lineage_id
            WHERE c.lineage_id = %s::uuid AND c.valid_period @> %s::timestamptz AND {predicate}
            """
            for table, status in (
                ("chunks_active", "CURRENT"),
                ("chunks_staged", "STAGED"),
                ("chunks_history", "SUPERSEDED"),
            )
        ]
        async with self.acquire_connection() as conn:
            sql = " UNION ALL ".join(queries)
            params = args * len(queries)
            if limit is not None:
                sql += " LIMIT %s"
                params.append(limit)
            cursor = await conn.execute(sql, params)
            return [self._row_to_chunk(row, status=row["snapshot_status"]) for row in await cursor.fetchall()]

    async def list_visible_outlines(
        self, collection_id: str, valid: datetime, tx: datetime
    ) -> list[tuple[str, int, str, list[TocNode]]]:
        facts = " UNION ALL ".join(
            f"""SELECT lineage_id, version FROM {table}
                WHERE collection_id = %s::uuid AND valid_period @> %s::timestamptz AND tx_period @> %s::timestamptz"""
            for table in ("chunks_active", "chunks_staged", "chunks_history")
        )
        query = f"""
            WITH visible AS (
                SELECT lineage_id, MAX(version) AS version FROM ({facts}) facts GROUP BY lineage_id
            )
            SELECT v.lineage_id, v.version, l.external_id, d.toc_tree
            FROM visible v JOIN doc_versions d USING (lineage_id, version)
            JOIN doc_lineages l ON l.lineage_id = v.lineage_id
        """
        args = [collection_id, valid, tx]
        async with self.acquire_connection() as conn:
            rows = await (await conn.execute(query, args * 3)).fetchall()
        return [
            (str(row["lineage_id"]), row["version"], row["external_id"],
             [TocNode.model_validate(node) for node in row["toc_tree"]])
            for row in rows
        ]

    async def get_section_chunks(
        self, lineage_id: str, version: int, section_path_prefix: str = ""
    ) -> list[ChunkRecord]:
        chunks = await self.get_chunks_for_version(lineage_id, version)
        if not section_path_prefix:
            return chunks
        pref = section_path_prefix.strip().lower()
        return [c for c in chunks if c.section_path.lower().startswith(pref)]

    async def compact_index(self, collection_id: str) -> dict[str, Any]:
        return await self.maintain_indexes(manual=True)

    async def maintain_indexes(self, **options):
        from deltarag.storage.index_maintenance import maintain

        with system_rls_bypass("Maintain shared active PostgreSQL indexes"):
            async with self.acquire_connection(migration=True, autocommit=True) as conn:
                return await maintain(conn, **options)

    async def update_collection_bindings(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        embedding_dim_custom: bool = False,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool | None = None,
    ) -> None:
        async with self.acquire_connection() as conn, conn.transaction():
            await conn.execute(
                "SELECT collection_id FROM collections WHERE collection_id = %s::uuid FOR NO KEY UPDATE",
                (collection_id,),
            )
            assignments = [
                "embed_provider = %s",
                "embed_model = %s",
                "embedding_dim = %s",
                "embedding_dim_custom = %s",
                "embedding_profile_id = %s",
                "rerank_provider = %s",
                "rerank_model = %s",
                "rerank_profile_id = %s",
            ]
            params: list[Any] = [
                embed_provider,
                embed_model,
                embedding_dim,
                embedding_dim_custom,
                embedding_profile_id,
                rerank_provider,
                rerank_model,
                rerank_profile_id,
            ]
            if requires_vision is not None:
                assignments.append("requires_vision = %s")
                params.append(requires_vision)
            params.extend((collection_id, embed_provider, embed_model, embedding_dim, embedding_profile_id))
            cursor = await conn.execute(
                f"""
                UPDATE collections SET {', '.join(assignments)} WHERE collection_id = %s::uuid
                AND (
                    (embed_provider = %s AND embed_model = %s AND embedding_dim = %s AND embedding_profile_id = %s)
                    OR ({COLLECTION_WITHOUT_CHUNKS})
                )
                """,
                params,
            )
            if cursor.rowcount == 0:
                raise ValueError("The knowledge base already contains vectors. Clear it before changing the embedding model or dimensions.")

    async def update_collection_embed_spec(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
    ) -> None:
        async with self.acquire_connection() as conn, conn.transaction():
            await conn.execute(
                "SELECT collection_id FROM collections WHERE collection_id = %s::uuid FOR NO KEY UPDATE",
                (collection_id,),
            )
            await conn.execute(
                f"""
                UPDATE collections
                SET embed_provider = %s, embed_model = %s,
                    embedding_dim = CASE WHEN embedding_dim_custom THEN embedding_dim ELSE %s END
                WHERE collection_id = %s::uuid AND embedding_profile_id = '' AND {COLLECTION_WITHOUT_CHUNKS}
                """,
                (embed_provider, embed_model, embedding_dim, collection_id),
            )

    async def get_setting(self, key: str) -> tuple[dict[str, Any], datetime] | None:
        with setting_rls_scope(key):
            async with self.acquire_connection() as conn:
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
        with setting_rls_scope(key):
            async with self.acquire_connection() as conn:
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

    async def compare_and_put_setting(
        self, key: str, value: dict[str, Any], expected: datetime | None
    ) -> bool:
        payload = json.dumps(value, ensure_ascii=False)
        now = datetime.now(UTC)
        if expected is not None:
            now = max(now, expected + timedelta(microseconds=1))
        with setting_rls_scope(key):
            async with self.acquire_connection() as conn:
                if expected is None:
                    cursor = await conn.execute(
                        "INSERT INTO system_settings (key, value_json, updated_at) "
                        "VALUES (%s, %s::jsonb, %s) ON CONFLICT(key) DO NOTHING",
                        (key, payload, now),
                    )
                else:
                    cursor = await conn.execute(
                        "UPDATE system_settings SET value_json = %s::jsonb, updated_at = %s "
                        "WHERE key = %s AND updated_at = %s",
                        (payload, now, key, expected),
                    )
                return cursor.rowcount == 1

    async def create_conversation(
        self,
        *,
        conversation_id: str,
        collection_name: str,
        title: str,
        model: str = "",
        tenant_id: str = "default",
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        async with self.acquire_connection() as conn:
            await conn.execute(
                """
                INSERT INTO chat_conversations (
                    conversation_id, collection_name, tenant_id, owner_user_id, title, model, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (conversation_id, collection_name, tenant_id, owner_user_id, title, model, now, now),
            )
        iso = now.isoformat()
        return {
            "conversation_id": conversation_id,
            "collection_name": collection_name,
            "tenant_id": tenant_id,
            "owner_user_id": owner_user_id,
            "title": title,
            "model": model,
            "created_at": iso,
            "updated_at": iso,
            "message_count": 0,
        }

    async def list_conversations(
        self,
        limit: int = 50,
        *,
        tenant_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where_clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            where_clauses.append("c.tenant_id = %s")
            params.append(tenant_id)
        if owner_user_id is not None:
            where_clauses.append("(c.owner_user_id = '' OR c.owner_user_id = %s)")
            params.append(owner_user_id)
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        params.append(limit)
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    f"""
                    SELECT c.*, COUNT(m.message_id) AS message_count
                    FROM chat_conversations c
                    LEFT JOIN chat_messages m ON c.conversation_id = m.conversation_id
                    {where_sql}
                    GROUP BY c.conversation_id
                    ORDER BY c.updated_at DESC
                    LIMIT %s
                    """,
                    params,
                )
            ).fetchall()
            return [
                {
                    "conversation_id": r["conversation_id"],
                    "collection_name": r["collection_name"],
                    "tenant_id": r.get("tenant_id") or "default",
                    "owner_user_id": r.get("owner_user_id") or "",
                    "title": r["title"],
                    "model": r["model"],
                    "created_at": _utc(r["created_at"]).isoformat(),
                    "updated_at": _utc(r["updated_at"]).isoformat(),
                    "message_count": int(r["message_count"]),
                }
                for r in rows
            ]

    async def update_conversation_ownership(
        self,
        conversation_id: str,
        *,
        tenant_id: str,
        owner_user_id: str = "",
    ) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                """
                UPDATE chat_conversations
                SET tenant_id = %s,
                    owner_user_id = CASE WHEN owner_user_id = '' THEN %s ELSE owner_user_id END
                WHERE conversation_id = %s
                """,
                (tenant_id, owner_user_id, conversation_id),
            )
            await conn.commit()

    async def find_conversation_owner(self, conversation_id: str) -> str | None:
        async with self.acquire_connection() as conn:
            cursor = await conn.execute(
                "SELECT tenant_id FROM chat_conversations WHERE conversation_id = %s", (conversation_id,)
            )
            row = await cursor.fetchone()
            return row["tenant_id"] if row else None

    async def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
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
                "tenant_id": r.get("tenant_id") or "default",
                "owner_user_id": r.get("owner_user_id") or "",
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
        async with self.acquire_connection() as conn:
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

    @staticmethod
    def _row_to_share(row: dict[str, Any]) -> dict[str, Any]:
        tenant_ids = row["tenant_ids"]
        if isinstance(tenant_ids, str):
            tenant_ids = json.loads(tenant_ids or "[]")
        return {
            "token": row["token"],
            "conversation_id": str(row["conversation_id"]),
            "tenant_id": row["tenant_id"],
            "scope": row["scope"],
            "tenant_ids": list(tenant_ids or []),
            "allow_clone": bool(row["allow_clone"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"].isoformat()
            if hasattr(row["created_at"], "isoformat")
            else str(row["created_at"]),
        }

    async def upsert_conversation_share(
        self,
        *,
        conversation_id: str,
        tenant_id: str,
        scope: str,
        tenant_ids: list[str],
        allow_clone: bool,
        created_by: str = "",
    ) -> dict[str, Any]:
        token = uuid.uuid4().hex
        clean_tids = sorted({tid for tid in tenant_ids if tid})
        async with self.acquire_connection() as conn:
            await conn.execute(
                "DELETE FROM conversation_shares WHERE conversation_id = %s",
                (conversation_id,),
            )
            cur = await conn.execute(
                """
                INSERT INTO conversation_shares (
                    token, conversation_id, tenant_id, scope, tenant_ids,
                    allow_clone, created_by
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                RETURNING *
                """,
                (
                    token,
                    conversation_id,
                    tenant_id,
                    scope,
                    json.dumps(clean_tids),
                    allow_clone,
                    created_by,
                ),
            )
            row = await cur.fetchone()
            await conn.commit()
            assert row is not None
            return self._row_to_share(row)

    async def get_conversation_share(self, conversation_id: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM conversation_shares WHERE conversation_id = %s",
                (conversation_id,),
            )
            row = await cur.fetchone()
        return self._row_to_share(row) if row else None

    async def get_share_by_token(self, token: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM conversation_shares WHERE token = %s",
                (token,),
            )
            row = await cur.fetchone()
        return self._row_to_share(row) if row else None

    async def delete_conversation_share(self, conversation_id: str) -> bool:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "DELETE FROM conversation_shares WHERE conversation_id = %s",
                (conversation_id,),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def create_api_key(
        self,
        *,
        key_id: str,
        name: str,
        key_hash: str,
        prefix: str,
        tenant_id: str,
        created_by: str,
        scopes: list[str],
    ) -> dict[str, Any]:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                """
                INSERT INTO api_keys (
                    key_id, name, key_hash, prefix, tenant_id, created_by, scopes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                RETURNING *
                """,
                (
                    key_id,
                    name,
                    key_hash,
                    prefix,
                    tenant_id,
                    created_by,
                    json.dumps(sorted(set(scopes))),
                ),
            )
            row = await cur.fetchone()
            await conn.commit()
        assert row is not None
        return self._row_to_api_key(row)

    async def put_cli_auth_code(
        self,
        *,
        code: str,
        user_id: str,
        tenant_id: str,
        redirect_uri: str,
        challenge: str,
        scopes: list[str],
        state: str,
        expires_at: str,
    ) -> None:
        async with self.acquire_connection() as conn:
            now = datetime.now(UTC).isoformat()
            await conn.execute("DELETE FROM cli_auth_codes WHERE expires_at <= %s", (now,))
            await conn.execute(
                """
                INSERT INTO cli_auth_codes (
                    code, user_id, tenant_id, redirect_uri, challenge, scopes_json, state, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    code, user_id, tenant_id, redirect_uri, challenge,
                    json.dumps(scopes), state, expires_at,
                ),
            )
            await conn.commit()

    async def pop_cli_auth_code(self, code: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "DELETE FROM cli_auth_codes WHERE code = %s RETURNING *",
                (code,),
            )
            row = await cur.fetchone()
            await conn.commit()
        if row is None or str(row["expires_at"]) <= datetime.now(UTC).isoformat():
            return None
        scopes = row["scopes_json"]
        if isinstance(scopes, str):
            scopes = json.loads(scopes or "[]")
        return {
            "user_id": row["user_id"],
            "tenant_id": row["tenant_id"],
            "redirect_uri": row["redirect_uri"],
            "challenge": row["challenge"],
            "scopes": list(scopes or []),
            "state": row["state"],
        }

    async def put_cli_device_grant(
        self, *, device_code: str, user_code: str, scopes: list[str], expires_at: str,
    ) -> None:
        async with self.acquire_connection() as conn:
            now = datetime.now(UTC).isoformat()
            await conn.execute("DELETE FROM cli_device_grants WHERE expires_at <= %s", (now,))
            await conn.execute(
                """
                INSERT INTO cli_device_grants (
                    device_code, user_code, scopes_json, status, expires_at
                ) VALUES (%s, %s, %s, 'pending', %s)
                """,
                (device_code, user_code, json.dumps(scopes), expires_at),
            )
            await conn.commit()

    async def approve_cli_device_grant(
        self, user_code: str, user_id: str, tenant_id: str, scopes: list[str],
    ) -> bool:
        async with self.acquire_connection() as conn:
            now = datetime.now(UTC).isoformat()
            cursor = await conn.execute(
                """
                UPDATE cli_device_grants
                SET status = 'approved', user_id = %s, tenant_id = %s, scopes_json = %s
                WHERE user_code = %s AND status = 'pending' AND expires_at > %s
                """,
                (user_id, tenant_id, json.dumps(scopes), user_code, now),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def take_cli_device_grant(self, device_code: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM cli_device_grants WHERE device_code = %s", (device_code,),
            )
            row = await cur.fetchone()
            if row is None or str(row["expires_at"]) <= datetime.now(UTC).isoformat():
                await conn.execute(
                    "DELETE FROM cli_device_grants WHERE device_code = %s", (device_code,),
                )
                await conn.commit()
                return None
            if row["status"] != "approved":
                return {"status": "pending"}
            await conn.execute(
                "DELETE FROM cli_device_grants WHERE device_code = %s", (device_code,),
            )
            await conn.commit()
        scopes = row["scopes_json"]
        if isinstance(scopes, str):
            scopes = json.loads(scopes or "[]")
        return {
            "status": "approved",
            "user_id": row["user_id"],
            "tenant_id": row["tenant_id"],
            "scopes": list(scopes or []),
        }

    async def set_lineage_source_blob(self, lineage_id: str, blob_uri: str) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                "UPDATE doc_lineages SET source_blob_uri = %s WHERE lineage_id = %s",
                (blob_uri, lineage_id),
            )
            await conn.commit()

    @staticmethod
    def _row_to_api_key(row: dict[str, Any]) -> dict[str, Any]:
        scopes = row["scopes"]
        if isinstance(scopes, str):
            scopes = json.loads(scopes or "[]")
        return {
            "key_id": row["key_id"],
            "name": row["name"],
            "key_hash": row["key_hash"],
            "prefix": row["prefix"],
            "tenant_id": row["tenant_id"],
            "created_by": row["created_by"],
            "scopes": list(scopes or []),
            "last_used_at": row["last_used_at"].isoformat()
            if hasattr(row["last_used_at"], "isoformat") and row["last_used_at"]
            else row["last_used_at"],
            "created_at": row["created_at"].isoformat()
            if hasattr(row["created_at"], "isoformat")
            else str(row["created_at"]),
            "revoked_at": row["revoked_at"].isoformat()
            if hasattr(row["revoked_at"], "isoformat") and row["revoked_at"]
            else row["revoked_at"],
        }

    async def list_api_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM api_keys WHERE tenant_id = %s ORDER BY created_at DESC",
                    (tenant_id,),
                )
            ).fetchall()
        return [self._row_to_api_key(row) for row in rows]

    async def get_api_key_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        async with self.acquire_connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM api_keys WHERE key_hash = %s",
                    (key_hash,),
                )
            ).fetchone()
        return self._row_to_api_key(row) if row else None

    async def touch_api_key(self, key_id: str) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                "UPDATE api_keys SET last_used_at = now() WHERE key_id = %s",
                (key_id,),
            )
            await conn.commit()

    async def revoke_api_key(self, key_id: str, tenant_id: str) -> bool:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "UPDATE api_keys SET revoked_at = now() WHERE key_id = %s AND tenant_id = %s "
                "AND revoked_at IS NULL",
                (key_id, tenant_id),
            )
            await conn.commit()
        return cur.rowcount > 0

    async def record_usage(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        async with self.acquire_connection() as conn, conn.cursor() as cursor:
            await cursor.executemany(
                """
                INSERT INTO usage_events (
                    event_id, tenant_id, user_id, source, provider, model, operation,
                    prompt_tokens, output_tokens, total_tokens, estimated, ref_id,
                    collection, metadata, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s::jsonb, COALESCE(%s::timestamptz, now())
                )
                """,
                [
                    (
                        event["event_id"],
                        event.get("tenant_id") or "default",
                        event.get("user_id") or "",
                        event["source"],
                        event.get("provider") or "",
                        event.get("model") or "",
                        event.get("operation") or "",
                        int(event.get("prompt_tokens") or 0),
                        int(event.get("output_tokens") or 0),
                        int(event.get("total_tokens") or event.get("prompt_tokens", 0) + event.get("output_tokens", 0)),
                        bool(event.get("estimated", True)),
                        event.get("ref_id") or "",
                        event.get("collection") or "",
                        json.dumps(event.get("metadata") or {}),
                        event.get("created_at"),
                    )
                    for event in events
                ],
            )
            await conn.commit()

    async def usage_rows(
        self, tenant_id: str, *, since: str, user_id: str = ""
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, source, provider, model, user_id, "
            "SUM(prompt_tokens) AS prompt_tokens, SUM(output_tokens) AS output_tokens, "
            "SUM(total_tokens) AS total_tokens, SUM(CASE WHEN estimated THEN 1 ELSE 0 END) "
            "AS estimated_events, COUNT(*) AS events "
            "FROM usage_events WHERE tenant_id = %s AND created_at >= %s::timestamptz"
        )
        params: list[Any] = [tenant_id, since]
        if user_id:
            sql += " AND user_id = %s"
            params.append(user_id)
        sql += " GROUP BY day, source, provider, model, user_id ORDER BY day DESC"
        async with self.acquire_connection() as conn:
            rows = await (await conn.execute(sql, tuple(params))).fetchall()
        return [dict(row) for row in rows]

    async def delete_chat_message(self, conversation_id: str, message_id: str) -> bool:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                "DELETE FROM chat_messages WHERE conversation_id = %s AND message_id = %s",
                (conversation_id, message_id),
            )
            return cur.rowcount > 0

    async def save_chat_follow_ups(self, conversation_id: str, message_id: str, questions: list[str]) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                "UPDATE chat_messages SET follow_ups_json = %s::jsonb WHERE conversation_id = %s AND message_id = %s",
                (json.dumps(questions, ensure_ascii=False), conversation_id, message_id),
            )

    async def list_chat_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        async with self.acquire_connection() as conn:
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
                    "follow_ups": r["follow_ups_json"] or [],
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
        async with self.acquire_connection() as conn:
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

    # --- Blob ACL & Persistent Async Embedding Backfill Queue ---

    async def add_blob_acl(
        self,
        *,
        blob_uri: str,
        resource_kind: str,
        resource_id: str,
        tenant_id: str,
        owner_user_id: str = "",
    ) -> None:
        norm_uri = blob_uri.lstrip("/")
        async with self.acquire_connection() as conn:
            await conn.execute(
                """
                INSERT INTO blob_acl (
                    blob_uri, resource_kind, resource_id, tenant_id, owner_user_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, now())
                ON CONFLICT (blob_uri, resource_kind, resource_id) DO UPDATE SET
                    tenant_id = EXCLUDED.tenant_id,
                    owner_user_id = EXCLUDED.owner_user_id
                """,
                (norm_uri, resource_kind, resource_id, tenant_id, owner_user_id),
            )
            await conn.commit()

    async def list_blob_acls(self, blob_uri: str) -> list[dict[str, Any]]:
        norm_uri = blob_uri.lstrip("/")
        async with self.acquire_connection() as conn:
            rows = await (
                await conn.execute("SELECT * FROM blob_acl WHERE blob_uri = %s AND resource_kind <> 'doc_chunk'", (norm_uri,))
            ).fetchall()
            out = [
                {
                    "blob_uri": r["blob_uri"],
                    "resource_kind": r["resource_kind"],
                    "resource_id": r["resource_id"],
                    "tenant_id": r["tenant_id"],
                    "owner_user_id": r["owner_user_id"],
                }
                for r in rows
            ]
            # Derive document access from surviving chunks, including historical versions.
            doc_rows = await (
                await conn.execute(
                    """
                    SELECT DISTINCT col.collection_id::text AS collection_id, col.tenant_id
                    FROM (
                        SELECT collection_id FROM chunks_active WHERE blob_uri = %s OR hi_res_blob_uri = %s
                        UNION
                        SELECT collection_id FROM chunks_staged WHERE blob_uri = %s OR hi_res_blob_uri = %s
                        UNION
                        SELECT collection_id FROM chunks_history WHERE blob_uri = %s OR hi_res_blob_uri = %s
                    ) c
                    JOIN collections col ON col.collection_id = c.collection_id
                    """,
                    (norm_uri, norm_uri, norm_uri, norm_uri, norm_uri, norm_uri),
                )
            ).fetchall()
            seen_doc = {(a["resource_kind"], a["resource_id"]) for a in out}
            for r in doc_rows:
                key = ("doc_chunk", r["collection_id"])
                if key not in seen_doc:
                    out.append(
                        {
                            "blob_uri": norm_uri,
                            "resource_kind": "doc_chunk",
                            "resource_id": r["collection_id"],
                            "tenant_id": r["tenant_id"],
                            "owner_user_id": "",
                        }
                    )
            return out

    async def delete_blob_acls_for_resource(
        self, resource_kind: str, resource_id: str
    ) -> None:
        async with self.acquire_connection() as conn:
            await conn.execute(
                "DELETE FROM blob_acl WHERE resource_kind = %s AND resource_id = %s",
                (resource_kind, resource_id),
            )
            await conn.commit()

    async def seed_legacy_pending_embedding_jobs(
        self, embedding_spec: str, *, provider: str, model: str, dimensions: int,
    ) -> int:
        from deltarag.engine.hasher import compute_embed_cache_key

        inserted = 0
        now = datetime.now(UTC)
        async with self.acquire_connection() as conn, conn.transaction():
            for tbl, is_staged in (
                ("chunks_active", False),
                ("chunks_staged", True),
                ("chunks_history", False),
            ):
                rows = await (
                    await conn.execute(
                        f"""
                        SELECT ch.chunk_id::text AS chunk_id, ch.collection_id::text AS collection_id,
                               ch.lineage_id::text AS lineage_id, ch.version, ch.anchor_id::text AS anchor_id,
                               ch.generation, ch.exact_hash, ch.modality, ch.text_content, ch.blob_uri
                        FROM {tbl} ch JOIN collections c ON c.collection_id = ch.collection_id
                        WHERE ch.embed_status = 'PENDING' AND upper_inf(ch.tx_period)
                          AND c.embed_provider = %s AND c.embed_model = %s AND c.embedding_dim = %s
                        """,
                        (provider, model, dimensions),
                    )
                ).fetchall()
                for r in rows:
                    dedup_key = (
                        f"chunk:{r['collection_id']}:{r['lineage_id']}:{r['anchor_id']}:"
                        f"{int(r['generation'])}:{r['exact_hash']}:{embedding_spec}"
                    )
                    ck = compute_embed_cache_key(
                        input_hash=r["exact_hash"], modality=r["modality"],
                        model_fingerprint=embedding_spec, dimensions=dimensions,
                    )
                    cur = await conn.execute(
                        """
                        INSERT INTO embedding_jobs (
                            job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                            anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                            modality, text_content, blob_uri, cache_key, is_staged,
                            status, attempts, max_attempts, next_retry_at,
                            lease_token, lease_until, last_error, created_at, updated_at
                        ) VALUES (
                            %s, %s, 'chunk', %s::uuid, %s::uuid, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            'PENDING', 0, 5, %s,
                            NULL, NULL, '', %s, %s
                        )
                        ON CONFLICT (dedup_key) DO NOTHING
                        """,
                        (
                            str(uuid.uuid4()),
                            dedup_key,
                            r["collection_id"],
                            r["lineage_id"],
                            int(r["version"]),
                            r["anchor_id"],
                            r["chunk_id"],
                            int(r["generation"]),
                            r["exact_hash"],
                            embedding_spec,
                            r["modality"],
                            r["text_content"] or "",
                            r["blob_uri"],
                            ck,
                            is_staged,
                            now,
                            now,
                            now,
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted += 1
        return inserted

    async def claim_due_embedding_jobs(
        self,
        embedding_spec: str,
        *,
        job_kind: str = "chunk",
        dimensions: int | None = None,
        limit: int = 32,
        lease_seconds: float = 60.0,
        chunk_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        lease_token = str(uuid.uuid4())
        async with self.acquire_connection() as conn, conn.transaction():
            params: list[Any] = [embedding_spec, job_kind, now, now]
            extra_sql = TOC_CHUNK_DEPENDENCIES_RESOLVED if job_kind == "toc" else ""
            if chunk_ids:
                extra_sql += " AND chunk_id = ANY(%s::text[])"
                params.append(chunk_ids)
            if dimensions is not None:
                extra_sql += " AND c.embedding_dim = %s"
                params.append(dimensions)
            params.append(limit)
            rows = await (
                await conn.execute(
                    f"""
                    SELECT j.*, c.tenant_id AS usage_tenant_id, c.name AS usage_collection
                    FROM embedding_jobs j JOIN collections c ON c.collection_id = j.collection_id
                    WHERE embedding_spec = %s
                      AND job_kind = %s
                      AND (
                        (status = 'PENDING' AND next_retry_at <= %s)
                        OR (status = 'RUNNING' AND lease_until IS NOT NULL AND lease_until <= %s)
                      )
                      {extra_sql}
                    ORDER BY next_retry_at ASC, created_at ASC
                    LIMIT %s
                    FOR UPDATE OF j SKIP LOCKED
                    """,
                    params,
                )
            ).fetchall()
            if not rows:
                return []
            ids = [r["job_id"] for r in rows]
            await conn.execute(
                """
                UPDATE embedding_jobs
                SET status = 'RUNNING', lease_token = %s, lease_until = %s, updated_at = %s
                WHERE job_id = ANY(%s::text[])
                """,
                (lease_token, lease_until, now, ids),
            )
            return [
                {
                    "job_id": r["job_id"],
                    "job_kind": r["job_kind"],
                    "usage_tenant_id": r["usage_tenant_id"],
                    "usage_collection": r["usage_collection"],
                    "usage_user_id": r["usage_user_id"],
                    "collection_id": str(r["collection_id"]),
                    "lineage_id": str(r["lineage_id"]),
                    "version": int(r["version"]),
                    "anchor_id": r["anchor_id"],
                    "chunk_id": r["chunk_id"],
                    "generation": int(r["generation"]),
                    "exact_hash": r["exact_hash"],
                    "embedding_spec": r["embedding_spec"],
                    "modality": r["modality"],
                    "text_content": r["text_content"],
                    "blob_uri": r["blob_uri"],
                    "cache_key": r["cache_key"],
                    "is_staged": bool(r["is_staged"]),
                    "attempts": int(r["attempts"]),
                    "max_attempts": int(r["max_attempts"]),
                    "lease_token": lease_token,
                }
                for r in rows
            ]

    async def complete_embedding_job(self, job_id: str, lease_token: str, *, embedded_items: int = 0) -> bool:
        async with self.acquire_connection() as conn:
            cur = await conn.execute(
                """
                UPDATE embedding_jobs
                SET status = 'DONE', lease_token = NULL, lease_until = NULL,
                    last_error = '', updated_at = now()
                WHERE job_id = %s AND lease_token = %s
                """,
                (job_id, lease_token),
            )
            if cur.rowcount:
                await self.ingest_jobs.count_embedded_items(conn, job_id, embedded_items)
            await conn.commit()
            return cur.rowcount > 0

    async def fail_embedding_job(
        self,
        job_id: str,
        lease_token: str,
        *,
        error: str,
        next_retry_at: datetime | None,
        permanent: bool = False,
    ) -> bool:
        now = datetime.now(UTC)
        safe_err = (error or "")[:500]
        async with self.acquire_connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    "SELECT * FROM embedding_jobs WHERE job_id = %s AND lease_token = %s FOR UPDATE",
                    (job_id, lease_token),
                )
            ).fetchone()
            if not row:
                return False
            new_attempts = int(row["attempts"]) + 1
            max_attempts = int(row["max_attempts"])
            is_failed = permanent or new_attempts >= max_attempts or next_retry_at is None
            new_status = "FAILED" if is_failed else "PENDING"
            retry_dt = next_retry_at if next_retry_at is not None else now
            await conn.execute(
                """
                UPDATE embedding_jobs
                SET status = %s, attempts = %s, next_retry_at = %s,
                    lease_token = NULL, lease_until = NULL,
                    last_error = %s, updated_at = %s
                WHERE job_id = %s AND lease_token = %s
                """,
                (new_status, new_attempts, retry_dt, safe_err, now, job_id, lease_token),
            )
            if is_failed and row["job_kind"] == "chunk":
                for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                    await conn.execute(
                        f"""
                        UPDATE {tbl}
                        SET embed_status = 'FAILED'
                        WHERE (chunk_id = %s::uuid OR anchor_id = %s::uuid)
                          AND generation = %s AND exact_hash = %s
                          AND embed_status = 'PENDING' AND upper_inf(tx_period)
                        """,
                        (
                            row["chunk_id"],
                            row["anchor_id"],
                            int(row["generation"]),
                            row["exact_hash"],
                        ),
                    )
            return True

    async def count_open_chunk_jobs(
        self, lineage_id: str, version: int | None = None
    ) -> int:
        async with self.acquire_connection() as conn:
            if version is not None:
                row = await (
                    await conn.execute(
                        """
                        SELECT COUNT(*) AS c FROM embedding_jobs
                        WHERE lineage_id = %s::uuid AND version = %s AND job_kind = 'chunk'
                          AND status IN ('PENDING', 'RUNNING')
                        """,
                        (lineage_id, version),
                    )
                ).fetchone()
            else:
                row = await (
                    await conn.execute(
                        """
                        SELECT COUNT(*) AS c FROM embedding_jobs
                        WHERE lineage_id = %s::uuid AND job_kind = 'chunk'
                          AND status IN ('PENDING', 'RUNNING')
                        """,
                        (lineage_id,),
                    )
                ).fetchone()
            return int(row["c"]) if row else 0

    async def get_version_chunks_with_embeddings(
        self, lineage_id: str, version: int
    ) -> list[ChunkRecord]:
        base_chunks = await self.get_chunks_for_version(lineage_id, version)
        if not base_chunks:
            return []
        chunk_ids = [c.chunk_id for c in base_chunks]
        vec_by_id: dict[str, tuple[list[float] | None, str]] = {}
        async with self.acquire_connection() as conn:
            for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                rows = await (
                    await conn.execute(
                        f"""
                        SELECT c.chunk_id::text AS chunk_id, c.embedding::text AS embedding,
                               c.embed_status, k.embedding_dim
                        FROM {tbl} c
                        JOIN collections k ON c.collection_id = k.collection_id
                        WHERE c.chunk_id = ANY(%s::uuid[])
                        """,
                        (chunk_ids,),
                    )
                ).fetchall()
                for r in rows:
                    if r["embedding"] is not None:
                        vec_by_id[r["chunk_id"]] = (
                            parse_vector(r["embedding"], r["embedding_dim"]),
                            r["embed_status"],
                        )
        enriched: list[ChunkRecord] = []
        for c in base_chunks:
            found = vec_by_id.get(c.chunk_id)
            if found:
                enriched.append(
                    c.model_copy(update={"embedding": found[0], "embed_status": found[1]})
                )
            else:
                enriched.append(c)
        return enriched
