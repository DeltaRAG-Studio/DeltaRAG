from __future__ import annotations

import asyncio
import json
import math
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import numpy as np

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
from deltarag.storage.base import StorageBackend, compute_collection_reuse_stats
from deltarag.storage.bitemporal import ensure_utc, partition_for_valid, subtract_valid
from deltarag.storage.ingest_jobs import IngestCommit, IngestJobStore
from deltarag.storage.ingest_schema import ingest_jobs_ddl

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")
_INF_ISO = "9999-12-31T23:59:59+00:00"


def _ocr_kwargs(row: Any) -> dict[str, Any]:
    keys = set(row.keys()) if hasattr(row, "keys") else set()

    def pick(name: str, default: Any) -> Any:
        if keys and name not in keys:
            return default
        try:
            return row[name]
        except (KeyError, IndexError):
            return default

    confidence = pick("ocr_confidence", None)
    return {
        "ocr_model": pick("ocr_model", "") or "",
        "ocr_confidence": None if confidence is None else float(confidence),
        "needs_visual_verification": bool(pick("needs_visual_verification", 0)),
    }


def _to_iso(dt: datetime | None) -> str:
    if dt is None:
        return _INF_ISO
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _from_iso(val: str | None) -> datetime | None:
    if not val or val == _INF_ISO:
        return None
    dt = datetime.fromisoformat(val)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _pack_vec(vec: list[float] | None) -> bytes | None:
    if vec is None:
        return None
    return np.asarray(vec, dtype=np.float32).tobytes()


def _unpack_vec(blob: bytes | None) -> list[float] | None:
    if blob is None:
        return None
    return np.frombuffer(blob, dtype=np.float32).tolist()


def _bm25_score_rows(
    query_text: str, rows: list[tuple[ChunkRecord, str]]
) -> list[tuple[ChunkRecord, float]]:
    """Lightweight CJK + English BM25 scorer over candidate texts."""
    q_terms = _TOKEN_RE.findall(query_text.lower())
    if not q_terms or not rows:
        return []
    q_set = list(dict.fromkeys(q_terms))

    docs_tokens: list[list[str]] = []
    df: dict[str, int] = {t: 0 for t in q_set}
    total_len = 0
    for _, text in rows:
        toks = _TOKEN_RE.findall(text.lower())
        docs_tokens.append(toks)
        total_len += len(toks)
        seen = set(toks)
        for t in q_set:
            if t in seen:
                df[t] += 1

    n_docs = len(rows)
    avgdl = max(1.0, total_len / n_docs)
    k1 = 1.5
    b = 0.75

    scored: list[tuple[ChunkRecord, float]] = []
    for (chunk, _), toks in zip(rows, docs_tokens, strict=False):
        if not toks:
            continue
        dl = len(toks)
        tf_map: dict[str, int] = {}
        for t in toks:
            if t in df:
                tf_map[t] = tf_map.get(t, 0) + 1
        score = 0.0
        for t in q_set:
            tf = tf_map.get(t, 0)
            if tf == 0:
                continue
            idf = math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / avgdl)))
        if score > 0.0:
            scored.append((chunk, round(score, 6)))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def _cosine_search_rows(
    query_vec: list[float],
    rows: list[tuple[ChunkRecord, bytes | None]],
    top_k: int,
) -> list[tuple[ChunkRecord, float]]:
    q = np.asarray(query_vec, dtype=np.float32)
    q_dim = q.shape[0]
    valid: list[tuple[ChunkRecord, np.ndarray]] = []
    for c, b in rows:
        if b is None:
            continue
        arr = np.frombuffer(b, dtype=np.float32)
        if arr.shape[0] == q_dim:
            valid.append((c, arr))
    if not valid:
        return []
    q_norm = float(np.linalg.norm(q))
    if q_norm > 1e-12:
        q = q / q_norm

    mat = np.vstack([arr for _, arr in valid])
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    sims = (mat / norms) @ q

    top_idx = np.argsort(-sims)[:top_k]
    return [(valid[int(i)][0], round(float(sims[int(i)]), 6)) for i in top_idx]


