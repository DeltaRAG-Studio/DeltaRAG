from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import Depends, Request
from pydantic import ValidationError

from deltarag.config import DeltaRAGConfig, StorageConfig, load_config
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import current_tenant_context, system_rls_bypass, tenant_scope

SQL = Path(__file__).resolve().parents[1] / "sql"
_EMPTY = (None, False, "")
_TENANT_TABLES = {
    "collections", "chat_conversations", "api_keys", "usage_events", "blob_acl", "doc_lineages",
    "doc_versions", "chunks_active", "chunks_staged", "chunks_history", "chunk_lineage_edges",
    "cross_ref_edges", "toc_node_vectors", "doc_version_chunks", "embedding_jobs", "ingest_jobs",
    "chat_messages", "conversation_shares", "system_settings", "document_write_leases",
    "doc_version_attributes",
}


async def test_tenant_scopes_restore_tokens_and_isolate_gather_tasks():
    async def run(tenant):
        async with tenant_scope(tenant):
            await asyncio.sleep(0)
            assert current_tenant_context() == (tenant, False, "")
            with pytest.raises(RuntimeError), system_rls_bypass("test scheduler"):
                await asyncio.sleep(0)
                assert current_tenant_context() == (None, True, "test scheduler")
                with tenant_scope("inner"):
                    assert current_tenant_context() == ("inner", False, "")
                raise RuntimeError("restore after failure")
            assert current_tenant_context() == (tenant, False, "")
        assert current_tenant_context() == ("outer", False, "")

    with tenant_scope("outer"):
        await asyncio.gather(run("tenant_a"), run("tenant_b"))
        assert current_tenant_context() == ("outer", False, "")
    assert current_tenant_context() == _EMPTY
    for invalid in ("", " ", "a\x00b", "a\nb", "a\x85b"):
        with pytest.raises(ValueError):
            tenant_scope(invalid)
    with pytest.raises(ValueError):
        system_rls_bypass(" ")


def test_rls_configuration_and_sql_coverage(monkeypatch):
    from deltarag.storage.postgres_rls import RLS_TABLES, postgres_rls_ddl

    assert (StorageConfig().postgres_rls_enabled, StorageConfig().postgres_rls_role) == (False, "")
    monkeypatch.setenv("DELTARAG_POSTGRES_RLS_ENABLED", "true")
    monkeypatch.setenv("DELTARAG_POSTGRES_RLS_ROLE", "DeltaRAG_app")
    storage = load_config().storage
    assert (storage.postgres_rls_enabled, storage.postgres_rls_role) == (True, "DeltaRAG_app")
    for invalid in ("app;DROP", 'app"role', "app--", " app", "role.name", "app\n", "a" * 64):
        with pytest.raises(ValidationError):
            StorageConfig(postgres_rls_role=invalid)
    ddl = (SQL / "002_rls.sql").read_text()
    assert ddl == postgres_rls_ddl()
    assert set(RLS_TABLES) == _TENANT_TABLES
    for table in _TENANT_TABLES:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;" in ddl
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;" in ddl
        guard = ddl.split(f"deltarag_rls_tenant ON {table} AS RESTRICTIVE\n")[1].split(";")[0]
        using, check = guard.split("WITH CHECK")
        assert using.strip().removeprefix("USING") == check.rstrip()
        assert "current_setting('app.rls_bypass', true)" in guard
    assert "NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL" in ddl


class FakeConnection:
    def __init__(self, status, *, superuser=False):
        self.info = SimpleNamespace(transaction_status=status.IDLE)
        self.status = status
        self.calls = []
        self.autocommit = False
        self.superuser = superuser

    async def set_autocommit(self, value):
        assert self.info.transaction_status == self.status.IDLE
        self.autocommit = value
        self.calls.append(("autocommit", value))

    async def execute(self, query, params=None):
        query = query if isinstance(query, str) else query.as_string()
        self.calls.append((query, params))
        if not self.autocommit:
            self.info.transaction_status = self.status.INTRANS
        return self

    async def fetchone(self):
        if self.calls[-1][0] == "SELECT to_regclass('collections') AS base_table":
            return {"base_table": "collections"}
        return {"rolname": "postgres", "rolsuper": self.superuser, "rolbypassrls": False}

    async def fetchall(self):
        assert "FROM schema_migrations" in self.calls[-1][0]
        return []

    async def commit(self):
        self.calls.append("commit")
        self.info.transaction_status = self.status.IDLE

    async def rollback(self):
        self.calls.append("rollback")
        self.info.transaction_status = self.status.IDLE

    async def close(self):
        self.calls.append("close")


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def connection(self):
        yield self.conn


