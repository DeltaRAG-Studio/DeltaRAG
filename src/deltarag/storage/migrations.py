"""Transactional, ordered schema migrations shared by the storage backends."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LATEST_SCHEMA_VERSION = 11

CREATE_LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""

SQLITE_BASE_SCHEMA = Path(__file__).with_name("sqlite_initial_schema.sql")
# Package the same baseline that the ParadeDB container applies on first startup.
POSTGRES_BASE_SCHEMA = Path(__file__).with_name("postgres_initial_schema.sql")
_SQLITE_HISTORY = """
CREATE INDEX IF NOT EXISTS idx_hist_bi_time
    ON chunks_history(collection_id, valid_from, valid_to, tx_from, tx_to)
"""
# PostgreSQL stores those same four bounds as two range columns. GiST supports
# collection equality (btree_gist) and point containment on both temporal axes.
_POSTGRES_HISTORY = """
CREATE INDEX IF NOT EXISTS idx_hist_bi_time
    ON chunks_history USING gist (collection_id, valid_period, tx_period)
"""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    definition: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.definition.strip().encode()).hexdigest()


async def run_schema_migrations(
    conn: Any, *, postgres: bool, bootstrap: Callable[[], Awaitable[None]],
) -> None:
    """Run within the caller's transaction, with startup serialized per database."""
    if postgres:
        await conn.execute("SELECT pg_advisory_xact_lock(1948486521)")
    await conn.execute(CREATE_LEDGER)
    history = _POSTGRES_HISTORY if postgres else _SQLITE_HISTORY
    base_schema = POSTGRES_BASE_SCHEMA if postgres else SQLITE_BASE_SCHEMA
    flag = "BOOLEAN NOT NULL DEFAULT FALSE" if postgres else "INTEGER NOT NULL DEFAULT 0"
    identifier = "UUID" if postgres else "TEXT"
    timestamp = "TIMESTAMPTZ" if postgres else "TEXT"
    document_leases = f"""
CREATE TABLE IF NOT EXISTS document_write_leases (
    collection_id {identifier} NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    token TEXT NOT NULL,
    lease_until {timestamp} NOT NULL,
    PRIMARY KEY (collection_id, external_id)
)
"""
    version_id = "UUID" if postgres else "TEXT"
    attributes = f"""
CREATE TABLE IF NOT EXISTS doc_version_attributes (
    version_id {version_id} NOT NULL REFERENCES doc_versions(version_id) ON DELETE CASCADE,
    attr_key TEXT NOT NULL,
    value_text TEXT NOT NULL,
    value_kind TEXT NOT NULL CHECK (value_kind IN ('keyword', 'date')),
    PRIMARY KEY (version_id, attr_key)
)
"""
    attribute_index = """
CREATE INDEX IF NOT EXISTS idx_doc_version_attributes_lookup
    ON doc_version_attributes (attr_key, value_kind, value_text)
"""
    source_digest = "ALTER TABLE doc_lineages ADD COLUMN source_digest TEXT NOT NULL DEFAULT ''"
    cli_auth_codes = """
CREATE TABLE IF NOT EXISTS cli_auth_codes (
    code TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    challenge TEXT NOT NULL,
    scopes_json TEXT NOT NULL,
    state TEXT NOT NULL,
    expires_at TEXT NOT NULL
)
"""
    cli_device_grants = """
CREATE TABLE IF NOT EXISTS cli_device_grants (
    device_code TEXT PRIMARY KEY,
    user_code TEXT NOT NULL UNIQUE,
    scopes_json TEXT NOT NULL,
    status TEXT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    tenant_id TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL
)
"""
    source_blob = "ALTER TABLE doc_lineages ADD COLUMN source_blob_uri TEXT NOT NULL DEFAULT ''"
    migrations = (
        Migration(1, "001_initial_schema", base_schema.read_text(encoding="utf-8")),
        Migration(2, "002_history_bitemporal_indexes", history),
        Migration(3, "003_formal_collections", f"ALTER TABLE collections ADD COLUMN formal_only {flag}"),
        Migration(4, "004_ingest_declaration", "ALTER TABLE ingest_jobs ADD COLUMN publication_status TEXT"),
        Migration(5, "005_document_write_leases", document_leases),
        Migration(6, "006_version_attributes", attributes),
        Migration(7, "007_version_attribute_lookup", attribute_index),
        Migration(8, "008_lineage_source_digest", source_digest),
        Migration(9, "009_cli_auth_codes", cli_auth_codes),
        Migration(10, "010_cli_device_grants", cli_device_grants),
        Migration(11, "011_lineage_source_blob", source_blob),
    )
    if migrations[-1].version != LATEST_SCHEMA_VERSION:
        raise RuntimeError("LATEST_SCHEMA_VERSION does not match the last migration.")
    columns = ("version", "name", "checksum")
    select = "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
    if postgres:
        cursor = await conn.execute(select)
        applied = [tuple(row[key] for key in columns) for row in await cursor.fetchall()]
    else:
        async with conn.execute(select) as cursor:
            applied = [tuple(row) for row in await cursor.fetchall()]
    expected = [(step.version, step.name, step.checksum) for step in migrations]
    if applied != expected[:len(applied)]:
        raise RuntimeError("Database migration history differs from this DeltaRAG version.")

    marker = "%s" if postgres else "?"
    insert = (
        "INSERT INTO schema_migrations (version, name, checksum, applied_at) "
        f"VALUES ({', '.join([marker] * 4)})"
    )
    for step in migrations[len(applied):]:
        if step.version == 1:
            await bootstrap()
        else:
            await conn.execute(step.definition)
        await conn.execute(insert, (step.version, step.name, step.checksum, datetime.now(UTC).isoformat()))


async def execute_sqlite_schema(conn: Any, script: str) -> None:
    # sqlite3.executescript commits an open transaction before executing.
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            await conn.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete SQLite schema statement.")
