from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from deltarag.auth import RBAC_STATE_KEY, RBACManager
from deltarag.storage.migrations import POSTGRES_BASE_SCHEMA, SQLITE_BASE_SCHEMA
from deltarag.storage.sqlite import SqliteStorage


@pytest.mark.parametrize("legacy", [False, True])
async def test_sqlite_migrations_bootstrap_and_are_idempotent(tmp_path, legacy):
    database = tmp_path / "schema.db"
    if legacy:
        with sqlite3.connect(database) as conn:
            conn.executescript(SQLITE_BASE_SCHEMA.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO collections (collection_id, name, embed_provider, embed_model, created_at) "
                "VALUES ('legacy', 'legacy', 'mock', 'mock', '2026-01-01')"
            )
            conn.execute("INSERT INTO system_settings VALUES ('preserve', '{}', '2026-01-01')")
    storage = SqliteStorage(database)
    await storage.init()

    try:
        dates = await (await storage.conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
        )).fetchall()
        assert [(row["version"], row["name"]) for row in dates] == [
            (1, "001_initial_schema"), (2, "002_history_bitemporal_indexes"),
            (3, "003_formal_collections"), (4, "004_ingest_declaration"),
            (5, "005_document_write_leases"),
            (6, "006_version_attributes"),
            (7, "007_version_attribute_lookup"),
            (8, "008_lineage_source_digest"),
            (9, "009_cli_auth_codes"),
            (10, "010_cli_device_grants"),
            (11, "011_lineage_source_blob"),
        ]
        assert all(len(row["checksum"]) == 64 and row["applied_at"] for row in dates)
        columns = await (await storage.conn.execute("PRAGMA index_info(idx_hist_bi_time)")).fetchall()
        assert [column["name"] for column in columns] == [
            "collection_id", "valid_from", "valid_to", "tx_from", "tx_to",
        ]
        if legacy:
            assert await storage.get_setting("preserve") is not None
            assert not (await storage.get_collection("legacy")).formal_only
    finally:
        await storage.close()

    await storage.init()
    try:
        assert await (await storage.conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
        )).fetchall() == dates
    finally:
        await storage.close()


async def test_migration_checksum_mismatch_is_rejected(tmp_path):
    database = tmp_path / "schema.db"
    storage = SqliteStorage(database)
    await storage.init()
    await storage.close()
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE schema_migrations SET checksum = 'modified' WHERE version = 2")
    with pytest.raises(RuntimeError, match="migration history"):
        await storage.init()


def test_packaged_postgres_baseline_matches_compose_bootstrap():
    source = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"
    assert POSTGRES_BASE_SCHEMA.read_bytes() == source.read_bytes()


async def test_rbac_retries_a_lost_cas_between_two_storage_connections(tmp_path, monkeypatch):
    database = tmp_path / "rbac.db"
    first_storage = SqliteStorage(database)
    second_storage = SqliteStorage(database)
    await first_storage.init()
    await second_storage.init()
    first = RBACManager(first_storage)
    second = RBACManager(second_storage)
    ready = asyncio.Event()
    complete = asyncio.Event()
    expected_versions = []
    original_cas = first_storage.compare_and_put_setting

    async def delayed_cas(key, state, version):
        assert key == RBAC_STATE_KEY
        expected_versions.append(version)
        if len(expected_versions) == 1:
            ready.set()
            await complete.wait()
        return await original_cas(key, state, version)

    monkeypatch.setattr(first_storage, "compare_and_put_setting", delayed_cas)

    async def update_second():
        await ready.wait()
        try:
            await second.assign_collection("second", "default")
        finally:
            complete.set()

    try:
        await asyncio.wait_for(
            asyncio.gather(first.assign_collection("first", "default"), update_second()), timeout=5,
        )
        assert len(expected_versions) == 2
        assert expected_versions[0] is None and expected_versions[1] is not None
        assert await first.get_collection_tenant_map() == {
            "default": "default", "first": "default", "second": "default",
        }
    finally:
        await first_storage.close()
        await second_storage.close()


@pytest.mark.parametrize("legacy", [False, True])
async def test_postgres_migrations_bootstrap_and_are_idempotent(legacy):
    import os
    from uuid import uuid4

    if os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1":
        pytest.skip("Set DELTARAG_RUN_DOCKER_TESTS=1 to test ParadeDB migrations")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    from deltarag.storage.postgres import PostgresStorage

    admin_dsn = os.environ["DELTARAG_TEST_POSTGRES_DSN"]
    database = f"migration_{uuid4().hex}"
    dsn = make_conninfo(admin_dsn, dbname=database)
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            if legacy:
                async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                    await conn.execute(POSTGRES_BASE_SCHEMA.read_text(encoding="utf-8"))
            storage = PostgresStorage(dsn)
            records = []
            for _ in range(2):
                await storage.init()
                try:
                    async with storage.acquire_connection() as conn:
                        ledger = await conn.execute("SELECT * FROM schema_migrations ORDER BY version")
                        records.append(await ledger.fetchall())
                        cursor = await conn.execute(
                            "SELECT indexdef FROM pg_indexes WHERE tablename = 'chunks_history' AND indexname = 'idx_hist_bi_time'",
                        )
                        assert "USING gist (collection_id, valid_period, tx_period)" in (await cursor.fetchone())["indexdef"]
                finally:
                    await storage.close()
            assert [row["version"] for row in records[0]] == [1, 2, 3, 4, 5, 6, 7, 8]
            assert records[0] == records[1]
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