async def test_pool_binds_role_and_cleans_before_return_after_aborted_transaction():
    from psycopg.pq import TransactionStatus

    from deltarag.storage.postgres import PostgresStorage

    conn = FakeConnection(TransactionStatus)
    storage = PostgresStorage("", rls_enabled=True, rls_role="DeltaRAG_app")
    storage._pool = FakePool(conn)
    set_gucs = "SELECT set_config('app.tenant_id', %s, false), set_config('app.rls_bypass', %s, false)"
    reset_gucs = "RESET app.tenant_id; RESET app.rls_bypass"
    with tenant_scope("tenant_a"), pytest.raises(RuntimeError, match="statement failed"):
        async with storage.acquire_connection() as borrowed:
            borrowed.info.transaction_status = TransactionStatus.INERROR
            raise RuntimeError("statement failed")
    async with tenant_scope("tenant_b"), storage.acquire_connection():
        await conn.execute("UPDATE sample")
    async with storage.acquire_connection():
        pass
    async with system_rls_bypass("dispatch"), storage.acquire_connection():
        pass

    setup = [("autocommit", True), ('SET ROLE "DeltaRAG_app"', None)]
    cleanup = [("autocommit", True), (reset_gucs, None), ("RESET ROLE", None), ("autocommit", False)]
    assert conn.calls == [
        *setup, (set_gucs, ("tenant_a", "off")), ("autocommit", False), "rollback", *cleanup,
        *setup, (set_gucs, ("tenant_b", "off")), ("autocommit", False),
        ("UPDATE sample", None), "commit", *cleanup,
        *setup, (set_gucs, ("", "off")), ("autocommit", False), *cleanup,
        *setup, (set_gucs, ("", "on")), ("autocommit", False), *cleanup,
    ]


async def test_superuser_warning_is_visible_in_health(tmp_path, caplog):
    from psycopg.pq import TransactionStatus

    cfg = DeltaRAGConfig(storage=StorageConfig(
        backend="postgres", postgres_rls_enabled=True, cas_dir=str(tmp_path / "blobs"),
    ))
    service = DeltaRAGService(cfg)
    conn = FakeConnection(TransactionStatus, superuser=True)
    service.storage._pool = FakePool(conn)
    await service.storage._initialize_schema()
    health = await service.health()
    assert health.status == "degraded"
    assert health.extra["rls_enforced"] is False
    assert "SUPERUSER or BYPASSRLS" in health.extra["rls_warning"]
    assert "DELTARAG_POSTGRES_RLS_ROLE" in caplog.text
    service.storage.rls_role = "configured_app"
    with pytest.raises(RuntimeError, match="SUPERUSER or BYPASSRLS"):
        await service.storage._initialize_schema()


async def test_fastapi_request_tenant_survives_dependency_and_resets(tmp_path, monkeypatch):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    service = DeltaRAGService(cfg)
    app = create_app(service)
    access = RequestAccess(service)

    async def get_status(token):
        assert current_tenant_context() == _EMPTY
        await asyncio.sleep(0)
        if token not in {"tenant_a", "tenant_b"}:
            return {"initialized": True, "current_user": None}
        return {
            "initialized": True, "active_tenant": {"tenant_id": token},
            "current_user": {"role": "admin", "user_id": token},
        }

    async def dep(request: Request):
        return await access.resolve_tenant_context(request, required_permission="docs:read")

    @app.get("/rls-probe")
    async def probe(auth=Depends(dep)):
        await asyncio.sleep(0)
        return {"authorized": auth[1], "context": current_tenant_context()}

    monkeypatch.setattr(service.rbac, "get_status", get_status)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        with tenant_scope("outer"):
            for result, tenant in zip(
                await asyncio.gather(*(
                    client.get("/rls-probe", headers={"Authorization": f"Bearer {t}", "X-Tenant": "forged"})
                    for t in ("tenant_a", "tenant_b")
                )),
                ("tenant_a", "tenant_b"), strict=True,
            ):
                assert result.json() == {"authorized": tenant, "context": [tenant, False, ""]}
            assert (await client.get("/rls-probe")).status_code == 401
            assert current_tenant_context() == ("outer", False, "")
    assert current_tenant_context() == _EMPTY


