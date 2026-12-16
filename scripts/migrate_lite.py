"""Copy a stopped Lite database into an empty DeltaRAG PostgreSQL database."""

from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from pathlib import Path

import numpy as np
import psycopg
from psycopg import sql
from psycopg.types.range import Range

from deltarag.config import load_config
from deltarag.storage.postgres import PostgresStorage
from deltarag.storage.postgres_vectors import vector_literal
from deltarag.storage.cas import MirroredRustFSCAS, create_cas

_TABLES = (
    "collections", "doc_lineages", "doc_versions", "doc_version_attributes", "chunks_active", "chunks_staged",
    "chunks_history", "chunk_lineage_edges", "cross_ref_edges", "toc_node_vectors",
    "blob_refs", "system_settings", "chat_conversations", "chat_messages",
    "conversation_shares", "api_keys", "usage_events", "doc_version_chunks",
    "embedding_cache", "blob_acl", "embedding_jobs", "ingest_jobs",
)
# Tables that legitimately exist in a Lite database but must never be copied.
# The migration ledger is owned by run_schema_migrations() on each backend, so
# the PostgreSQL destination applies its own instead of inheriting SQLite rows.
# document_write_leases is a live exclusion lease. Copying it would block writers
# on the destination until the source token expired.
_SKIPPED_TABLES = frozenset({
    "sqlite_schema", "sqlite_temp_schema", "sqlite_sequence", "schema_migrations",
    "document_write_leases",
})
_RENAMED = {
    ("conversation_shares", "tenant_ids"): "tenant_ids_json",
    ("api_keys", "scopes"): "scopes_json",
    ("usage_events", "metadata"): "metadata_json",
}
_TIME_FIELDS = {"valid_period": ("valid_from", "valid_to"), "tx_period": ("tx_from", "tx_to")}
_MARKER = "deploy:lite_migration"


def _value(row: sqlite3.Row, columns: tuple[str, ...], kind: str):
    value = row[columns[0]]
    if kind == "tstzrange":
        upper = row[columns[1]]
        return Range(value, upper if upper and not upper.startswith("9999-12-31") else None)
    if value is None:
        return None
    if kind == "vector":
        return vector_literal(np.frombuffer(value, dtype=np.float32).tolist())
    if kind == "bool":
        return bool(value)
    return value


async def _copy_table(source: sqlite3.Connection, target, table: str) -> int:
    name = sql.Identifier(table)
    source_columns = {column[1] for column in source.execute(f'PRAGMA table_info("{table}")')}
    cursor = await target.execute(
        """
        SELECT attname, typname, pg_get_serial_sequence(%s, attname),
               format_type(atttypid, atttypmod)
        FROM pg_attribute JOIN pg_type ON oid = atttypid
        WHERE attrelid = to_regclass(%s) AND attnum > 0 AND NOT attisdropped ORDER BY attnum
        """,
        (table, table),
    )
    fields = []
    sequences = []
    for column, kind, sequence, cast in await cursor.fetchall():
        if sequence:
            sequences.append((column, sequence))
        inputs = _TIME_FIELDS.get(column, (_RENAMED.get((table, column), column),))
        if all(field in source_columns for field in inputs):
            fields.append((column, kind, cast, inputs))
    unhandled = source_columns - {column for _, _, _, inputs in fields for column in inputs}
    if unhandled:
        raise ValueError(f"Unsupported SQLite columns in {table}: {', '.join(sorted(unhandled))}")
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        name, sql.SQL(", ").join(sql.Identifier(column) for column, _, _, _ in fields),
        sql.SQL(", ").join(sql.SQL("%s::" + cast) for _, _, cast, _ in fields),
    )
    rows = source.execute(f'SELECT * FROM "{table}"')
    count = 0
    async with target.cursor() as writer:
        while batch := rows.fetchmany(200):
            await writer.executemany(statement, [
                tuple(_value(row, inputs, kind) for _, kind, _, inputs in fields) for row in batch
            ])
            count += len(batch)
    actual = await (await target.execute(sql.SQL("SELECT count(*) FROM {}").format(name))).fetchone()
    if actual != (count,):
        raise RuntimeError(f"Row count mismatch after copying {table}")
    if count:
        for column, sequence in sequences:
            await target.execute(
                sql.SQL("SELECT setval(%s, max({})) FROM {}").format(sql.Identifier(column), name),
                (sequence,),
            )
    return count


async def _postgres(snapshot: Path, dsn: str) -> None:
    with snapshot.open("rb") as file:
        fingerprint = hashlib.file_digest(file, "sha256").hexdigest()
    storage = PostgresStorage(dsn)
    try:
        await storage.init()
    finally:
        await storage.close()

    with sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True) as source:
        source.row_factory = sqlite3.Row
        present = {row["name"] for row in source.execute("PRAGMA table_list") if row["type"] == "table"}
        unknown = present - set(_TABLES) - _SKIPPED_TABLES
        if unknown:
            raise ValueError(f"Unsupported SQLite tables: {', '.join(sorted(unknown))}")
        async with await psycopg.AsyncConnection.connect(dsn) as target:
            await target.execute("SELECT pg_advisory_xact_lock(69564190173)")
            marker = await (await target.execute(
                "SELECT value_json->>'source' FROM system_settings WHERE key = %s", (_MARKER,),
            )).fetchone()
            if marker == (fingerprint,):
                print("PostgreSQL already contains this migration snapshot.")
                return
            if marker:
                raise RuntimeError("PostgreSQL contains a different Lite migration.")
            for table in _TABLES:
                name = sql.Identifier(table)
                await target.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(name))
                exists = await (await target.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(name))).fetchone()
                if exists:
                    raise RuntimeError(f"PostgreSQL destination table {table} is not empty.")
            for table in _TABLES:
                if table in present:
                    await _copy_table(source, target, table)
            await target.execute(
                "INSERT INTO system_settings (key, value_json) VALUES (%s, jsonb_build_object('source', %s::text))",
                (_MARKER, fingerprint),
            )
    print("PostgreSQL migration committed and row counts verified.")


def _snapshot(source: Path, destination: Path) -> None:
    if destination.exists():
        return
    temporary = destination.with_suffix(".partial")
    temporary.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True) as original:
        with sqlite3.connect(temporary) as copy:
            original.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite backup failed its integrity check.")
    temporary.chmod(0o600)
    temporary.replace(destination)


async def main() -> None:
    cfg = load_config().storage
    source = Path(cfg.sqlite_path)
    if not source.is_file():
        raise FileNotFoundError(f"Lite database not found at {source}")
    snapshot = source.with_name(".lite-migration.sqlite")
    _snapshot(source, snapshot)
    if cfg.object_store_backend == "rustfs_s3":
        cas = create_cas(cfg)
        assert isinstance(cas, MirroredRustFSCAS)
        print(f"Verified {await asyncio.to_thread(cas.sync_existing)} objects in RustFS.")
    if cfg.backend == "postgres":
        await _postgres(snapshot, cfg.postgres_dsn)


if __name__ == "__main__":
    asyncio.run(main())