class SqliteStorage(StorageBackend):
    """Zero-Docker SQLite storage implementing full v0.2 Three-Partition Bi-Temporal contract."""

    backend_name = "sqlite"

    def __init__(self, db_path: str | Path, default_dim: int = 1024) -> None:
        self.db_path = Path(db_path)
        self.default_dim = default_dim
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()
        self.ingest_jobs = IngestJobStore(self._ingest_connection, postgres=False)

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("SqliteStorage not initialized; call await init() first.")
        return self._conn

    @asynccontextmanager
    async def _ingest_connection(self, write: bool):
        async with self._write_lock:
            if write:
                await self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                if write:
                    await self.conn.commit()
            except BaseException:
                if write:
                    await asyncio.shield(self.conn.rollback())
                raise

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS collections (
                collection_id   TEXT PRIMARY KEY,
                name            TEXT UNIQUE NOT NULL,
                tenant_id       TEXT NOT NULL DEFAULT 'default',
                description     TEXT NOT NULL DEFAULT '',
                created_by      TEXT NOT NULL DEFAULT '',
                embed_provider  TEXT NOT NULL,
                embed_model     TEXT NOT NULL,
                embedding_dim   INTEGER NOT NULL DEFAULT 1024,
                embedding_profile_id TEXT NOT NULL DEFAULT '',
                rerank_provider TEXT NOT NULL DEFAULT '',
                rerank_model    TEXT NOT NULL DEFAULT '',
                rerank_profile_id TEXT NOT NULL DEFAULT '',
                requires_vision INTEGER NOT NULL DEFAULT 0,
                churn_deletes   INTEGER NOT NULL DEFAULT 0,
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS doc_lineages (
                lineage_id        TEXT PRIMARY KEY,
                collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                external_id       TEXT NOT NULL,
                title             TEXT NOT NULL,
                source_format     TEXT NOT NULL DEFAULT 'md',
                current_version   INTEGER NOT NULL DEFAULT 0,
                is_deleted        INTEGER NOT NULL DEFAULT 0,
                page_fingerprints TEXT NOT NULL DEFAULT '{}',
                active_toc        TEXT NOT NULL DEFAULT '[]',
                updated_at        TEXT NOT NULL,
                UNIQUE (collection_id, external_id)
            );

            CREATE TABLE IF NOT EXISTS doc_versions (
                version_id        TEXT PRIMARY KEY,
                lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version           INTEGER NOT NULL,
                committed_at      TEXT NOT NULL,
                valid_from        TEXT NOT NULL,
                valid_to          TEXT,
                page_fingerprints TEXT NOT NULL DEFAULT '{}',
                toc_tree          TEXT NOT NULL DEFAULT '[]',
                diff_summary      TEXT NOT NULL DEFAULT '{}',
                diff_events       TEXT NOT NULL DEFAULT '[]',
                source_markdown   TEXT,
                UNIQUE (lineage_id, version)
            );

            CREATE TABLE IF NOT EXISTS chunks_active (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                chunk_id        TEXT UNIQUE NOT NULL,
                collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                anchor_id       TEXT NOT NULL,
                version         INTEGER NOT NULL,
                generation      INTEGER NOT NULL DEFAULT 1,
                modality        TEXT NOT NULL,
                exact_hash      TEXT NOT NULL,
                perceptual_hash TEXT,
                section_path    TEXT NOT NULL DEFAULT '',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                hi_res_blob_uri TEXT,
                page_num        INTEGER,
                bbox            TEXT,
                valid_from      TEXT NOT NULL,
                valid_to        TEXT NOT NULL,
                tx_from         TEXT NOT NULL,
                tx_to           TEXT NOT NULL,
                embed_status    TEXT NOT NULL DEFAULT 'READY',
                ocr_model       TEXT NOT NULL DEFAULT '',
                ocr_confidence  REAL,
                needs_visual_verification INTEGER NOT NULL DEFAULT 0,
                embedding       BLOB
            );

            CREATE TABLE IF NOT EXISTS chunks_staged (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                chunk_id        TEXT UNIQUE NOT NULL,
                collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                anchor_id       TEXT NOT NULL,
                version         INTEGER NOT NULL,
                generation      INTEGER NOT NULL DEFAULT 1,
                modality        TEXT NOT NULL,
                exact_hash      TEXT NOT NULL,
                perceptual_hash TEXT,
                section_path    TEXT NOT NULL DEFAULT '',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                hi_res_blob_uri TEXT,
                page_num        INTEGER,
                bbox            TEXT,
                valid_from      TEXT NOT NULL,
                valid_to        TEXT NOT NULL,
                tx_from         TEXT NOT NULL,
                tx_to           TEXT NOT NULL,
                embed_status    TEXT NOT NULL DEFAULT 'READY',
                ocr_model       TEXT NOT NULL DEFAULT '',
                ocr_confidence  REAL,
                needs_visual_verification INTEGER NOT NULL DEFAULT 0,
                embedding       BLOB
            );

            CREATE TABLE IF NOT EXISTS chunks_history (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                chunk_id        TEXT UNIQUE NOT NULL,
                collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                anchor_id       TEXT NOT NULL,
                version         INTEGER NOT NULL,
                generation      INTEGER NOT NULL DEFAULT 1,
                modality        TEXT NOT NULL,
                exact_hash      TEXT NOT NULL,
                perceptual_hash TEXT,
                section_path    TEXT NOT NULL DEFAULT '',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                hi_res_blob_uri TEXT,
                page_num        INTEGER,
                bbox            TEXT,
                valid_from      TEXT NOT NULL,
                valid_to        TEXT NOT NULL,
                tx_from         TEXT NOT NULL,
                tx_to           TEXT NOT NULL,
                embed_status    TEXT NOT NULL DEFAULT 'READY',
                ocr_model       TEXT NOT NULL DEFAULT '',
                ocr_confidence  REAL,
                needs_visual_verification INTEGER NOT NULL DEFAULT 0,
                embedding       BLOB
            );

            CREATE TABLE IF NOT EXISTS chunk_lineage_edges (
                edge_id           TEXT PRIMARY KEY,
                collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version           INTEGER NOT NULL,
                parent_chunk_id   TEXT NOT NULL,
                child_chunk_id    TEXT NOT NULL,
                relation_type     TEXT NOT NULL,
                similarity        REAL NOT NULL,
                containment_score REAL,
                parent_section    TEXT NOT NULL DEFAULT '',
                child_section     TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS cross_ref_edges (
                edge_id             TEXT PRIMARY KEY,
                collection_id       TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id          TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version             INTEGER NOT NULL,
                source_chunk_id     TEXT NOT NULL,
                target_ref_text     TEXT NOT NULL,
                target_section_path TEXT NOT NULL DEFAULT '',
                ref_type            TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS toc_node_vectors (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version           INTEGER NOT NULL,
                section_path      TEXT NOT NULL,
                title             TEXT NOT NULL,
                level             INTEGER NOT NULL,
                structure_confidence REAL NOT NULL DEFAULT 1.0,
                keyphrases        TEXT NOT NULL DEFAULT '[]',
                anchor_embedding  BLOB,
                text_medoids      TEXT NOT NULL DEFAULT '[]',
                visual_medoids    TEXT NOT NULL DEFAULT '[]',
                UNIQUE (lineage_id, version, section_path)
            );

            CREATE TABLE IF NOT EXISTS blob_refs (
                blob_uri        TEXT PRIMARY KEY,
                sha256          TEXT UNIQUE NOT NULL,
                byte_size       INTEGER NOT NULL,
                ref_count       INTEGER NOT NULL DEFAULT 1,
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS system_settings (
                key             TEXT PRIMARY KEY,
                value_json      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_conversations (
                conversation_id TEXT PRIMARY KEY,
                collection_name TEXT NOT NULL DEFAULT 'default',
                tenant_id       TEXT NOT NULL DEFAULT 'default',
                owner_user_id   TEXT NOT NULL DEFAULT '',
                title           TEXT NOT NULL DEFAULT 'New Chat',
                model           TEXT NOT NULL DEFAULT '',
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                message_id       TEXT PRIMARY KEY,
                conversation_id  TEXT NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
                role             TEXT NOT NULL,
                content          TEXT NOT NULL DEFAULT '',
                thinking         TEXT NOT NULL DEFAULT '',
                tool_calls_json  TEXT NOT NULL DEFAULT '[]',
                attachments_json TEXT NOT NULL DEFAULT '[]',
                model            TEXT NOT NULL DEFAULT '',
                reasoning_effort TEXT NOT NULL DEFAULT 'medium',
                follow_ups_json  TEXT NOT NULL DEFAULT '[]',
                created_at       TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_chat_msg_conv ON chat_messages(conversation_id, created_at);

            CREATE TABLE IF NOT EXISTS conversation_shares (
                token           TEXT PRIMARY KEY,
                conversation_id TEXT UNIQUE NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
                tenant_id       TEXT NOT NULL DEFAULT 'default',
                scope           TEXT NOT NULL DEFAULT 'workspace',
                tenant_ids_json TEXT NOT NULL DEFAULT '[]',
                allow_clone     INTEGER NOT NULL DEFAULT 1,
                created_by      TEXT NOT NULL DEFAULT '',
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS api_keys (
                key_id      TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                key_hash    TEXT UNIQUE NOT NULL,
                prefix      TEXT NOT NULL,
                tenant_id   TEXT NOT NULL DEFAULT 'default',
                created_by  TEXT NOT NULL DEFAULT '',
                scopes_json TEXT NOT NULL DEFAULT '[]',
                last_used_at TEXT,
                created_at  TEXT NOT NULL,
                revoked_at  TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);

            CREATE TABLE IF NOT EXISTS usage_events (
                event_id       TEXT PRIMARY KEY,
                tenant_id      TEXT NOT NULL DEFAULT 'default',
                user_id        TEXT NOT NULL DEFAULT '',
                source         TEXT NOT NULL,
                provider       TEXT NOT NULL DEFAULT '',
                model          TEXT NOT NULL DEFAULT '',
                operation      TEXT NOT NULL DEFAULT '',
                prompt_tokens  INTEGER NOT NULL DEFAULT 0,
                output_tokens  INTEGER NOT NULL DEFAULT 0,
                total_tokens   INTEGER NOT NULL DEFAULT 0,
                estimated      INTEGER NOT NULL DEFAULT 1,
                ref_id         TEXT NOT NULL DEFAULT '',
                collection     TEXT NOT NULL DEFAULT '',
                metadata_json  TEXT NOT NULL DEFAULT '{}',
                created_at     TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_usage_tenant_time ON usage_events(tenant_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_user_time ON usage_events(user_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_source ON usage_events(source, created_at);

            CREATE TABLE IF NOT EXISTS doc_version_chunks (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version         INTEGER NOT NULL,
                chunk_id        TEXT NOT NULL,
                anchor_id       TEXT NOT NULL,
                modality        TEXT NOT NULL,
                exact_hash      TEXT NOT NULL,
                perceptual_hash TEXT,
                section_path    TEXT NOT NULL DEFAULT '',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                page_num        INTEGER,
                bbox            TEXT,
                ocr_model       TEXT NOT NULL DEFAULT '',
                ocr_confidence  REAL,
                needs_visual_verification INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_dvc_lin_ver ON doc_version_chunks(lineage_id, version);

            CREATE TABLE IF NOT EXISTS embedding_cache (
                cache_key         TEXT PRIMARY KEY,
                model_fingerprint TEXT NOT NULL,
                dimensions        INTEGER NOT NULL,
                embedding         BLOB NOT NULL,
                created_at        TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS blob_acl (
                blob_uri       TEXT NOT NULL,
                resource_kind  TEXT NOT NULL,
                resource_id    TEXT NOT NULL,
                tenant_id      TEXT NOT NULL DEFAULT 'default',
                owner_user_id  TEXT NOT NULL DEFAULT '',
                created_at     TEXT NOT NULL,
                PRIMARY KEY (blob_uri, resource_kind, resource_id)
            );
            CREATE INDEX IF NOT EXISTS idx_blob_acl_uri ON blob_acl(blob_uri);

            CREATE TABLE IF NOT EXISTS embedding_jobs (
                job_id          TEXT PRIMARY KEY,
                dedup_key       TEXT UNIQUE NOT NULL,
                job_kind        TEXT NOT NULL DEFAULT 'chunk',
                collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
                version         INTEGER NOT NULL,
                anchor_id       TEXT NOT NULL DEFAULT '',
                chunk_id        TEXT NOT NULL DEFAULT '',
                generation      INTEGER NOT NULL DEFAULT 1,
                exact_hash      TEXT NOT NULL DEFAULT '',
                embedding_spec  TEXT NOT NULL,
                modality        TEXT NOT NULL DEFAULT 'text',
                text_content    TEXT NOT NULL DEFAULT '',
                blob_uri        TEXT,
                cache_key       TEXT NOT NULL DEFAULT '',
                is_staged       INTEGER NOT NULL DEFAULT 0,
                status          TEXT NOT NULL DEFAULT 'PENDING',
                attempts        INTEGER NOT NULL DEFAULT 0,
                max_attempts    INTEGER NOT NULL DEFAULT 5,
                next_retry_at   TEXT NOT NULL,
                lease_token     TEXT,
                lease_until     TEXT,
                last_error      TEXT NOT NULL DEFAULT '',
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_embed_jobs_due
                ON embedding_jobs(embedding_spec, job_kind, status, next_retry_at);
            CREATE INDEX IF NOT EXISTS idx_embed_jobs_lineage_ver
                ON embedding_jobs(lineage_id, version, job_kind, status);

            CREATE INDEX IF NOT EXISTS idx_active_col_mod ON chunks_active(collection_id, modality, embed_status);
            CREATE INDEX IF NOT EXISTS idx_active_lin_hash ON chunks_active(lineage_id, exact_hash);
            CREATE INDEX IF NOT EXISTS idx_active_anchor ON chunks_active(collection_id, anchor_id);
            CREATE INDEX IF NOT EXISTS idx_staged_valid ON chunks_staged(collection_id, valid_from, valid_to);
            CREATE INDEX IF NOT EXISTS idx_hist_bi_time ON chunks_history(collection_id, valid_from, valid_to, tx_from, tx_to);
            CREATE INDEX IF NOT EXISTS idx_hist_anchor ON chunks_history(anchor_id, version);
            CREATE INDEX IF NOT EXISTS idx_edges_lin_ver ON chunk_lineage_edges(lineage_id, version);
            CREATE INDEX IF NOT EXISTS idx_xref_src ON cross_ref_edges(source_chunk_id);
            CREATE INDEX IF NOT EXISTS idx_toc_vec_col ON toc_node_vectors(collection_id, lineage_id, version);
            """
        )
        message_columns = await (await self._conn.execute("PRAGMA table_info(chat_messages)")).fetchall()
        if not any(column[1] == "follow_ups_json" for column in message_columns):
            await self._conn.execute("ALTER TABLE chat_messages ADD COLUMN follow_ups_json TEXT NOT NULL DEFAULT '[]'")
        # Non-destructive schema migration for existing SQLite databases
        job_columns = await (await self._conn.execute("PRAGMA table_info(embedding_jobs)")).fetchall()
        if not any(column[1] == "usage_user_id" for column in job_columns):
            await self._conn.execute(
                "ALTER TABLE embedding_jobs ADD COLUMN usage_user_id TEXT NOT NULL DEFAULT ''"
            )
        cols_cur = await self._conn.execute("PRAGMA table_info(doc_versions)")
        dv_cols = {r["name"] for r in await cols_cur.fetchall()}
        if "page_fingerprints" not in dv_cols:
            await self._conn.execute(
                "ALTER TABLE doc_versions ADD COLUMN page_fingerprints TEXT NOT NULL DEFAULT '{}'"
            )
        if "source_markdown" not in dv_cols:
            await self._conn.execute("ALTER TABLE doc_versions ADD COLUMN source_markdown TEXT")
        col_cols = {
            r["name"]
            for r in await (await self._conn.execute("PRAGMA table_info(collections)")).fetchall()
        }
        if "tenant_id" not in col_cols:
            await self._conn.execute(
                "ALTER TABLE collections ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'"
            )
        if "created_by" not in col_cols:
            await self._conn.execute(
                "ALTER TABLE collections ADD COLUMN created_by TEXT NOT NULL DEFAULT ''"
            )
        for column, ddl in (
            ("embedding_profile_id", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_provider", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_model", "TEXT NOT NULL DEFAULT ''"),
            ("rerank_profile_id", "TEXT NOT NULL DEFAULT ''"),
            ("requires_vision", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in col_cols:
                await self._conn.execute(
                    f"ALTER TABLE collections ADD COLUMN {column} {ddl}"
                )
        conv_cols = {
            r["name"]
            for r in await (
                await self._conn.execute("PRAGMA table_info(chat_conversations)")
            ).fetchall()
        }
        if "tenant_id" not in conv_cols:
            await self._conn.execute(
                "ALTER TABLE chat_conversations ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'"
            )
        if "owner_user_id" not in conv_cols:
            await self._conn.execute(
                "ALTER TABLE chat_conversations ADD COLUMN owner_user_id TEXT NOT NULL DEFAULT ''"
            )
        toc_cols = {
            r["name"]
            for r in await (
                await self._conn.execute("PRAGMA table_info(toc_node_vectors)")
            ).fetchall()
        }
        if "structure_confidence" not in toc_cols:
            await self._conn.execute(
                "ALTER TABLE toc_node_vectors ADD COLUMN structure_confidence REAL NOT NULL DEFAULT 1.0"
            )
        for ocr_table in (
            "chunks_active",
            "chunks_staged",
            "chunks_history",
            "doc_version_chunks",
        ):
            await self._ensure_ocr_columns(ocr_table)
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_conv_tenant_updated ON chat_conversations(tenant_id, updated_at DESC)"
        )
        await self._conn.commit()
        await self.conn.executescript(ingest_jobs_ddl(postgres=False))

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _ensure_ocr_columns(self, table: str) -> None:
        cols = {
            r["name"]
            for r in await (await self._conn.execute(f"PRAGMA table_info({table})")).fetchall()
        }
        if "ocr_model" not in cols:
            await self._conn.execute(
                f"ALTER TABLE {table} ADD COLUMN ocr_model TEXT NOT NULL DEFAULT ''"
            )
        if "ocr_confidence" not in cols:
            await self._conn.execute(f"ALTER TABLE {table} ADD COLUMN ocr_confidence REAL")
        if "needs_visual_verification" not in cols:
            await self._conn.execute(
                f"ALTER TABLE {table} ADD COLUMN needs_visual_verification INTEGER NOT NULL DEFAULT 0"
            )

    def _row_to_chunk(
        self,
        row: aiosqlite.Row,
        *,
        status: str,
        include_embedding: bool = False,
    ) -> ChunkRecord:
        bbox = BBox.model_validate_json(row["bbox"]) if row["bbox"] else None
        keys = row.keys()
        vf = _from_iso(row["valid_from"])
        assert vf is not None
        vt = _from_iso(row["valid_to"]) if "valid_to" in keys else None
        tf = _from_iso(row["tx_from"]) if "tx_from" in keys else vf
        tt = _from_iso(row["tx_to"]) if "tx_to" in keys else None
        return ChunkRecord(
            chunk_id=row["chunk_id"],
            collection_id=row["collection_id"],
            lineage_id=row["lineage_id"],
            anchor_id=row["anchor_id"],
            version=row["version"],
            generation=row["generation"] if "generation" in keys else 1,
            modality=row["modality"],
            exact_hash=row["exact_hash"],
            perceptual_hash=row["perceptual_hash"],
            section_path=row["section_path"] or "",
            text_content=row["text_content"] or "",
            blob_uri=row["blob_uri"],
            hi_res_blob_uri=row["hi_res_blob_uri"] if "hi_res_blob_uri" in keys else None,
            page_num=row["page_num"],
            bbox=bbox,
            valid_from=vf,
            valid_to=vt,
            tx_from=tf,
            tx_to=tt,
            status=status,  # type: ignore[arg-type]
            embed_status=row["embed_status"] if "embed_status" in keys else "READY",
            doc_title=row["doc_title"] if "doc_title" in keys else "",
            external_id=row["external_id"] if "external_id" in keys else "",
            embedding=_unpack_vec(row["embedding"]) if include_embedding else None,
            ocr_model=row["ocr_model"] if "ocr_model" in keys and row["ocr_model"] else "",
            ocr_confidence=(
                None if "ocr_confidence" not in keys or row["ocr_confidence"] is None
                else float(row["ocr_confidence"])
            ),
            needs_visual_verification=(
                bool(row["needs_visual_verification"])
                if "needs_visual_verification" in keys
                else False
            ),
        )

    async def _enrich_collection(self, row: aiosqlite.Row) -> CollectionInfo:
        cid = row["collection_id"]
        active_c = (
            await (
                await self.conn.execute(
                    "SELECT COUNT(*) AS c FROM chunks_active WHERE collection_id = ?", (cid,)
                )
            ).fetchone()
        )["c"]
        staged_c = (
            await (
                await self.conn.execute(
                    "SELECT COUNT(*) AS c FROM chunks_staged WHERE collection_id = ?", (cid,)
                )
            ).fetchone()
        )["c"]
        hist_c = (
            await (
                await self.conn.execute(
                    "SELECT COUNT(*) AS c FROM chunks_history WHERE collection_id = ?", (cid,)
                )
            ).fetchone()
        )["c"]
        doc_c = (
            await (
                await self.conn.execute(
                    "SELECT COUNT(*) AS c FROM doc_lineages WHERE collection_id = ? AND is_deleted = 0",
                    (cid,),
                )
            ).fetchone()
        )["c"]
        ver_cur = await self.conn.execute(
            """
            SELECT v.version, v.diff_summary
            FROM doc_versions v
            JOIN doc_lineages l ON v.lineage_id = l.lineage_id
            WHERE l.collection_id = ?
            """,
            (cid,),
        )
        avg_reuse, inc_commits, total_commits, reuse_scope = compute_collection_reuse_stats(
            (r["version"], r["diff_summary"]) for r in await ver_cur.fetchall()
        )
        created_at = _from_iso(row["created_at"])
        assert created_at is not None
        row_keys = row.keys()
        return CollectionInfo(
            collection_id=cid,
            name=row["name"],
            tenant_id=row["tenant_id"] if "tenant_id" in row_keys else "default",
            description=row["description"],
            created_by=row["created_by"] if "created_by" in row_keys else "",
            embed_provider=row["embed_provider"],
            embed_model=row["embed_model"],
            embedding_dim=row["embedding_dim"],
            embedding_profile_id=(
                row["embedding_profile_id"] if "embedding_profile_id" in row_keys else ""
            ),
            rerank_provider=row["rerank_provider"] if "rerank_provider" in row_keys else "",
            rerank_model=row["rerank_model"] if "rerank_model" in row_keys else "",
            rerank_profile_id=(
                row["rerank_profile_id"] if "rerank_profile_id" in row_keys else ""
            ),
            requires_vision=bool(row["requires_vision"]) if "requires_vision" in row_keys else False,
            has_vectors=(active_c + staged_c + hist_c) > 0,
            churn_deletes=row["churn_deletes"],
            active_chunks=active_c,
            staged_chunks=staged_c,
            history_chunks=hist_c,
            document_count=doc_c,
            avg_reuse_ratio=avg_reuse,
            incremental_commits=inc_commits,
            total_commits=total_commits,
            reuse_scope=reuse_scope,
            created_at=created_at,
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
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool = False,
    ) -> CollectionInfo:
        async with self._write_lock:
            existing = await self.get_collection(name)
            if existing:
                return existing
            cid = str(uuid.uuid4())
            now = _to_iso(datetime.now(UTC))
            await self.conn.execute(
                """
                INSERT INTO collections (
                    collection_id, name, tenant_id, description, created_by, embed_provider, embed_model,
                    embedding_dim, embedding_profile_id, rerank_provider, rerank_model,
                    rerank_profile_id, requires_vision, churn_deletes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    cid,
                    name,
                    tenant_id,
                    description,
                    created_by,
                    embed_provider,
                    embed_model,
                    embedding_dim,
                    embedding_profile_id,
                    rerank_provider,
                    rerank_model,
                    rerank_profile_id,
                    1 if requires_vision else 0,
                    now,
                ),
            )
            await self.conn.commit()
        col = await self.get_collection(name)
        assert col is not None
        return col

    async def update_collection_tenant(self, name: str, tenant_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE collections SET tenant_id = ? WHERE name = ?",
                (tenant_id, name),
            )
            await self.conn.commit()

    async def update_collection_profile(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> CollectionInfo | None:
        async with self._write_lock:
            current = await self.get_collection(name)
            if current is None:
                return None
            target = new_name or name
            if target != name:
                clash = await self.get_collection(target)
                if clash is not None:
                    raise ValueError(f"Collection name '{target}' is already in use.")
            await self.conn.execute(
                "UPDATE collections SET name = ?, description = ? WHERE name = ?",
                (target, current.description if description is None else description, name),
            )
            if target != name:
                await self.conn.execute(
                    "UPDATE chat_conversations SET collection_name = ? WHERE collection_name = ?",
                    (target, name),
                )
            await self.conn.commit()
        return await self.get_collection(target)

    async def get_collection(self, name: str) -> CollectionInfo | None:
        cur = await self.conn.execute("SELECT * FROM collections WHERE name = ?", (name,))
        row = await cur.fetchone()
        return await self._enrich_collection(row) if row else None

    async def get_collection_by_id(self, collection_id: str) -> CollectionInfo | None:
        cur = await self.conn.execute("SELECT * FROM collections WHERE collection_id = ?", (collection_id,))
        row = await cur.fetchone()
        return await self._enrich_collection(row) if row else None

    async def list_collections(self) -> list[CollectionInfo]:
        cur = await self.conn.execute("SELECT * FROM collections ORDER BY created_at DESC")
        return [await self._enrich_collection(r) for r in await cur.fetchall()]

    async def delete_collection(self, name: str) -> list[str]:
        async with self._write_lock:
            col = await self.get_collection(name)
            if not col:
                return []
            cur = await self.conn.execute(
                """
                SELECT blob_uri FROM chunks_active WHERE collection_id = ? AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_staged WHERE collection_id = ? AND blob_uri IS NOT NULL
                UNION ALL
                SELECT blob_uri FROM chunks_history WHERE collection_id = ? AND blob_uri IS NOT NULL
                """,
                (col.collection_id, col.collection_id, col.collection_id),
            )
            blobs = [r["blob_uri"] for r in await cur.fetchall()]
            await self.conn.execute(
                "DELETE FROM blob_acl WHERE (resource_kind = 'doc_chunk' AND resource_id = ?) "
                "OR (resource_kind = 'editor_image' AND resource_id LIKE ?)",
                (str(col.collection_id), f"{col.collection_id}:%"),
            )
            await self.conn.execute("DELETE FROM collections WHERE collection_id = ?", (col.collection_id,))
            purged = await self._decrement_blobs(blobs)
            await self.conn.commit()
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
        async with self._write_lock:
            await self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur = await self.conn.execute(
                    """
                    SELECT blob_uri, hi_res_blob_uri FROM chunks_active WHERE collection_id = ?
                    UNION ALL
                    SELECT blob_uri, hi_res_blob_uri FROM chunks_staged WHERE collection_id = ?
                    UNION ALL
                    SELECT blob_uri, hi_res_blob_uri FROM chunks_history WHERE collection_id = ?
                    """,
                    (collection_id, collection_id, collection_id),
                )
                blobs = [uri for row in await cur.fetchall() for uri in row if uri]
                await self.conn.execute(
                    "DELETE FROM doc_lineages WHERE collection_id = ?", (collection_id,)
                )
                await self.conn.execute("DELETE FROM ingest_jobs WHERE collection_id = ?", (collection_id,))
                await self.conn.execute(
                    "UPDATE collections SET churn_deletes = 0, embed_provider = ?, "
                    "embed_model = ?, embedding_dim = ?, embedding_profile_id = ?, "
                    "rerank_provider = ?, rerank_model = ?, rerank_profile_id = ?"
                    + (", requires_vision = ?" if requires_vision is not None else "")
                    + " WHERE collection_id = ?",
                    (
                        embed_provider,
                        embed_model,
                        embedding_dim,
                        embedding_profile_id,
                        rerank_provider,
                        rerank_model,
                        rerank_profile_id,
                        *([1 if requires_vision else 0] if requires_vision is not None else []),
                        collection_id,
                    ),
                )
                await self.conn.execute(
                    "DELETE FROM blob_acl WHERE resource_kind = 'doc_chunk' AND resource_id = ?",
                    (collection_id,),
                )
                purged = await self._decrement_blobs(blobs)
                await self.conn.commit()
                return purged
            except BaseException:
                await asyncio.shield(self.conn.rollback())
                raise

    async def _decrement_blobs(self, blob_uris: list[str]) -> list[str]:
        purged: list[str] = []
        counts: dict[str, int] = {}
        for uri in blob_uris:
            if uri:
                counts[uri] = counts.get(uri, 0) + 1
        for uri, cnt in counts.items():
            await self.conn.execute(
                "UPDATE blob_refs SET ref_count = ref_count - ? WHERE blob_uri = ?",
                (cnt, uri),
            )
            row = await (
                await self.conn.execute("SELECT ref_count FROM blob_refs WHERE blob_uri = ?", (uri,))
            ).fetchone()
            if row and row["ref_count"] <= 0:
                await self.conn.execute("DELETE FROM blob_refs WHERE blob_uri = ?", (uri,))
                purged.append(uri)
        return purged

    async def _row_to_lineage(self, row: aiosqlite.Row) -> DocLineage:
        lid = row["lineage_id"]
        mcur = await self.conn.execute(
            "SELECT modality, COUNT(*) AS c FROM chunks_active WHERE lineage_id = ? GROUP BY modality",
            (lid,),
        )
        mod_counts = {r["modality"]: r["c"] for r in await mcur.fetchall()}
        scur = await self.conn.execute(
            "SELECT COUNT(*) AS c FROM chunks_staged WHERE lineage_id = ?", (lid,)
        )
        staged_c = int((await scur.fetchone())["c"])
        toc_raw = json.loads(row["active_toc"] or "[]")
        upd = _from_iso(row["updated_at"])
        assert upd is not None
        return DocLineage(
            lineage_id=lid,
            collection_id=row["collection_id"],
            external_id=row["external_id"],
            title=row["title"],
            source_format=row["source_format"],
            current_version=row["current_version"],
            is_deleted=bool(row["is_deleted"]),
            page_fingerprints=json.loads(row["page_fingerprints"] or "{}"),
            active_toc=[TocNode.model_validate(n) for n in toc_raw],
            active_text_chunks=mod_counts.get("text", 0),
            active_visual_chunks=mod_counts.get("visual_region", 0),
            staged_chunks=staged_c,
            updated_at=upd,
        )

    async def get_lineage_by_external_id(
        self, collection_id: str, external_id: str
    ) -> DocLineage | None:
        cur = await self.conn.execute(
            "SELECT * FROM doc_lineages WHERE collection_id = ? AND external_id = ?",
            (collection_id, external_id),
        )
        row = await cur.fetchone()
        return await self._row_to_lineage(row) if row else None

    async def get_lineage(self, lineage_id: str) -> DocLineage | None:
        cur = await self.conn.execute(
            "SELECT * FROM doc_lineages WHERE lineage_id = ?", (lineage_id,)
        )
        row = await cur.fetchone()
        return await self._row_to_lineage(row) if row else None

    async def list_lineages(
        self, collection_id: str, include_deleted: bool = True
    ) -> list[DocLineage]:
        sql = "SELECT * FROM doc_lineages WHERE collection_id = ?"
        if not include_deleted:
            sql += " AND is_deleted = 0"
        sql += " ORDER BY updated_at DESC"
        cur = await self.conn.execute(sql, (collection_id,))
        return [await self._row_to_lineage(r) for r in await cur.fetchall()]

    async def get_active_chunks_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        cur = await self.conn.execute(
            """
            SELECT c.*, l.title AS doc_title, l.external_id AS external_id
            FROM chunks_active c
            JOIN doc_lineages l ON c.lineage_id = l.lineage_id
            WHERE c.lineage_id = ?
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
        for table, status in [
            ("chunks_active", "CURRENT"),
            ("chunks_staged", "STAGED"),
            ("chunks_history", "SUPERSEDED"),
        ]:
            cur = await self.conn.execute(
                f"""
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                FROM {table} c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.lineage_id = ? AND c.tx_to = ?
                ORDER BY c.valid_from ASC, c.page_num ASC, c.id ASC
                """,
                (lineage_id, _INF_ISO),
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

        cur = await self.conn.execute(
            """
            SELECT * FROM doc_version_chunks
            WHERE lineage_id = ? AND version = ?
            ORDER BY page_num ASC, id ASC
            """,
            (lineage_id, version),
        )
        snap_rows = await cur.fetchall()
        if snap_rows:
            return [
                ChunkRecord(
                    chunk_id=r["chunk_id"],
                    collection_id=collection_id,
                    lineage_id=lineage_id,
                    anchor_id=r["anchor_id"],
                    version=version,
                    generation=version,
                    modality=r["modality"],
                    exact_hash=r["exact_hash"],
                    perceptual_hash=r["perceptual_hash"],
                    section_path=r["section_path"] or "",
                    text_content=r["text_content"] or "",
                    blob_uri=r["blob_uri"],
                    page_num=r["page_num"],
                    bbox=BBox.model_validate_json(r["bbox"]) if r["bbox"] else None,
                    valid_from=ver.valid_from or ver.committed_at,
                    valid_to=ver.valid_to,
                    tx_from=ver.committed_at,
                    status="CURRENT" if (lin and version == lin.current_version) else "SUPERSEDED",
                    doc_title=doc_title,
                    external_id=external_id,
                    **_ocr_kwargs(r),
                )
                for r in snap_rows
            ]

        # If this version genuinely had 0 units (e.g. empty document v2), return [] instead of falling back!
        if ver.diff_summary.total_new_units == 0:
            return []

        # Legacy fallback for databases populated before doc_version_chunks existed
        ts_tx = _to_iso(ver.committed_at)
        out: list[ChunkRecord] = []
        for table, status in [
            ("chunks_active", "CURRENT"),
            ("chunks_staged", "STAGED"),
            ("chunks_history", "SUPERSEDED"),
        ]:
            cur = await self.conn.execute(
                f"""
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                FROM {table} c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.lineage_id = ? AND c.tx_from <= ? AND c.tx_to > ?
                """,
                (lineage_id, ts_tx, ts_tx),
            )
            out.extend(self._row_to_chunk(r, status=status) for r in await cur.fetchall())
        out.sort(key=lambda c: (c.page_num or 0, c.section_path, c.chunk_id))
        return out

    async def _row_to_version(self, row: aiosqlite.Row) -> DocVersion:
        edges = await self.list_lineage_edges(row["lineage_id"], row["version"])
        committed = _from_iso(row["committed_at"])
        assert committed is not None
        return DocVersion(
            version_id=row["version_id"],
            lineage_id=row["lineage_id"],
            version=row["version"],
            committed_at=committed,
            valid_from=_from_iso(row["valid_from"]),
            valid_to=_from_iso(row["valid_to"]),
            toc_tree=[TocNode.model_validate(n) for n in json.loads(row["toc_tree"] or "[]")],
            diff_summary=DiffSummary.model_validate(json.loads(row["diff_summary"] or "{}")),
            diff_events=[DiffEvent.model_validate(e) for e in json.loads(row["diff_events"] or "[]")],
            lineage_edges=edges,
        )

    async def get_version(self, lineage_id: str, version: int) -> DocVersion | None:
        cur = await self.conn.execute(
            "SELECT version_id, lineage_id, version, committed_at, valid_from, valid_to, "
                "page_fingerprints, toc_tree, diff_summary, diff_events FROM doc_versions WHERE lineage_id = ? AND version = ?",
            (lineage_id, version),
        )
        row = await cur.fetchone()
        return await self._row_to_version(row) if row else None

    async def get_version_markdown(self, lineage_id: str, version: int) -> str | None:
        cursor = await self.conn.execute(
            "SELECT source_markdown FROM doc_versions WHERE lineage_id = ? AND version = ?",
            (lineage_id, version),
        )
        row = await cursor.fetchone()
        return row["source_markdown"] if row else None

    async def list_versions(self, lineage_id: str) -> list[DocVersion]:
        cur = await self.conn.execute(
            "SELECT version_id, lineage_id, version, committed_at, valid_from, valid_to, "
                "page_fingerprints, toc_tree, diff_summary, diff_events FROM doc_versions WHERE lineage_id = ? ORDER BY version DESC",
            (lineage_id,),
        )
        return [await self._row_to_version(r) for r in await cur.fetchall()]

    async def list_lineage_edges(
        self,
        lineage_id: str,
        version: int | None = None,
        *,
        from_version_exclusive: int | None = None,
        to_version_inclusive: int | None = None,
    ) -> list[LineageEdge]:
        if from_version_exclusive is not None and to_version_inclusive is not None:
            cur = await self.conn.execute(
                """
                SELECT * FROM chunk_lineage_edges
                WHERE lineage_id = ? AND version > ? AND version <= ?
                ORDER BY version ASC
                """,
                (lineage_id, from_version_exclusive, to_version_inclusive),
            )
        elif version is not None:
            cur = await self.conn.execute(
                "SELECT * FROM chunk_lineage_edges WHERE lineage_id = ? AND version = ?",
                (lineage_id, version),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM chunk_lineage_edges WHERE lineage_id = ? ORDER BY version DESC",
                (lineage_id,),
            )
        return [
            LineageEdge(
                edge_id=r["edge_id"],
                parent_chunk_id=r["parent_chunk_id"],
                child_chunk_id=r["child_chunk_id"],
                relation_type=r["relation_type"],
                similarity=float(r["similarity"]),
                containment_score=float(r["containment_score"])
                if r["containment_score"] is not None
                else None,
                parent_section=r["parent_section"],
                child_section=r["child_section"],
            )
            for r in await cur.fetchall()
        ]

    async def get_cached_embeddings(self, cache_keys: list[str]) -> dict[str, list[float]]:
        if not cache_keys:
            return {}
        unique_keys = list(dict.fromkeys(cache_keys))
        placeholders = ",".join("?" for _ in unique_keys)
        cur = await self.conn.execute(
            f"SELECT cache_key, embedding FROM embedding_cache WHERE cache_key IN ({placeholders})",
            unique_keys,
        )
        out: dict[str, list[float]] = {}
        for r in await cur.fetchall():
            vec = _unpack_vec(r["embedding"])
            if vec is not None:
                out[r["cache_key"]] = vec
        return out

    async def put_cached_embeddings(
        self,
        entries: list[tuple[str, str, int, list[float]]],
    ) -> None:
        if not entries:
            return
        now = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            for key, model_fp, dim, vec in entries:
                await self.conn.execute(
                    """
                    INSERT INTO embedding_cache (cache_key, model_fingerprint, dimensions, embedding, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO NOTHING
                    """,
                    (key, model_fp, dim, _pack_vec(vec), now),
                )
            await self.conn.commit()

    async def get_cross_refs_for_chunks(
        self, chunk_ids: list[str]
    ) -> dict[str, list[CrossRefEdge]]:
        if not chunk_ids:
            return {}
        placeholders = ",".join("?" for _ in chunk_ids)
        cur = await self.conn.execute(
            f"SELECT * FROM cross_ref_edges WHERE source_chunk_id IN ({placeholders})",
            chunk_ids,
        )
        out: dict[str, list[CrossRefEdge]] = {}
        for r in await cur.fetchall():
            edge = CrossRefEdge(
                source_chunk_id=r["source_chunk_id"],
                target_ref_text=r["target_ref_text"],
                target_section_path=r["target_section_path"],
                ref_type=r["ref_type"],
            )
            out.setdefault(edge.source_chunk_id, []).append(edge)
        return out

    async def get_recent_commits(
        self, collection_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT v.version_id, v.lineage_id, v.version, v.committed_at, v.valid_from, v.diff_summary,
                   l.external_id, l.title, l.source_format
            FROM doc_versions v
            JOIN doc_lineages l ON v.lineage_id = l.lineage_id
            WHERE l.collection_id = ?
            ORDER BY v.committed_at DESC
            LIMIT ?
            """,
            (collection_id, limit),
        )
        return [
            {
                "version_id": r["version_id"],
                "lineage_id": r["lineage_id"],
                "external_id": r["external_id"],
                "title": r["title"],
                "source_format": r["source_format"],
                "version": r["version"],
                "committed_at": r["committed_at"],
                "valid_from": r["valid_from"],
                "diff_summary": json.loads(r["diff_summary"] or "{}"),
            }
            for r in await cur.fetchall()
        ]

    async def _insert_chunk_row(
        self,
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
        valid_from_iso: str,
        valid_to_iso: str,
        tx_from_iso: str,
        tx_to_iso: str,
        embed_status: str,
        embedding_blob: bytes | None,
        ocr_model: str = "",
        ocr_confidence: float | None = None,
        needs_visual_verification: bool = False,
    ) -> None:
        await self.conn.execute(
            f"""
            INSERT INTO {table} (
                chunk_id, collection_id, lineage_id, anchor_id, version, generation, modality,
                exact_hash, perceptual_hash, section_path, text_content,
                blob_uri, hi_res_blob_uri, page_num, bbox,
                valid_from, valid_to, tx_from, tx_to, embed_status, embedding,
                ocr_model, ocr_confidence, needs_visual_verification
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                valid_from_iso,
                valid_to_iso,
                tx_from_iso,
                tx_to_iso,
                embed_status,
                embedding_blob,
                ocr_model or "",
                ocr_confidence,
                1 if needs_visual_verification else 0,
            ),
        )

    async def _apply_interval_subtraction(
        self,
        *,
        collection_id: str,
        chunk_ids: list[str],
        cut_vf: datetime,
        cut_vt: datetime | None,
        tx_now: datetime,
    ) -> int:
        """True Bi-Temporal closure: for each overlapping live (`tx_to = INF`) row in `chunk_ids`:
        1. Close ONLY `tx_to = tx_now` in `chunks_history` (preserving original `[valid_from, valid_to)`!).
        2. Emit non-empty residuals `old - intersection(old, [cut_vf, cut_vt))` with `tx = [tx_now, INF)`
           routed to active / staged / history by `tx_now`, reusing the exact embedding blob.
        Disjoint rows are left completely untouched.
        """
        if not chunk_ids:
            return 0
        ts_tx = _to_iso(tx_now)
        placeholders = ",".join("?" for _ in chunk_ids)
        active_removed = 0

        for src_table in ("chunks_active", "chunks_staged", "chunks_history"):
            cur = await self.conn.execute(
                f"SELECT * FROM {src_table} WHERE chunk_id IN ({placeholders}) AND tx_to = ?",
                [*chunk_ids, _INF_ISO],
            )
            rows = await cur.fetchall()
            for r in rows:
                old_vf = _from_iso(r["valid_from"])
                assert old_vf is not None
                old_vt = _from_iso(r["valid_to"])
                residuals = subtract_valid(old_vf, old_vt, cut_vf, cut_vt)
                if residuals is None:
                    continue  # Disjoint: do not touch!

                if src_table == "chunks_history":
                    await self.conn.execute(
                        "UPDATE chunks_history SET tx_to = ? WHERE chunk_id = ?",
                        (ts_tx, r["chunk_id"]),
                    )
                else:
                    # Archive original fact untouched on valid axis, closed ONLY on tx axis
                    await self._insert_chunk_row(
                        "chunks_history",
                        chunk_id=r["chunk_id"],
                        collection_id=r["collection_id"],
                        lineage_id=r["lineage_id"],
                        anchor_id=r["anchor_id"],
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
                        bbox_json=r["bbox"],
                        valid_from_iso=r["valid_from"],
                        valid_to_iso=r["valid_to"],
                        tx_from_iso=r["tx_from"],
                        tx_to_iso=ts_tx,
                        embed_status=r["embed_status"],
                        embedding_blob=r["embedding"],
                        **_ocr_kwargs(r),
                    )
                    await self.conn.execute(
                        f"DELETE FROM {src_table} WHERE chunk_id = ?", (r["chunk_id"],)
                    )
                    if src_table == "chunks_active":
                        active_removed += 1

                # Emit non-empty left/right residuals on new Tx axis [tx_now, INF)
                for res_vf, res_vt in residuals:
                    dest_table = partition_for_valid(res_vf, res_vt, tx_now)
                    await self._insert_chunk_row(
                        dest_table,
                        chunk_id=str(uuid.uuid4()),
                        collection_id=r["collection_id"],
                        lineage_id=r["lineage_id"],
                        anchor_id=r["anchor_id"],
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
                        bbox_json=r["bbox"],
                        valid_from_iso=_to_iso(res_vf),
                        valid_to_iso=_to_iso(res_vt),
                        tx_from_iso=ts_tx,
                        tx_to_iso=_INF_ISO,
                        embed_status=r["embed_status"],
                        embedding_blob=r["embedding"],
                        **_ocr_kwargs(r),
                    )
                    for b_uri in (r["blob_uri"], r["hi_res_blob_uri"]):
                        if b_uri:
                            await self.conn.execute(
                                "UPDATE blob_refs SET ref_count = ref_count + 1 WHERE blob_uri = ?",
                                (b_uri,),
                            )

        if active_removed > 0:
            await self.conn.execute(
                "UPDATE collections SET churn_deletes = churn_deletes + ? WHERE collection_id = ?",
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
        embedding_jobs: list[dict[str, Any]] | None = None,
        toc_backfill_spec: dict[str, Any] | None = None,
        source_markdown: str | None = None,
        ingest_commit: IngestCommit | None = None,
    ) -> tuple[DocLineage, int]:
        _ = is_staged
        toc_json = json.dumps([n.model_dump() for n in toc_tree], ensure_ascii=False)
        fps_json = json.dumps(page_fingerprints, ensure_ascii=False)

        async with self._write_lock:
            try:
                if ingest_commit is not None:
                    await self.conn.execute("BEGIN IMMEDIATE")
                cur = await self.conn.execute(
                    "SELECT * FROM doc_lineages WHERE collection_id = ? AND external_id = ?",
                    (collection_id, external_id),
                )
                existing = await cur.fetchone()
                actual_base = int(existing["current_version"]) if existing else 0
                if expected_base_version is not None and actual_base != expected_base_version:
                    raise ConcurrencyConflictError(
                        f"Optimistic concurrency conflict on '{external_id}': "
                        f"expected base v{expected_base_version}, found v{actual_base}."
                    )

                # Authoritative monotonic commit timestamp stamped INSIDE the write lock
                # (prevents slow upserts from backdating tx_from into the past!)
                tx_now = max(datetime.now(UTC), ensure_utc(committed_at))
                if existing and existing["updated_at"]:
                    prev_upd = _from_iso(existing["updated_at"])
                    if prev_upd is not None and tx_now <= prev_upd:
                        tx_now = prev_upd + timedelta(microseconds=1)

                eff_vf = tx_now if use_commit_time_as_valid_from else ensure_utc(valid_from)
                eff_vt = ensure_utc(valid_to) if valid_to is not None else None
                if eff_vt is not None and eff_vt <= eff_vf:
                    eff_vf = ensure_utc(valid_from)

                ts_tx = _to_iso(tx_now)
                ts_vf = _to_iso(eff_vf)
                ts_vt = _to_iso(eff_vt)

                covers_now = partition_for_valid(eff_vf, eff_vt, tx_now) == "chunks_active"

                if existing:
                    lineage_id = existing["lineage_id"]
                    new_ver = actual_base + 1
                    if covers_now:
                        await self.conn.execute(
                            """
                            UPDATE doc_lineages
                            SET title = ?, source_format = ?, current_version = ?, is_deleted = 0,
                                page_fingerprints = ?, active_toc = ?, updated_at = ?
                            WHERE lineage_id = ?
                            """,
                            (title, source_format, new_ver, fps_json, toc_json, ts_tx, lineage_id),
                        )
                    else:
                        await self.conn.execute(
                            """
                            UPDATE doc_lineages
                            SET title = ?, current_version = ?, updated_at = ?
                            WHERE lineage_id = ?
                            """,
                            (title, new_ver, ts_tx, lineage_id),
                        )
                else:
                    lineage_id = str(uuid.uuid4())
                    new_ver = 1
                    await self.conn.execute(
                        """
                        INSERT INTO doc_lineages (
                            lineage_id, collection_id, external_id, title, source_format,
                            current_version, is_deleted, page_fingerprints, active_toc, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                        """,
                        (
                            lineage_id,
                            collection_id,
                            external_id,
                            title,
                            source_format,
                            fps_json,
                            toc_json,
                            ts_tx,
                        ),
                    )

                # Register CAS blob refs
                for uri, sha, size in new_blobs:
                    await self.conn.execute(
                        """
                        INSERT INTO blob_refs (blob_uri, sha256, byte_size, ref_count, created_at)
                        VALUES (?, ?, ?, 1, ?)
                        ON CONFLICT(blob_uri) DO UPDATE SET ref_count = ref_count + 1
                        """,
                        (uri, sha, size, ts_tx),
                    )

                # 1. Exact Bi-Temporal interval subtraction for expired / superseded / shifted facts
                await self._apply_interval_subtraction(
                    collection_id=collection_id,
                    chunk_ids=expired_chunk_ids,
                    cut_vf=eff_vf,
                    cut_vt=eff_vt,
                    tx_now=tx_now,
                )

                # Legacy shifted_updates (only if caller explicitly passed in-place metadata shifts)
                for upd in shifted_updates:
                    bbox_json = upd["bbox"].model_dump_json() if upd.get("bbox") else None
                    await self.conn.execute(
                        "UPDATE chunks_active SET page_num = ?, section_path = ?, bbox = ? WHERE chunk_id = ?",
                        (upd.get("page_num"), upd.get("section_path", ""), bbox_json, upd["chunk_id"]),
                    )

                # 2. Route & insert new facts into active / staged / history by [valid_from, valid_to) vs tx_now
                for ch in inserted_chunks:
                    ch_vf = eff_vf if use_commit_time_as_valid_from else ensure_utc(ch.valid_from)
                    ch_vt = eff_vt if use_commit_time_as_valid_from else (ensure_utc(ch.valid_to) if ch.valid_to is not None else None)
                    dest_tbl = partition_for_valid(ch_vf, ch_vt, tx_now)
                    await self._insert_chunk_row(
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
                        valid_from_iso=_to_iso(ch_vf),
                        valid_to_iso=_to_iso(ch_vt),
                        tx_from_iso=ts_tx,
                        tx_to_iso=_INF_ISO,
                        embed_status=ch.embed_status,
                        embedding_blob=_pack_vec(ch.embedding),
                        ocr_model=ch.ocr_model,
                        ocr_confidence=ch.ocr_confidence,
                        needs_visual_verification=ch.needs_visual_verification,
                    )

                # 3. Immutable per-version member snapshot (`doc_version_chunks`)
                if version_snapshot_chunks:
                    for snap in version_snapshot_chunks:
                        await self.conn.execute(
                            """
                            INSERT INTO doc_version_chunks (
                                lineage_id, version, chunk_id, anchor_id, modality,
                                exact_hash, perceptual_hash, section_path, text_content,
                                blob_uri, page_num, bbox,
                                ocr_model, ocr_confidence, needs_visual_verification
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                                1 if snap.needs_visual_verification else 0,
                            ),
                        )

                # 4. Evolution DAG edges
                for edge in lineage_edges:
                    await self.conn.execute(
                        """
                        INSERT INTO chunk_lineage_edges (
                            edge_id, collection_id, lineage_id, version,
                            parent_chunk_id, child_chunk_id, relation_type,
                            similarity, containment_score, parent_section, child_section
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

                # 5. Cross-Reference & Amendment Edges
                for xref in cross_refs:
                    await self.conn.execute(
                        """
                        INSERT INTO cross_ref_edges (
                            edge_id, collection_id, lineage_id, version,
                            source_chunk_id, target_ref_text, target_section_path, ref_type
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            collection_id,
                            lineage_id,
                            new_ver,
                            xref.source_chunk_id,
                            xref.target_ref_text,
                            xref.target_section_path,
                            xref.ref_type,
                        ),
                    )

                # 6. Multi-Prototype TOC Node Vectors
                for tv in toc_vectors:
                    await self.conn.execute(
                        """
                        INSERT INTO toc_node_vectors (
                            collection_id, lineage_id, version, section_path, title, level,
                            structure_confidence, keyphrases, anchor_embedding, text_medoids, visual_medoids
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(lineage_id, version, section_path) DO UPDATE SET
                            structure_confidence = excluded.structure_confidence,
                            keyphrases = excluded.keyphrases,
                            anchor_embedding = excluded.anchor_embedding,
                            text_medoids = excluded.text_medoids,
                            visual_medoids = excluded.visual_medoids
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
                            _pack_vec(tv.anchor_embedding),
                            json.dumps(tv.text_medoids),
                            json.dumps(tv.visual_medoids),
                        ),
                    )

                # 7. Immutable version audit snapshot (including page_fingerprints for staged activation sync!)
                await self.conn.execute(
                    """
                    INSERT INTO doc_versions (
                        version_id, lineage_id, version, committed_at, valid_from, valid_to,
                        page_fingerprints, toc_tree, diff_summary, diff_events, source_markdown
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        lineage_id,
                        new_ver,
                        ts_tx,
                        ts_vf,
                        ts_vt if eff_vt is not None else None,
                        fps_json,
                        toc_json,
                        diff_summary.model_dump_json(),
                        json.dumps([e.model_dump() for e in diff_events], ensure_ascii=False),
                        source_markdown,
                    ),
                )

                # 8. Record document blob ACLs in same transaction
                if new_blobs:
                    col_row = await (
                        await self.conn.execute(
                            "SELECT tenant_id FROM collections WHERE collection_id = ?",
                            (collection_id,),
                        )
                    ).fetchone()
                    col_tid = col_row["tenant_id"] if col_row else "default"
                    for b_uri, _, _ in new_blobs:
                        await self.conn.execute(
                            "DELETE FROM blob_acl WHERE blob_uri = ? AND resource_kind = 'editor_image' "
                            "AND tenant_id = ? AND resource_id = ? || ':' || owner_user_id",
                            (b_uri, col_tid, collection_id),
                        )
                        await self.conn.execute(
                            """
                            INSERT OR IGNORE INTO blob_acl (
                                blob_uri, resource_kind, resource_id, tenant_id, owner_user_id, created_at
                            ) VALUES (?, 'doc_chunk', ?, ?, '', ?)
                            """,
                            (b_uri, collection_id, col_tid, ts_tx),
                        )

                # 9. Atomically enqueue persistent async embedding jobs + optional TOC backfill job
                if embedding_jobs:
                    for job in embedding_jobs:
                        dedup_key = (
                            f"chunk:{collection_id}:{lineage_id}:{job['anchor_id']}:"
                            f"{job['generation']}:{job['exact_hash']}:{job['embedding_spec']}"
                        )
                        await self.conn.execute(
                            """
                            INSERT INTO embedding_jobs (
                                job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                                anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                                modality, text_content, blob_uri, cache_key, is_staged,
                                status, attempts, max_attempts, next_retry_at,
                                lease_token, lease_until, last_error, created_at, updated_at, usage_user_id
                            ) VALUES (?, ?, 'chunk', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, NULL, NULL, '', ?, ?, ?)
                            ON CONFLICT(dedup_key) DO NOTHING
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
                                1 if job.get("is_staged") else 0,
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
                    await self.conn.execute(
                        """
                        INSERT INTO embedding_jobs (
                            job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                            anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                            modality, text_content, blob_uri, cache_key, is_staged,
                            status, attempts, max_attempts, next_retry_at,
                            lease_token, lease_until, last_error, created_at, updated_at, usage_user_id
                        ) VALUES (?, ?, 'toc', ?, ?, ?, '', '', ?, '', ?, 'text', ?, NULL, '', 0, 'PENDING', 0, ?, ?, NULL, NULL, '', ?, ?, ?)
                        ON CONFLICT(dedup_key) DO NOTHING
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
                    await self.ingest_jobs.record_ingest_commit(self.conn, ingest_commit, lineage_id, new_ver)

                await self.conn.commit()
            except BaseException:
                await asyncio.shield(self.conn.rollback())
                raise

        lineage = await self.get_lineage(lineage_id)
        assert lineage is not None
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
        """Cross-partition Compare-And-Swap write: updates matching live fact AND any split residuals."""
        _ = is_staged
        packed = _pack_vec(embedding)
        updated = 0
        async with self._write_lock:
            for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                if anchor_id:
                    cur = await self.conn.execute(
                        f"""
                        UPDATE {tbl}
                        SET embedding = ?, embed_status = 'READY'
                        WHERE (chunk_id = ? OR anchor_id = ?)
                          AND generation = ? AND exact_hash = ? AND tx_to = ?
                        """,
                        (packed, chunk_id, anchor_id, generation, exact_hash, _INF_ISO),
                    )
                else:
                    cur = await self.conn.execute(
                        f"""
                        UPDATE {tbl}
                        SET embedding = ?, embed_status = 'READY'
                        WHERE chunk_id = ? AND generation = ? AND exact_hash = ? AND tx_to = ?
                        """,
                        (packed, chunk_id, generation, exact_hash, _INF_ISO),
                    )
                updated += cur.rowcount
            await self.conn.commit()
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
        ts_now = _to_iso(as_of_valid or datetime.now(UTC))
        unique_ids = list(dict.fromkeys(chunk_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        cur = await self.conn.execute(
            f"""
            SELECT c.chunk_id
            FROM chunks_active c
            JOIN doc_lineages l ON c.lineage_id = l.lineage_id
            WHERE c.collection_id = ?
              AND l.is_deleted = 0
              AND c.tx_to = ?
              AND c.valid_from <= ? AND c.valid_to > ?
              AND c.chunk_id IN ({placeholders})
            """,
            [collection_id, _INF_ISO, ts_now, ts_now, *unique_ids],
        )
        return {r["chunk_id"] for r in await cur.fetchall()}

    async def get_active_version_for_lineage(
        self, lineage_id: str, as_of: datetime | None = None
    ) -> int | None:
        ts_now = _to_iso(as_of or datetime.now(UTC))
        cur = await self.conn.execute(
            """
            SELECT version FROM doc_versions
            WHERE lineage_id = ?
              AND valid_from <= ?
              AND (valid_to IS NULL OR valid_to > ?)
            ORDER BY version DESC
            LIMIT 1
            """,
            (lineage_id, ts_now, ts_now),
        )
        row = await cur.fetchone()
        if row and row["version"] is not None:
            return int(row["version"])
        cur2 = await self.conn.execute(
            "SELECT MAX(version) AS v FROM chunks_active WHERE lineage_id = ?",
            (lineage_id,),
        )
        row2 = await cur2.fetchone()
        return int(row2["v"]) if row2 and row2["v"] is not None else None

    async def activate_due_staged(self, now: datetime) -> int:
        """Idempotent projection refresh for wall-clock `now`:
        1. Fast-path read check avoids write lock when nothing is due.
        2. Moves active chunks whose `valid_to <= now` -> `chunks_history` (keeping `tx_to = INF`).
        3. Moves staged chunks whose `valid_to <= now` -> `chunks_history` (late activation!).
        4. Promotes staged chunks whose `valid_from <= now < valid_to` -> `chunks_active`.
        5. Syncs BOTH `active_toc` AND `page_fingerprints` from the newly active version's snapshot.
        """
        ts_now = _to_iso(now)

        # Fast-path read check (zero write lock overhead on normal queries when nothing is due)
        due_s = await (
            await self.conn.execute(
                "SELECT 1 FROM chunks_staged WHERE valid_from <= ? AND tx_to = ? LIMIT 1",
                (ts_now, _INF_ISO),
            )
        ).fetchone()
        exp_a = await (
            await self.conn.execute(
                "SELECT 1 FROM chunks_active WHERE valid_to <= ? AND tx_to = ? LIMIT 1",
                (ts_now, _INF_ISO),
            )
        ).fetchone()
        if due_s is None and exp_a is None:
            return 0

        affected_lineages: set[str] = set()
        promoted_total = 0

        async with self._write_lock:
            try:
                # 1. Retire active rows whose valid window ended by `now`
                exp_active = await (
                    await self.conn.execute(
                        "SELECT * FROM chunks_active WHERE valid_to <= ? AND tx_to = ?",
                        (ts_now, _INF_ISO),
                    )
                ).fetchall()
                for r in exp_active:
                    affected_lineages.add(r["lineage_id"])
                    await self._insert_chunk_row(
                        "chunks_history",
                        chunk_id=r["chunk_id"],
                        collection_id=r["collection_id"],
                        lineage_id=r["lineage_id"],
                        anchor_id=r["anchor_id"],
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
                        bbox_json=r["bbox"],
                        valid_from_iso=r["valid_from"],
                        valid_to_iso=r["valid_to"],
                        tx_from_iso=r["tx_from"],
                        tx_to_iso=r["tx_to"],
                        embed_status=r["embed_status"],
                        embedding_blob=r["embedding"],
                        **_ocr_kwargs(r),
                    )
                    await self.conn.execute(
                        "DELETE FROM chunks_active WHERE chunk_id = ?", (r["chunk_id"],)
                    )

                # 2. Process all due rows in chunks_staged (`valid_from <= now`)
                due_staged = await (
                    await self.conn.execute(
                        "SELECT * FROM chunks_staged WHERE valid_from <= ? AND tx_to = ?",
                        (ts_now, _INF_ISO),
                    )
                ).fetchall()
                for r in due_staged:
                    affected_lineages.add(r["lineage_id"])
                    dest = "chunks_history" if r["valid_to"] <= ts_now else "chunks_active"
                    await self._insert_chunk_row(
                        dest,
                        chunk_id=r["chunk_id"],
                        collection_id=r["collection_id"],
                        lineage_id=r["lineage_id"],
                        anchor_id=r["anchor_id"],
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
                        bbox_json=r["bbox"],
                        valid_from_iso=r["valid_from"],
                        valid_to_iso=r["valid_to"],
                        tx_from_iso=r["tx_from"],
                        tx_to_iso=r["tx_to"],
                        embed_status=r["embed_status"],
                        embedding_blob=r["embedding"],
                        **_ocr_kwargs(r),
                    )
                    await self.conn.execute(
                        "DELETE FROM chunks_staged WHERE chunk_id = ?", (r["chunk_id"],)
                    )
                    if dest == "chunks_active":
                        promoted_total += 1

                # 3. Sync BOTH active_toc AND page_fingerprints from authoritative active doc_version!
                for lid in affected_lineages:
                    dv = await (
                        await self.conn.execute(
                            """
                            SELECT toc_tree, page_fingerprints FROM doc_versions
                            WHERE lineage_id = ?
                              AND valid_from <= ?
                              AND (valid_to IS NULL OR valid_to > ?)
                            ORDER BY version DESC
                            LIMIT 1
                            """,
                            (lid, ts_now, ts_now),
                        )
                    ).fetchone()
                    if dv:
                        await self.conn.execute(
                            """
                            UPDATE doc_lineages
                            SET active_toc = ?, page_fingerprints = ?, updated_at = ?
                            WHERE lineage_id = ?
                            """,
                            (dv["toc_tree"], dv["page_fingerprints"] or "{}", ts_now, lid),
                        )
                    else:
                        await self.conn.execute(
                            "UPDATE doc_lineages SET page_fingerprints = '{}', updated_at = ? WHERE lineage_id = ?",
                            (ts_now, lid),
                        )

                if affected_lineages:
                    await self.conn.commit()
            except BaseException:
                await asyncio.shield(self.conn.rollback())
                raise
        return promoted_total

    async def soft_delete_lineage(self, lineage_id: str, deleted_at: datetime) -> int:
        async with self._write_lock:
            try:
                row = await (
                    await self.conn.execute(
                        "SELECT collection_id, current_version, updated_at FROM doc_lineages WHERE lineage_id = ?",
                        (lineage_id,),
                    )
                ).fetchone()
                if not row:
                    return 0
                collection_id = row["collection_id"]
                del_ts = max(datetime.now(UTC), ensure_utc(deleted_at))
                if row["updated_at"]:
                    prev_upd = _from_iso(row["updated_at"])
                    if prev_upd is not None and del_ts <= prev_upd:
                        del_ts = prev_upd + timedelta(microseconds=1)
                ts = _to_iso(del_ts)

                live_ids: list[str] = []
                for tbl in ("chunks_active", "chunks_staged"):
                    cur = await self.conn.execute(
                        f"SELECT chunk_id FROM {tbl} WHERE lineage_id = ? AND tx_to = ?",
                        (lineage_id, _INF_ISO),
                    )
                    live_ids.extend(r["chunk_id"] for r in await cur.fetchall())

                moved = await self._apply_interval_subtraction(
                    collection_id=collection_id,
                    chunk_ids=live_ids,
                    cut_vf=del_ts,
                    cut_vt=None,
                    tx_now=del_ts,
                )
                # Advance current_version so concurrent in-flight upserts fail optimistic concurrency & retry!
                await self.conn.execute(
                    """
                    UPDATE doc_lineages
                    SET is_deleted = 1, current_version = current_version + 1,
                        page_fingerprints = '{}', updated_at = ?
                    WHERE lineage_id = ?
                    """,
                    (ts, lineage_id),
                )
                await self.conn.commit()
                return moved
            except BaseException:
                await asyncio.shield(self.conn.rollback())
                raise

    async def hard_delete_lineage(self, lineage_id: str) -> tuple[int, list[str]]:
        async with self._write_lock:
            try:
                cur = await self.conn.execute(
                    """
                    SELECT blob_uri FROM chunks_active WHERE lineage_id = ? AND blob_uri IS NOT NULL
                    UNION ALL
                    SELECT blob_uri FROM chunks_staged WHERE lineage_id = ? AND blob_uri IS NOT NULL
                    UNION ALL
                    SELECT blob_uri FROM chunks_history WHERE lineage_id = ? AND blob_uri IS NOT NULL
                    """,
                    (lineage_id, lineage_id, lineage_id),
                )
                blobs = [r["blob_uri"] for r in await cur.fetchall()]

                total = 0
                for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                    r = await (
                        await self.conn.execute(
                            f"SELECT COUNT(*) AS c FROM {tbl} WHERE lineage_id = ?", (lineage_id,)
                        )
                    ).fetchone()
                    total += int(r["c"])

                await self.conn.execute("DELETE FROM doc_lineages WHERE lineage_id = ?", (lineage_id,))
                purged = await self._decrement_blobs(blobs)
                await self.conn.commit()
                return total, purged
            except BaseException:
                await asyncio.shield(self.conn.rollback())
                raise

    async def vector_search_active(
        self,
        collection_id: str,
        query_vec: list[float],
        top_k: int = 20,
        *,
        modality: Modality | None = None,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        ts_now = _to_iso(as_of_valid or datetime.now(UTC))
        sql = """
            SELECT c.*, l.title AS doc_title, l.external_id AS external_id
            FROM chunks_active c
            JOIN doc_lineages l ON c.lineage_id = l.lineage_id
            WHERE c.collection_id = ?
              AND c.embed_status = 'READY'
              AND c.valid_from <= ? AND c.valid_to > ?
        """
        params: list[Any] = [collection_id, ts_now, ts_now]
        if modality is not None:
            sql += " AND c.modality = ?"
            params.append(modality)
        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        pairs = [(self._row_to_chunk(r, status="CURRENT"), r["embedding"]) for r in rows]
        return _cosine_search_rows(query_vec, pairs, top_k)

    async def bm25_search_active(
        self,
        collection_id: str,
        query_text: str,
        top_k: int = 20,
        *,
        as_of_valid: datetime | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        ts_now = _to_iso(as_of_valid or datetime.now(UTC))
        cur = await self.conn.execute(
            """
            SELECT c.chunk_id, c.collection_id, c.lineage_id, c.anchor_id, c.version,
                   c.generation, c.modality, c.exact_hash, c.perceptual_hash, c.section_path,
                   c.text_content, c.blob_uri, c.hi_res_blob_uri, c.page_num, c.bbox,
                   c.valid_from, c.valid_to, c.tx_from, c.tx_to, c.embed_status,
                   c.ocr_model, c.ocr_confidence, c.needs_visual_verification, l.title AS doc_title, l.external_id AS external_id
            FROM chunks_active c
            JOIN doc_lineages l ON c.lineage_id = l.lineage_id
            WHERE c.collection_id = ?
              AND c.valid_from <= ? AND c.valid_to > ?
            """,
            (collection_id, ts_now, ts_now),
        )
        rows = await cur.fetchall()
        pairs = [
            (
                self._row_to_chunk(r, status="CURRENT"),
                f"{r['section_path'] or ''} {r['text_content'] or ''}",
            )
            for r in rows
        ]
        return _bm25_score_rows(query_text, pairs)[:top_k]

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
        ts_v = _to_iso(at_valid_time)
        ts_tx = _to_iso(at_tx_time) if at_tx_time is not None else None

        text_pairs: list[tuple[ChunkRecord, bytes | None]] = []
        vis_pairs: list[tuple[ChunkRecord, bytes | None]] = []
        lex_pairs: list[tuple[ChunkRecord, str]] = []

        for table, status in [
            ("chunks_active", "CURRENT"),
            ("chunks_staged", "STAGED"),
            ("chunks_history", "SUPERSEDED"),
        ]:
            if ts_tx is not None:
                # Audit query: what was valid at ts_v AS KNOWN BY SYSTEM at ts_tx
                sql = f"""
                    SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                    FROM {table} c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = ?
                      AND c.valid_from <= ? AND c.valid_to > ?
                      AND c.tx_from <= ? AND c.tx_to > ?
                """
                params: list[Any] = [collection_id, ts_v, ts_v, ts_tx, ts_tx]
            else:
                # Business valid-time query: latest system truth (`tx_to = INF`) valid at ts_v
                sql = f"""
                    SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                    FROM {table} c
                    JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                    WHERE c.collection_id = ?
                      AND c.valid_from <= ? AND c.valid_to > ?
                      AND c.tx_to = ?
                """
                params = [collection_id, ts_v, ts_v, _INF_ISO]

            cur = await self.conn.execute(sql, params)
            for r in await cur.fetchall():
                ch = self._row_to_chunk(r, status=status)
                if ch.embed_status == "READY":
                    if ch.modality == "visual_region":
                        vis_pairs.append((ch, r["embedding"]))
                    else:
                        text_pairs.append((ch, r["embedding"]))
                lex_pairs.append((ch, f"{r['section_path'] or ''} {r['text_content'] or ''}"))

        return (
            _cosine_search_rows(query_vec, text_pairs, top_k),
            _cosine_search_rows(query_vec, vis_pairs, top_k),
            _bm25_score_rows(query_text, lex_pairs)[:top_k],
        )

    async def get_active_toc_vectors(self, collection_id: str) -> list[TocNodeVector]:
        cur = await self.conn.execute(
            """
            SELECT tv.*
            FROM toc_node_vectors tv
            JOIN (
                SELECT ca.lineage_id, MAX(ca.version) AS active_ver
                FROM chunks_active ca
                JOIN doc_lineages l ON ca.lineage_id = l.lineage_id
                WHERE ca.collection_id = ? AND l.is_deleted = 0
                GROUP BY ca.lineage_id
            ) act ON tv.lineage_id = act.lineage_id AND tv.version = act.active_ver
            WHERE tv.collection_id = ?
            """,
            (collection_id, collection_id),
        )
        return self._decode_toc_vectors(await cur.fetchall())

    async def get_toc_vectors_for_versions(
        self, collection_id: str, versions: set[tuple[str, int]]
    ) -> list[TocNodeVector]:
        if not versions:
            return []
        cur = await self.conn.execute(
            """
            SELECT tv.*
            FROM toc_node_vectors tv
            JOIN json_each(?) requested
              ON tv.lineage_id = json_extract(requested.value, '$[0]')
             AND tv.version = json_extract(requested.value, '$[1]')
            WHERE tv.collection_id = ?
            """,
            (json.dumps(sorted(versions)), collection_id),
        )
        return self._decode_toc_vectors(await cur.fetchall())

    @staticmethod
    def _decode_toc_vectors(rows: list[aiosqlite.Row]) -> list[TocNodeVector]:
        out: list[TocNodeVector] = []
        for r in rows:
            out.append(
                TocNodeVector(
                    lineage_id=r["lineage_id"],
                    collection_id=r["collection_id"],
                    version=r["version"],
                    section_path=r["section_path"],
                    title=r["title"],
                    level=r["level"],
                    keyphrases=json.loads(r["keyphrases"] or "[]"),
                    anchor_embedding=_unpack_vec(r["anchor_embedding"]),
                    text_medoids=json.loads(r["text_medoids"] or "[]"),
                    visual_medoids=json.loads(r["visual_medoids"] or "[]"),
                    structure_confidence=float(
                        1.0 if r["structure_confidence"] is None else r["structure_confidence"]
                    ),
                )
            )
        return out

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
        ts_now = _to_iso(as_of_valid or datetime.now(UTC))
        out: list[ChunkRecord] = []
        seen: set[str] = set()
        for lid, sec_path in section_keys:
            cur = await self.conn.execute(
                """
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                FROM chunks_active c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.collection_id = ?
                  AND c.lineage_id = ?
                  AND (c.section_path = ? OR c.section_path LIKE ?)
                  AND c.valid_from <= ? AND c.valid_to > ?
                  AND c.tx_to = ?
                ORDER BY c.page_num ASC, c.id ASC
                LIMIT ?
                """,
                (collection_id, lid, sec_path, f"{sec_path} > %", ts_now, ts_now, _INF_ISO, limit_per_section),
            )
            for r in await cur.fetchall():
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
        async with self._write_lock:
            for tv in toc_vectors:
                await self.conn.execute(
                    """
                    INSERT INTO toc_node_vectors (
                        collection_id, lineage_id, version, section_path, title, level,
                        structure_confidence, keyphrases, anchor_embedding, text_medoids, visual_medoids
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(lineage_id, version, section_path) DO UPDATE SET
                        structure_confidence = excluded.structure_confidence,
                        keyphrases = excluded.keyphrases,
                        anchor_embedding = excluded.anchor_embedding,
                        text_medoids = excluded.text_medoids,
                        visual_medoids = excluded.visual_medoids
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
                        _pack_vec(tv.anchor_embedding),
                        json.dumps(tv.text_medoids),
                        json.dumps(tv.visual_medoids),
                    ),
                )
            await self.conn.commit()

    async def has_pending_embeddings(self, collection_id: str) -> bool:
        row = await (
            await self.conn.execute(
                "SELECT 1 FROM chunks_active WHERE collection_id = ? AND embed_status = 'PENDING' LIMIT 1",
                (collection_id,),
            )
        ).fetchone()
        return row is not None

    async def embedding_readiness(self, collection_id: str) -> dict[str, int]:
        cur = await self.conn.execute(
            """
            SELECT embed_status, modality, COUNT(*) AS n
            FROM chunks_active
            WHERE collection_id = ?
            GROUP BY embed_status, modality
            """,
            (collection_id,),
        )
        counts: dict[str, int] = {}
        for row in await cur.fetchall():
            status = (row["embed_status"] or "").lower() or "unknown"
            modality = row["modality"] or "text"
            counts[f"{status}_{modality}"] = int(row["n"])
        return counts

    async def get_anchor_chain(self, collection_id: str, anchor_id: str) -> list[ChunkRecord]:
        out: list[ChunkRecord] = []
        for table, status in [
            ("chunks_history", "SUPERSEDED"),
            ("chunks_active", "CURRENT"),
            ("chunks_staged", "STAGED"),
        ]:
            cur = await self.conn.execute(
                f"""
                SELECT c.*, l.title AS doc_title, l.external_id AS external_id
                FROM {table} c
                JOIN doc_lineages l ON c.lineage_id = l.lineage_id
                WHERE c.collection_id = ? AND c.anchor_id = ?
                """,
                (collection_id, anchor_id),
            )
            out.extend(self._row_to_chunk(r, status=status) for r in await cur.fetchall())
        out.sort(key=lambda c: (c.version, c.valid_from))
        return out

    async def get_lineage_chunks_at(
        self, lineage_id: str, at_time: datetime, at_tx_time: datetime | None
    ) -> list[ChunkRecord]:
        valid = _to_iso(at_time)
        tx = _to_iso(at_tx_time) if at_tx_time is not None else None
        predicate = "c.tx_from <= ? AND c.tx_to > ?" if tx else "c.tx_to = ?"
        args = [lineage_id, valid, valid, *([tx, tx] if tx else [_INF_ISO])]
        queries = [
            f"""
            SELECT c.*, '{status}' AS snapshot_status,
                   l.title AS doc_title, l.external_id AS external_id
            FROM {table} c JOIN doc_lineages l ON l.lineage_id = c.lineage_id
            WHERE c.lineage_id = ? AND c.valid_from <= ? AND c.valid_to > ? AND {predicate}
            """
            for table, status in (
                ("chunks_active", "CURRENT"),
                ("chunks_staged", "STAGED"),
                ("chunks_history", "SUPERSEDED"),
            )
        ]
        cursor = await self.conn.execute(" UNION ALL ".join(queries), args * len(queries))
        return [self._row_to_chunk(row, status=row["snapshot_status"]) for row in await cursor.fetchall()]

    async def list_visible_outlines(
        self, collection_id: str, valid: datetime, tx: datetime
    ) -> list[tuple[str, int, str, list[TocNode]]]:
        facts = " UNION ALL ".join(
            f"""SELECT lineage_id, version FROM {table}
                WHERE collection_id = ? AND valid_from <= ? AND valid_to > ? AND tx_from <= ? AND tx_to > ?"""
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
        args = [collection_id, _to_iso(valid), _to_iso(valid), _to_iso(tx), _to_iso(tx)]
        rows = await (await self.conn.execute(query, args * 3)).fetchall()
        return [
            (str(row["lineage_id"]), row["version"], row["external_id"],
             [TocNode.model_validate(node) for node in json.loads(row["toc_tree"])])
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
        t0 = time.perf_counter()
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE collections SET churn_deletes = 0 WHERE collection_id = ?",
                (collection_id,),
            )
            await self.conn.commit()
            await self.conn.execute("ANALYZE;")
        elapsed = (time.perf_counter() - t0) * 1000.0
        return {
            "backend": "sqlite",
            "action": "ANALYZE + reset churn counter",
            "elapsed_ms": round(elapsed, 2),
        }

    async def update_collection_bindings(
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
    ) -> None:
        async with self._write_lock:
            assignments = [
                "embed_provider = ?",
                "embed_model = ?",
                "embedding_dim = ?",
                "embedding_profile_id = ?",
                "rerank_provider = ?",
                "rerank_model = ?",
                "rerank_profile_id = ?",
            ]
            params: list[Any] = [
                embed_provider,
                embed_model,
                embedding_dim,
                embedding_profile_id,
                rerank_provider,
                rerank_model,
                rerank_profile_id,
            ]
            if requires_vision is not None:
                assignments.append("requires_vision = ?")
                params.append(1 if requires_vision else 0)
            params.append(collection_id)
            await self.conn.execute(
                f"UPDATE collections SET {', '.join(assignments)} WHERE collection_id = ?",
                tuple(params),
            )
            await self.conn.commit()

    async def update_collection_embed_spec(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
    ) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                UPDATE collections
                SET embed_provider = ?, embed_model = ?, embedding_dim = ?
                WHERE collection_id = ?
                """,
                (embed_provider, embed_model, embedding_dim, collection_id),
            )
            await self.conn.commit()

    async def get_setting(self, key: str) -> tuple[dict[str, Any], datetime] | None:
        cur = await self.conn.execute(
            "SELECT value_json, updated_at FROM system_settings WHERE key = ?",
            (key,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        updated = _from_iso(row["updated_at"]) or datetime.now(UTC)
        return json.loads(row["value_json"] or "{}"), updated

    async def put_setting(self, key: str, value: dict[str, Any]) -> datetime:
        now = datetime.now(UTC)
        payload = json.dumps(value, ensure_ascii=False)
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO system_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, payload, _to_iso(now)),
            )
            await self.conn.commit()
        return now

    async def compare_and_put_setting(
        self, key: str, value: dict[str, Any], expected: datetime | None
    ) -> bool:
        payload = json.dumps(value, ensure_ascii=False)
        now = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            if expected is None:
                cursor = await self.conn.execute(
                    "INSERT INTO system_settings (key, value_json, updated_at) "
                    "VALUES (?, ?, ?) ON CONFLICT(key) DO NOTHING",
                    (key, payload, now),
                )
            else:
                cursor = await self.conn.execute(
                    "UPDATE system_settings SET value_json = ?, updated_at = ? "
                    "WHERE key = ? AND updated_at = ?",
                    (payload, now, key, _to_iso(expected)),
                )
            await self.conn.commit()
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
        now = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO chat_conversations (
                    conversation_id, collection_name, tenant_id, owner_user_id, title, model, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (conversation_id, collection_name, tenant_id, owner_user_id, title, model, now, now),
            )
            await self.conn.commit()
        return {
            "conversation_id": conversation_id,
            "collection_name": collection_name,
            "tenant_id": tenant_id,
            "owner_user_id": owner_user_id,
            "title": title,
            "model": model,
            "created_at": now,
            "updated_at": now,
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
            where_clauses.append("c.tenant_id = ?")
            params.append(tenant_id)
        if owner_user_id is not None:
            where_clauses.append("(c.owner_user_id = '' OR c.owner_user_id = ?)")
            params.append(owner_user_id)
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        params.append(limit)
        cur = await self.conn.execute(
            f"""
            SELECT c.*, COUNT(m.message_id) AS message_count
            FROM chat_conversations c
            LEFT JOIN chat_messages m ON c.conversation_id = m.conversation_id
            {where_sql}
            GROUP BY c.conversation_id
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            params,
        )
        rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            rk = r.keys()
            out.append(
                {
                    "conversation_id": r["conversation_id"],
                    "collection_name": r["collection_name"],
                    "tenant_id": r["tenant_id"] if "tenant_id" in rk else "default",
                    "owner_user_id": r["owner_user_id"] if "owner_user_id" in rk else "",
                    "title": r["title"],
                    "model": r["model"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                    "message_count": int(r["message_count"]),
                }
            )
        return out

    async def update_conversation_ownership(
        self,
        conversation_id: str,
        *,
        tenant_id: str,
        owner_user_id: str = "",
    ) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                UPDATE chat_conversations
                SET tenant_id = ?, owner_user_id = CASE WHEN owner_user_id = '' THEN ? ELSE owner_user_id END
                WHERE conversation_id = ?
                """,
                (tenant_id, owner_user_id, conversation_id),
            )
            await self.conn.commit()

    async def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM chat_conversations WHERE conversation_id = ?",
            (conversation_id,),
        )
        r = await cur.fetchone()
        if not r:
            return None
        rk = r.keys()
        return {
            "conversation_id": r["conversation_id"],
            "collection_name": r["collection_name"],
            "tenant_id": r["tenant_id"] if "tenant_id" in rk else "default",
            "owner_user_id": r["owner_user_id"] if "owner_user_id" in rk else "",
            "title": r["title"],
            "model": r["model"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    async def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        model: str | None = None,
        collection_name: str | None = None,
    ) -> dict[str, Any] | None:
        async with self._write_lock:
            existing = await self.get_conversation(conversation_id)
            if not existing:
                return None
            new_title = title if title is not None else existing["title"]
            new_model = model if model is not None else existing["model"]
            new_col = collection_name if collection_name is not None else existing["collection_name"]
            now = _to_iso(datetime.now(UTC))
            await self.conn.execute(
                """
                UPDATE chat_conversations
                SET title = ?, model = ?, collection_name = ?, updated_at = ?
                WHERE conversation_id = ?
                """,
                (new_title, new_model, new_col, now, conversation_id),
            )
            await self.conn.commit()
        return {
            **existing,
            "title": new_title,
            "model": new_model,
            "collection_name": new_col,
            "updated_at": now,
        }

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
        now = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO api_keys (
                    key_id, name, key_hash, prefix, tenant_id, created_by,
                    scopes_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key_id,
                    name,
                    key_hash,
                    prefix,
                    tenant_id,
                    created_by,
                    json.dumps(sorted(set(scopes))),
                    now,
                ),
            )
            await self.conn.commit()
        return {
            "key_id": key_id,
            "name": name,
            "prefix": prefix,
            "tenant_id": tenant_id,
            "created_by": created_by,
            "scopes": sorted(set(scopes)),
            "last_used_at": None,
            "created_at": now,
            "revoked_at": None,
        }

    @staticmethod
    def _row_to_api_key(row: Any) -> dict[str, Any]:
        return {
            "key_id": row["key_id"],
            "name": row["name"],
            "key_hash": row["key_hash"],
            "prefix": row["prefix"],
            "tenant_id": row["tenant_id"],
            "created_by": row["created_by"],
            "scopes": json.loads(row["scopes_json"] or "[]"),
            "last_used_at": row["last_used_at"],
            "created_at": row["created_at"],
            "revoked_at": row["revoked_at"],
        }

    async def list_api_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM api_keys WHERE tenant_id = ? ORDER BY created_at DESC",
            (tenant_id,),
        )
        return [self._row_to_api_key(row) for row in await cur.fetchall()]

    async def get_api_key_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM api_keys WHERE key_hash = ?",
            (key_hash,),
        )
        row = await cur.fetchone()
        return self._row_to_api_key(row) if row else None

    async def touch_api_key(self, key_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE api_keys SET last_used_at = ? WHERE key_id = ?",
                (_to_iso(datetime.now(UTC)), key_id),
            )
            await self.conn.commit()

    async def revoke_api_key(self, key_id: str, tenant_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE key_id = ? AND tenant_id = ? "
                "AND revoked_at IS NULL",
                (_to_iso(datetime.now(UTC)), key_id, tenant_id),
            )
            await self.conn.commit()
            return cur.rowcount > 0

    async def record_usage(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        async with self._write_lock:
            await self.conn.executemany(
                """
                INSERT INTO usage_events (
                    event_id, tenant_id, user_id, source, provider, model, operation,
                    prompt_tokens, output_tokens, total_tokens, estimated, ref_id,
                    collection, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        1 if event.get("estimated", True) else 0,
                        event.get("ref_id") or "",
                        event.get("collection") or "",
                        json.dumps(event.get("metadata") or {}),
                        event.get("created_at") or _to_iso(datetime.now(UTC)),
                    )
                    for event in events
                ],
            )
            await self.conn.commit()

    async def usage_rows(
        self, tenant_id: str, *, since: str, user_id: str = ""
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT substr(created_at, 1, 10) AS day, source, provider, model, user_id, "
            "SUM(prompt_tokens) AS prompt_tokens, SUM(output_tokens) AS output_tokens, "
            "SUM(total_tokens) AS total_tokens, SUM(estimated) AS estimated_events, "
            "COUNT(*) AS events FROM usage_events WHERE tenant_id = ? AND created_at >= ?"
        )
        params: list[Any] = [tenant_id, since]
        if user_id:
            sql += " AND user_id = ?"
            params.append(user_id)
        sql += " GROUP BY day, source, provider, model, user_id ORDER BY day DESC"
        cur = await self.conn.execute(sql, tuple(params))
        return [dict(row) for row in await cur.fetchall()]

    async def delete_conversation(self, conversation_id: str) -> bool:
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM conversation_shares WHERE conversation_id = ?",
                (conversation_id,),
            )
            cur = await self.conn.execute(
                "DELETE FROM chat_conversations WHERE conversation_id = ?",
                (conversation_id,),
            )
            await self.conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_share(row: Any) -> dict[str, Any]:
        return {
            "token": row["token"],
            "conversation_id": row["conversation_id"],
            "tenant_id": row["tenant_id"],
            "scope": row["scope"],
            "tenant_ids": json.loads(row["tenant_ids_json"] or "[]"),
            "allow_clone": bool(row["allow_clone"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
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
        now = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM conversation_shares WHERE conversation_id = ?",
                (conversation_id,),
            )
            await self.conn.execute(
                """
                INSERT INTO conversation_shares (
                    token, conversation_id, tenant_id, scope, tenant_ids_json,
                    allow_clone, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    conversation_id,
                    tenant_id,
                    scope,
                    json.dumps(sorted({tid for tid in tenant_ids if tid})),
                    1 if allow_clone else 0,
                    created_by,
                    now,
                ),
            )
            await self.conn.commit()
        return {
            "token": token,
            "conversation_id": conversation_id,
            "tenant_id": tenant_id,
            "scope": scope,
            "tenant_ids": sorted({tid for tid in tenant_ids if tid}),
            "allow_clone": allow_clone,
            "created_by": created_by,
            "created_at": now,
        }

    async def get_conversation_share(self, conversation_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM conversation_shares WHERE conversation_id = ?",
            (conversation_id,),
        )
        row = await cur.fetchone()
        return self._row_to_share(row) if row else None

    async def get_share_by_token(self, token: str) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM conversation_shares WHERE token = ?",
            (token,),
        )
        row = await cur.fetchone()
        return self._row_to_share(row) if row else None

    async def delete_conversation_share(self, conversation_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute(
                "DELETE FROM conversation_shares WHERE conversation_id = ?",
                (conversation_id,),
            )
            await self.conn.commit()
            return cur.rowcount > 0

    async def delete_chat_message(self, conversation_id: str, message_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute(
                "DELETE FROM chat_messages WHERE conversation_id = ? AND message_id = ?",
                (conversation_id, message_id),
            )
            await self.conn.commit()
            return cur.rowcount > 0

    async def save_chat_follow_ups(self, conversation_id: str, message_id: str, questions: list[str]) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE chat_messages SET follow_ups_json = ? WHERE conversation_id = ? AND message_id = ?",
                (json.dumps(questions, ensure_ascii=False), conversation_id, message_id),
            )
            await self.conn.commit()

    async def list_chat_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT * FROM chat_messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC, rowid ASC
            """,
            (conversation_id,),
        )
        return [
            {
                "message_id": r["message_id"],
                "conversation_id": r["conversation_id"],
                "role": r["role"],
                "content": r["content"],
                "thinking": r["thinking"],
                "follow_ups": json.loads(r["follow_ups_json"] or "[]"),
                "tool_calls": json.loads(r["tool_calls_json"] or "[]"),
                "attachments": json.loads(r["attachments_json"] or "[]"),
                "model": r["model"],
                "reasoning_effort": r["reasoning_effort"],
                "created_at": r["created_at"],
            }
            for r in await cur.fetchall()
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
        now = _to_iso(datetime.now(UTC))
        tc = tool_calls or []
        att = attachments or []
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, conversation_id, role, content, thinking,
                    tool_calls_json, attachments_json, model, reasoning_effort, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            await self.conn.execute(
                "UPDATE chat_conversations SET updated_at = ? WHERE conversation_id = ?",
                (now, conversation_id),
            )
            await self.conn.commit()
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
            "created_at": now,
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
        now = _to_iso(datetime.now(UTC))
        norm_uri = blob_uri.lstrip("/")
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO blob_acl (
                    blob_uri, resource_kind, resource_id, tenant_id, owner_user_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(blob_uri, resource_kind, resource_id) DO UPDATE SET
                    tenant_id = excluded.tenant_id,
                    owner_user_id = excluded.owner_user_id
                """,
                (norm_uri, resource_kind, resource_id, tenant_id, owner_user_id, now),
            )
            await self.conn.commit()

    async def list_blob_acls(self, blob_uri: str) -> list[dict[str, Any]]:
        norm_uri = blob_uri.lstrip("/")
        cur = await self.conn.execute(
            "SELECT * FROM blob_acl WHERE blob_uri = ? AND resource_kind <> 'doc_chunk'",
            (norm_uri,),
        )
        out = [
            {
                "blob_uri": r["blob_uri"],
                "resource_kind": r["resource_kind"],
                "resource_id": r["resource_id"],
                "tenant_id": r["tenant_id"],
                "owner_user_id": r["owner_user_id"],
            }
            for r in await cur.fetchall()
        ]
        # Derive document access from surviving chunks so deleted documents cannot leave grants.
        doc_cur = await self.conn.execute(
            """
            SELECT DISTINCT col.collection_id, col.tenant_id
            FROM (
                SELECT collection_id FROM chunks_active WHERE blob_uri = ? OR hi_res_blob_uri = ?
                UNION
                SELECT collection_id FROM chunks_staged WHERE blob_uri = ? OR hi_res_blob_uri = ?
                UNION
                SELECT collection_id FROM chunks_history WHERE blob_uri = ? OR hi_res_blob_uri = ?
            ) c
            JOIN collections col ON col.collection_id = c.collection_id
            """,
            (norm_uri, norm_uri, norm_uri, norm_uri, norm_uri, norm_uri),
        )
        seen_doc = {(a["resource_kind"], a["resource_id"]) for a in out}
        for r in await doc_cur.fetchall():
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
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM blob_acl WHERE resource_kind = ? AND resource_id = ?",
                (resource_kind, resource_id),
            )
            await self.conn.commit()

    async def seed_legacy_pending_embedding_jobs(self, embedding_spec: str) -> int:
        from deltarag.engine.hasher import compute_embed_cache_key

        now_iso = _to_iso(datetime.now(UTC))
        inserted = 0
        async with self._write_lock:
            for tbl, is_staged in (
                ("chunks_active", 0),
                ("chunks_staged", 1),
                ("chunks_history", 0),
            ):
                cur = await self.conn.execute(
                    f"""
                    SELECT chunk_id, collection_id, lineage_id, version, anchor_id,
                           generation, exact_hash, modality, text_content, blob_uri
                    FROM {tbl}
                    WHERE embed_status = 'PENDING' AND tx_to = ?
                    """,
                    (_INF_ISO,),
                )
                rows = await cur.fetchall()
                for r in rows:
                    dedup_key = (
                        f"chunk:{r['collection_id']}:{r['lineage_id']}:{r['anchor_id']}:"
                        f"{int(r['generation'])}:{r['exact_hash']}:{embedding_spec}"
                    )
                    ck = compute_embed_cache_key(
                        r["exact_hash"], r["modality"], embedding_spec
                    )
                    res = await self.conn.execute(
                        """
                        INSERT INTO embedding_jobs (
                            job_id, dedup_key, job_kind, collection_id, lineage_id, version,
                            anchor_id, chunk_id, generation, exact_hash, embedding_spec,
                            modality, text_content, blob_uri, cache_key, is_staged,
                            status, attempts, max_attempts, next_retry_at,
                            lease_token, lease_until, last_error, created_at, updated_at
                        ) VALUES (?, ?, 'chunk', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, 5, ?, NULL, NULL, '', ?, ?)
                        ON CONFLICT(dedup_key) DO NOTHING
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
                            now_iso,
                            now_iso,
                            now_iso,
                        ),
                    )
                    if res.rowcount > 0:
                        inserted += 1
            await self.conn.commit()
        return inserted

    async def claim_due_embedding_jobs(
        self,
        embedding_spec: str,
        *,
        job_kind: str = "chunk",
        limit: int = 32,
        lease_seconds: float = 60.0,
        chunk_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        now_iso = _to_iso(now)
        lease_until_iso = _to_iso(now + timedelta(seconds=lease_seconds))
        lease_token = str(uuid.uuid4())
        async with self._write_lock:
            params: list[Any] = [embedding_spec, job_kind, now_iso, now_iso]
            extra_sql = ""
            if chunk_ids:
                placeholders = ",".join("?" for _ in chunk_ids)
                extra_sql = f" AND chunk_id IN ({placeholders})"
                params.extend(chunk_ids)
            params.append(limit)
            cur = await self.conn.execute(
                f"""
                SELECT j.*,
                    (SELECT c.tenant_id FROM collections c WHERE c.collection_id = j.collection_id) AS usage_tenant_id,
                    (SELECT c.name FROM collections c WHERE c.collection_id = j.collection_id) AS usage_collection
                FROM embedding_jobs j
                WHERE embedding_spec = ?
                  AND job_kind = ?
                  AND (
                    (status = 'PENDING' AND next_retry_at <= ?)
                    OR (status = 'RUNNING' AND lease_until IS NOT NULL AND lease_until <= ?)
                  )
                  {extra_sql}
                ORDER BY next_retry_at ASC, created_at ASC
                LIMIT ?
                """,
                params,
            )
            rows = await cur.fetchall()
            if not rows:
                return []
            ids = [r["job_id"] for r in rows]
            placeholders = ",".join("?" for _ in ids)
            await self.conn.execute(
                f"""
                UPDATE embedding_jobs
                SET status = 'RUNNING', lease_token = ?, lease_until = ?, updated_at = ?
                WHERE job_id IN ({placeholders})
                """,
                [lease_token, lease_until_iso, now_iso, *ids],
            )
            await self.conn.commit()
            return [
                {
                    "job_id": r["job_id"],
                    "job_kind": r["job_kind"],
                    "usage_tenant_id": r["usage_tenant_id"],
                    "usage_collection": r["usage_collection"],
                    "usage_user_id": r["usage_user_id"],
                    "collection_id": r["collection_id"],
                    "lineage_id": r["lineage_id"],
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
        now_iso = _to_iso(datetime.now(UTC))
        async with self._write_lock:
            cur = await self.conn.execute(
                """
                UPDATE embedding_jobs
                SET status = 'DONE', lease_token = NULL, lease_until = NULL,
                    last_error = '', updated_at = ?
                WHERE job_id = ? AND lease_token = ?
                """,
                (now_iso, job_id, lease_token),
            )
            if cur.rowcount:
                await self.ingest_jobs.count_embedded_items(self.conn, job_id, embedded_items)
            await self.conn.commit()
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
        now_iso = _to_iso(datetime.now(UTC))
        safe_err = (error or "")[:500]
        async with self._write_lock:
            cur = await self.conn.execute(
                "SELECT * FROM embedding_jobs WHERE job_id = ? AND lease_token = ?",
                (job_id, lease_token),
            )
            row = await cur.fetchone()
            if not row:
                return False
            new_attempts = int(row["attempts"]) + 1
            max_attempts = int(row["max_attempts"])
            is_failed = permanent or new_attempts >= max_attempts or next_retry_at is None
            new_status = "FAILED" if is_failed else "PENDING"
            retry_iso = _to_iso(next_retry_at) if next_retry_at is not None else now_iso
            await self.conn.execute(
                """
                UPDATE embedding_jobs
                SET status = ?, attempts = ?, next_retry_at = ?,
                    lease_token = NULL, lease_until = NULL,
                    last_error = ?, updated_at = ?
                WHERE job_id = ? AND lease_token = ?
                """,
                (new_status, new_attempts, retry_iso, safe_err, now_iso, job_id, lease_token),
            )
            if is_failed and row["job_kind"] == "chunk":
                for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
                    await self.conn.execute(
                        f"""
                        UPDATE {tbl}
                        SET embed_status = 'FAILED'
                        WHERE (chunk_id = ? OR anchor_id = ?)
                          AND generation = ? AND exact_hash = ?
                          AND embed_status = 'PENDING' AND tx_to = ?
                        """,
                        (
                            row["chunk_id"],
                            row["anchor_id"],
                            int(row["generation"]),
                            row["exact_hash"],
                            _INF_ISO,
                        ),
                    )
            await self.conn.commit()
            return True

    async def count_open_chunk_jobs(
        self, lineage_id: str, version: int | None = None
    ) -> int:
        if version is not None:
            cur = await self.conn.execute(
                """
                SELECT COUNT(*) AS c FROM embedding_jobs
                WHERE lineage_id = ? AND version = ? AND job_kind = 'chunk'
                  AND status IN ('PENDING', 'RUNNING')
                """,
                (lineage_id, version),
            )
        else:
            cur = await self.conn.execute(
                """
                SELECT COUNT(*) AS c FROM embedding_jobs
                WHERE lineage_id = ? AND job_kind = 'chunk'
                  AND status IN ('PENDING', 'RUNNING')
                """,
                (lineage_id,),
            )
        row = await cur.fetchone()
        return int(row["c"]) if row else 0

    async def get_version_chunks_with_embeddings(
        self, lineage_id: str, version: int
    ) -> list[ChunkRecord]:
        base_chunks = await self.get_chunks_for_version(lineage_id, version)
        if not base_chunks:
            return []
        chunk_ids = [c.chunk_id for c in base_chunks]
        placeholders = ",".join("?" for _ in chunk_ids)
        vec_by_id: dict[str, tuple[list[float] | None, str]] = {}
        for tbl in ("chunks_active", "chunks_staged", "chunks_history"):
            cur = await self.conn.execute(
                f"""
                SELECT chunk_id, embedding, embed_status
                FROM {tbl}
                WHERE chunk_id IN ({placeholders})
                """,
                chunk_ids,
            )
            for r in await cur.fetchall():
                if r["embedding"] is not None:
                    vec_by_id[r["chunk_id"]] = (_unpack_vec(r["embedding"]), r["embed_status"])
        enriched: list[ChunkRecord] = []
        for c in base_chunks:
            found = vec_by_id.get(c.chunk_id)
            if found:
                enriched.append(c.model_copy(update={"embedding": found[0], "embed_status": found[1]}))
            else:
                enriched.append(c)
        return enriched