async def _seed_workspace(storage, tenant):
    with tenant_scope(tenant):
        collection = await storage.create_collection(tenant, "mock", "mock", 1024, tenant_id=tenant)
        async with storage.acquire_connection() as conn:
            cid, lid, anchor = collection.collection_id, uuid4(), uuid4()
            await conn.execute(
                "INSERT INTO doc_lineages(lineage_id,collection_id,external_id,title) VALUES (%s,%s,%s,%s)",
                (lid, cid, tenant, tenant),
            )
            version = await (
                await conn.execute(
                    "INSERT INTO doc_versions(lineage_id,version) VALUES (%s,1) RETURNING version_id",
                    (lid,),
                )
            ).fetchone()
            await conn.execute(
                "INSERT INTO doc_version_attributes(version_id,attr_key,value_text,value_kind) "
                "VALUES (%s,'department',%s,'keyword')",
                (version["version_id"], tenant),
            )
            for table in ("chunks_active", "chunks_staged", "chunks_history"):
                await conn.execute(
                    f"INSERT INTO {table}(chunk_id,collection_id,lineage_id,anchor_id,version,"
                    "modality,exact_hash,valid_period,tx_period) VALUES "
                    "(%s,%s,%s,%s,1,'text',%s,tstzrange(now(),NULL),tstzrange(now(),NULL))",
                    (uuid4(), cid, lid, anchor, tenant),
                )
            statements = (
                ("doc_version_chunks(lineage_id,version,chunk_id,anchor_id,modality,exact_hash)",
                 "%s,1,%s,%s,'text',%s", (lid, uuid4(), anchor, tenant)),
                ("chunk_lineage_edges(collection_id,lineage_id,version,parent_chunk_id,child_chunk_id,relation_type,similarity)",
                 "%s,%s,1,%s,%s,'modified',1", (cid, lid, uuid4(), uuid4())),
                ("cross_ref_edges(collection_id,lineage_id,version,source_chunk_id,target_ref_text,ref_type)",
                 "%s,%s,1,%s,%s,'internal_section'", (cid, lid, uuid4(), tenant)),
                ("toc_node_vectors(collection_id,lineage_id,version,section_path,title,level)",
                 "%s,%s,1,%s,%s,1", (cid, lid, tenant, tenant)),
                ("embedding_jobs(job_id,dedup_key,collection_id,lineage_id,version,embedding_spec)",
                 "%s,%s,%s,%s,1,'mock'", (tenant, tenant, cid, lid)),
                ("ingest_jobs(job_id,collection_id,external_id,title,source_filename,payload_uri,enqueued_at,updated_at)",
                 "%s,%s,%s,%s,'doc.md','test',now(),now()", (tenant, cid, tenant, tenant)),
                ("chat_conversations(conversation_id,tenant_id)", "%s,%s", (tenant, tenant)),
                ("chat_messages(message_id,conversation_id,role)", "%s,%s,'user'", (tenant, tenant)),
                ("conversation_shares(token,conversation_id,tenant_id)", "%s,%s,%s", (tenant, tenant, tenant)),
                ("api_keys(key_id,name,key_hash,prefix,tenant_id)", "%s,%s,%s,'dr',%s", (tenant,) * 4),
                ("usage_events(event_id,tenant_id,source)", "%s,%s,'test'", (tenant, tenant)),
                ("blob_acl(blob_uri,resource_kind,resource_id,tenant_id)", "%s,'test',%s,%s", (tenant,) * 3),
                ("system_settings(key)", "%s", (f"settings:v1:workspace:{tenant}:policy",)),
                ("document_write_leases(collection_id,external_id,token,lease_until)",
                 "%s,%s,%s,now()", (cid, tenant, tenant)),
            )
            for columns, values, params in statements:
                await conn.execute(f"INSERT INTO {columns} VALUES ({values})", params)
    return cid, lid


@pytest.mark.skipif(os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1", reason="Requires live PostgreSQL")
async def test_live_postgres_rls_physical_isolation():
    import psycopg
    from psycopg.conninfo import make_conninfo

    from deltarag.storage.postgres import PostgresStorage

    dsn = os.environ["DELTARAG_TEST_POSTGRES_DSN"]
    database = f"rls_{uuid4().hex}"
    test_dsn = make_conninfo(dsn, dbname=database)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(f"CREATE DATABASE {database}")
        created_role = False
        storage = PostgresStorage(
            test_dsn, rls_enabled=True, rls_role="deltarag_app", pool_min_size=1, pool_max_size=1,
        )
        try:
            role = await admin.execute("SELECT 1 FROM pg_roles WHERE rolname = 'deltarag_app'")
            if await role.fetchone() is None:
                await admin.execute("CREATE ROLE deltarag_app NOLOGIN NOSUPERUSER NOBYPASSRLS")
                created_role = True
            async with await psycopg.AsyncConnection.connect(test_dsn, autocommit=True) as conn:
                await conn.execute((SQL / "001_init.sql").read_text())
            await storage.init()
            async with await psycopg.AsyncConnection.connect(test_dsn) as conn:
                await conn.execute("GRANT USAGE ON SCHEMA public TO deltarag_app")
                await conn.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO deltarag_app")
                await conn.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO deltarag_app")
                await conn.execute((SQL / "002_rls.sql").read_text())
            assert storage.rls_enforced
            first = await _seed_workspace(storage, "tenant_a")
            second = await _seed_workspace(storage, "tenant_b")
            await _assert_live_rls(storage, first, second, psycopg.errors.InsufficientPrivilege)
        finally:
            await storage.close()
            await admin.execute(f"DROP DATABASE {database}")
            if created_role:
                await admin.execute("DROP ROLE deltarag_app")


async def _assert_live_rls(storage, first, second, denied):
    pids = set()
    for tenant, (cid, lineage) in (("tenant_a", first), ("tenant_b", second), ("tenant_a", first)):
        async with tenant_scope(tenant), storage.acquire_connection() as conn:
            role = await (await conn.execute("SELECT current_user AS role, pg_backend_pid() AS pid")).fetchone()
            assert role["role"] == "deltarag_app"
            pids.add(role["pid"])
            for table in _TENANT_TABLES:
                rows = await (await conn.execute(f"SELECT * FROM {table}")).fetchall()
                assert len(rows) == 1, table
                row = rows[0]
                assert row.get("tenant_id", tenant) == tenant
                assert str(row.get("collection_id", cid)) == cid
                if table != "ingest_jobs":
                    assert str(row.get("lineage_id", lineage)) == str(lineage)
                assert row.get("conversation_id", tenant) == tenant
                if table == "system_settings":
                    assert row["key"] == f"settings:v1:workspace:{tenant}:policy"
    with tenant_scope("tenant_a"):
        for stmt, params in (
            ("INSERT INTO collections(name,tenant_id,embed_provider,embed_model) VALUES ('wrong','tenant_b','mock','mock')", ()),
            ("UPDATE collections SET tenant_id='tenant_b'", ()),
            ("INSERT INTO chat_messages(message_id,conversation_id,role) VALUES ('wrong','tenant_b','user')", ()),
            ("UPDATE chunks_active SET lineage_id=%s", (second[1],)),
            ("INSERT INTO system_settings(key) VALUES ('settings:v1:workspace:tenant_b:policy2')", ()),
        ):
            with pytest.raises(denied):
                async with storage.acquire_connection() as conn:
                    await conn.execute(stmt, params)
        async with storage.acquire_connection() as conn:
            result = await conn.execute("UPDATE collections SET description='wrong' WHERE collection_id=%s", (second[0],))
            assert result.rowcount == 0
    async with storage.pool.connection() as conn:
        reset = await (await conn.execute("""
            SELECT current_user = session_user AND
                   NULLIF(current_setting('app.tenant_id', true), '') IS NULL AND
                   NULLIF(current_setting('app.rls_bypass', true), '') IS NULL AS clean
        """)).fetchone()
        assert reset["clean"]
    async with storage.acquire_connection() as conn:
        pids.add((await (await conn.execute("SELECT pg_backend_pid() AS pid")).fetchone())["pid"])
        for table in _TENANT_TABLES:
            assert await (await conn.execute(f"SELECT * FROM {table}")).fetchall() == [], table
    assert len(pids) == 1


async def test_settings_and_cas_maintenance_bind_correct_rls_scopes(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from deltarag.models import SystemSettingsUpdateRequest

    svc = DeltaRAGService(DeltaRAGConfig(storage={
        "sqlite_path": str(tmp_path / "test.db"), "cas_dir": str(tmp_path / "blobs"),
    }))
    await svc.start()
    try:
        async def list_collections():
            tenant, bypass, _ = current_tenant_context()
            assert (tenant is not None) != bypass
            return []

        async def shared_acl(_uri):
            assert current_tenant_context().bypass
            return [{"tenant_id": "another-workspace"}]

        monkeypatch.setattr(svc.storage, "list_collections", list_collections)
        monkeypatch.setattr(svc.storage, "list_blob_acls", shared_acl)
        monkeypatch.setattr(svc.storage, "delete_collection", AsyncMock(return_value=["blobs/shared.png"]))
        await svc.update_settings(
            SystemSettingsUpdateRequest(model_profiles=[]), warning_tenant_id="active-workspace",
        )
        with tenant_scope("active-workspace"):
            assert await svc.delete_collection("kb") == 0
            assert current_tenant_context().tenant_id == "active-workspace"
    finally:
        await svc.stop()
