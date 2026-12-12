"""A v0.2.9-shaped database must open under v0.3.0 without losing stock data.

The fixture is built with the current schema, then the v0.3.0-only personal
workspace and IM workspace binding are removed so startup runs the same
backfill an in-place upgrade runs.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
from pathlib import Path

import httpx
import pytest

from deltarag.auth import RBAC_STATE_KEY
from deltarag.config import DeltaRAGConfig
from deltarag.connectors.capabilities import provider_catalog
from deltarag.engine.api_keys import generate_key as mint_key
from deltarag.engine.service import DeltaRAGService
from deltarag.im_channels import IM_STATE_KEY, UNBOUND_WORKSPACE_DETAIL
from deltarag.interfaces.api import create_app
from deltarag.providers.mock import MockMultimodalEmbedder
from deltarag.storage.tenant_context import tenant_scope


def _service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "upgrade.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


def _client(svc: DeltaRAGService) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://test")


def _stored_vectors(path: Path) -> list[tuple]:
    query = """
        SELECT partition, chunk_id, version, exact_hash, embed_status, embedding
        FROM (
            SELECT 'active' AS partition, chunk_id, version, exact_hash, embed_status, embedding FROM chunks_active
            UNION ALL
            SELECT 'staged', chunk_id, version, exact_hash, embed_status, embedding FROM chunks_staged
            UNION ALL
            SELECT 'history', chunk_id, version, exact_hash, embed_status, embedding FROM chunks_history
        )
        ORDER BY partition, chunk_id
    """
    with sqlite3.connect(path) as connection:
        rows = connection.execute(query).fetchall()
        jobs = connection.execute(
            "SELECT job_id, status, chunk_id, exact_hash FROM embedding_jobs ORDER BY job_id"
        ).fetchall()
    vectors = [
        (partition, chunk_id, version, exact_hash, status, hashlib.sha256(blob).hexdigest() if blob else "")
        for partition, chunk_id, version, exact_hash, status, blob in rows
    ]
    return [("vectors", tuple(vectors)), ("jobs", tuple(jobs))]


async def _chunk_fingerprint(svc: DeltaRAGService) -> list[tuple]:
    with tenant_scope("default"):
        lineage = await svc.get_document_by_external_id("default", "handbook.md")
        assert lineage is not None
        versions = await svc.list_versions(lineage.lineage_id, collection_name="default")
        rows = []
        for version in versions:
            chunks = await svc.storage.get_chunks_for_version(lineage.lineage_id, version.version)
            rows.append((
                version.version,
                tuple(sorted(
                    (chunk.chunk_id, chunk.version, chunk.modality, chunk.text_content)
                    for chunk in chunks
                )),
            ))
        messages = await svc.storage.list_chat_messages("conv_legacy")
    return [("versions", tuple(item[0] for item in rows)), *rows, ("chat", tuple(item["content"] for item in messages))]


def _strip_personal_homes(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        raw = connection.execute(
            "SELECT value_json FROM system_settings WHERE key = ?",
            (RBAC_STATE_KEY,),
        ).fetchone()[0]
        state = json.loads(raw)
        drop = {
            tenant["tenant_id"]
            for tenant in state["tenants"]
            if tenant.get("plan") == "personal" and tenant["tenant_id"] != "default"
        }
        assert drop
        state["tenants"] = [tenant for tenant in state["tenants"] if tenant["tenant_id"] not in drop]
        for user in state["users"]:
            if user.get("home_tenant_id") not in drop:
                continue
            user.pop("home_tenant_id", None)
            user["tenant_ids"] = [tid for tid in user.get("tenant_ids") or [] if tid not in drop]
            user["tenant_roles"] = {
                tid: role for tid, role in (user.get("tenant_roles") or {}).items() if tid not in drop
            }
            if user.get("tenant_id") in drop:
                user["tenant_id"] = user["tenant_ids"][0]
        connection.execute(
            "UPDATE system_settings SET value_json = ? WHERE key = ?",
            (json.dumps(state), RBAC_STATE_KEY),
        )
        connection.commit()
    return drop


@pytest.mark.asyncio
async def test_v029_stock_survives_v030_startup(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    db_path = Path(svc.cfg.storage.sqlite_path)
    await svc.start()
    archive_id = ""
    removed_homes: set[str] = set()
    try:
        async with _client(svc) as client:
            registered = await client.post("/api/v1/auth/register", json={
                "email": "owner@example.com",
                "username": "owner",
                "password": "password123",
                "accept_terms": True,
                "terms_version": "2026-12-06",
            })
            assert registered.status_code == 200, registered.text
            admin = (await client.get("/api/v1/auth/status")).json()["current_user"]
        alice, _token = await svc.rbac.register(
            email="alice@example.com", username="alice", password="password123",
        )
        archive = await svc.rbac.create_tenant(name="Archive", plan="team", owner_user_id=admin["user_id"])
        archive_id = archive["tenant_id"]
        await svc.rbac.update_user(
            alice["user_id"],
            tenant_ids=[alice["home_tenant_id"], "default", archive_id],
            tenant_roles={
                alice["home_tenant_id"]: "admin",
                "default": "member",
                archive_id: "viewer",
            },
        )
        first = await svc.upsert_text(
            collection_name="default",
            external_id="handbook.md",
            title="Handbook",
            text_content="# Rates\n\nThe 2024 support rate is 40.\n",
        )
        second = await svc.upsert_text(
            collection_name="default",
            external_id="handbook.md",
            title="Handbook",
            text_content="# Rates\n\nThe 2025 support rate is 55.\n",
        )
        assert first.version == 1 and second.version == 2
        with tenant_scope("default"):
            await svc.storage.create_conversation(
                conversation_id="conv_legacy",
                collection_name="default",
                title="Billing thread",
                tenant_id="default",
                owner_user_id=alice["user_id"],
            )
            await svc.storage.append_chat_message(
                message_id="msg_legacy",
                conversation_id="conv_legacy",
                role="user",
                content="Where is the 2024 rate?",
            )
        plaintext, digest, prefix = mint_key()
        await svc.storage.create_api_key(
            key_id="key_legacy",
            name="Legacy wildcard",
            key_hash=digest,
            prefix=prefix,
            tenant_id="default",
            created_by=alice["user_id"],
            scopes=["*"],
        )

        # Simulate a pre-encryption channel row, bypassing current write helpers.
        record = {
            "channel_id": "im_legacy",
            "platform": "telegram",
            "name": "Legacy bot",
            "mode": "webhook",
            "enabled": True,
            "collection_name": "default",
            "locale": "en",
            "owner_user_id": alice["user_id"],
            "credentials": {"bot_token": "123456:legacy", "secret_token": "legacy-secret"},
            "created_at": "2026-12-01T00:00:00+00:00",
        }
        await svc.storage.put_setting(IM_STATE_KEY, {"channels": [record]})
        before_chunks = await _chunk_fingerprint(svc)
        before_vectors = _stored_vectors(db_path)
        assert any(item[5] for item in before_vectors[0][1])
    finally:
        await svc.stop()

    removed_homes = _strip_personal_homes(db_path)
    upgraded = _service(tmp_path)
    calls = {"n": 0}
    original = MockMultimodalEmbedder.embed_items

    async def _count_embeds(self, items):
        calls["n"] += len(items)
        return await original(self, items)

    MockMultimodalEmbedder.embed_items = _count_embeds
    try:
        await upgraded.start()
    finally:
        MockMultimodalEmbedder.embed_items = original
    try:
        assert calls["n"] == 0
        assert await _chunk_fingerprint(upgraded) == before_chunks
        assert _stored_vectors(db_path) == before_vectors
        async with _client(upgraded) as client:
            owner = await client.post("/api/v1/auth/login", json={
                "email": "owner@example.com", "password": "password123",
            })
            assert owner.status_code == 200, owner.text
            owner_user = (await client.get("/api/v1/auth/status")).json()["current_user"]
            assert owner_user["role"] == "admin"
            assert archive_id in owner_user["tenant_ids"]
            assert owner_user["tenant_roles"][archive_id] == "admin"

        async with _client(upgraded) as client:
            signed_in = await client.post("/api/v1/auth/login", json={
                "email": "alice@example.com", "password": "password123",
            })
            assert signed_in.status_code == 200, signed_in.text
            user = (await client.get("/api/v1/auth/status")).json()["current_user"]
            assert user["role"] == "member"
            assert user["home_tenant_id"]
            assert user["home_tenant_id"] not in removed_homes
            assert user["tenant_roles"][user["home_tenant_id"]] == "admin"
            assert user["tenant_roles"]["default"] == "member"
            assert user["tenant_roles"][archive_id] == "viewer"
            assert removed_homes.isdisjoint(user["tenant_ids"])
            saved, _ = await upgraded.storage.get_setting(IM_STATE_KEY)
            assert "123456:legacy" not in str(saved) and "legacy-secret" not in str(saved)
            assert upgraded.secret_box.decrypt(saved["channels"][0]["credentials"]["bot_token"]) == "123456:legacy"
            channels = (await client.get("/api/v1/im/channels")).json()
            legacy = next(item for item in channels if item["channel_id"] == "im_legacy")
            assert legacy["workspace_bound"] is False
            assert legacy["action_required"] == UNBOUND_WORKSPACE_DETAIL
            tested = await client.post("/api/v1/im/channels/im_legacy/test")
            assert tested.status_code == 409
            assert tested.json()["detail"] == UNBOUND_WORKSPACE_DETAIL
            callback = await client.post("/api/v1/im/callback/im_legacy", json={"update_id": 1})
            assert callback.status_code == 409
            rebound = await client.put("/api/v1/im/channels/im_legacy", json={
                "platform": "telegram",
                "name": "Legacy bot",
                "mode": "webhook",
                "enabled": True,
                "collection_name": "default",
                "locale": "en",
                "credentials": {},
            })
            assert rebound.status_code == 200, rebound.text
            assert rebound.json()["workspace_bound"] is True
            assert rebound.json()["action_required"] == ""

            headers = {"Authorization": f"Bearer {plaintext}"}
            found = await client.post(
                "/api/v1/tools/search",
                headers=headers,
                json={"collection": "default", "query": "2025 support rate"},
            )
            assert found.status_code == 200, found.text
            assert any("55" in hit["text"] or "55" in str(hit) for hit in found.json()["results"])
            purged = await client.delete(
                "/api/v1/tools/documents",
                headers=headers,
                params={"collection": "default", "external_id": "handbook.md", "hard_delete": True},
            )
            assert purged.status_code == 403
            assert "no longer has the required access" in purged.json()["detail"]
        with tenant_scope("default"):
            lineage = await upgraded.get_document_by_external_id("default", "handbook.md")
        assert lineage is not None and lineage.current_version == 2
    finally:
        await upgraded.stop()


def test_unverified_connectors_are_marked_beta() -> None:
    maturity = {item["id"]: item["maturity"] for item in provider_catalog()["providers"]}
    assert maturity["github"] == "ga"
    assert maturity["google_drive"] == "beta"
    assert maturity["microsoft_graph"] == "beta"
    assert maturity["notion"] == "beta"
    assert maturity["feishu"] == "beta"
    assert maturity["confluence"] == "beta"


def _postgres_reachable(dsn: str) -> bool:
    if "://" not in dsn:
        return False
    hostport = dsn.split("@", 1)[-1].split("/", 1)[0]
    host, _, port = hostport.partition(":")
    try:
        with socket.create_connection((host or "127.0.0.1", int(port or "5432")), timeout=0.3):
            return True
    except OSError:
        return False


@pytest.mark.asyncio
async def test_v029_upgrade_on_postgres_when_available(tmp_path: Path) -> None:
    dsn = os.getenv(
        "DELTARAG_TEST_POSTGRES_DSN",
        "postgresql://deltarag:deltarag@127.0.0.1:55432/deltarag",
    )
    if not _postgres_reachable(dsn):
        pytest.skip("PostgreSQL is not accepting connections")
    import psycopg

    name = "upg_" + os.urandom(4).hex()
    admin = dsn.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    upgraded_dsn = dsn.rsplit("/", 1)[0] + f"/{name}"
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "postgres"
    cfg.storage.postgres_dsn = upgraded_dsn
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.rbac.register(email="owner@example.com", username="owner", password="password123")
        alice, _token = await svc.rbac.register(
            email="alice@example.com", username="alice", password="password123",
        )
        archive = await svc.rbac.create_tenant(name="Archive", plan="team", owner_user_id=None)
        await svc.rbac.update_user(
            alice["user_id"],
            tenant_ids=[alice["home_tenant_id"], "default", archive["tenant_id"]],
            tenant_roles={
                alice["home_tenant_id"]: "admin",
                "default": "member",
                archive["tenant_id"]: "viewer",
            },
        )
        await svc.upsert_text(
            collection_name="default",
            external_id="handbook.md",
            title="Handbook",
            text_content="# Rates\n\nThe 2024 support rate is 40.\n",
        )
        await svc.upsert_text(
            collection_name="default",
            external_id="handbook.md",
            title="Handbook",
            text_content="# Rates\n\nThe 2025 support rate is 55.\n",
        )
        home = alice["home_tenant_id"]
    finally:
        await svc.stop()

    with psycopg.connect(upgraded_dsn, autocommit=True) as connection:
        raw = connection.execute(
            "SELECT value_json FROM system_settings WHERE key = %s",
            (RBAC_STATE_KEY,),
        ).fetchone()[0]
        state = raw if isinstance(raw, dict) else json.loads(raw)
        state["tenants"] = [tenant for tenant in state["tenants"] if tenant["tenant_id"] != home]
        for user in state["users"]:
            if user.get("home_tenant_id") != home:
                continue
            user.pop("home_tenant_id", None)
            user["tenant_ids"] = [tid for tid in user.get("tenant_ids") or [] if tid != home]
            user["tenant_roles"] = {
                tid: role for tid, role in (user.get("tenant_roles") or {}).items() if tid != home
            }
            if user.get("tenant_id") == home:
                user["tenant_id"] = user["tenant_ids"][0] if user["tenant_ids"] else "default"
        connection.execute(
            "UPDATE system_settings SET value_json = %s::jsonb WHERE key = %s",
            (json.dumps(state), RBAC_STATE_KEY),
        )
        before = connection.execute(
            "SELECT COUNT(*) FROM embedding_jobs"
        ).fetchone()[0]

    restarted = DeltaRAGService(cfg)
    await restarted.start()
    try:
        with tenant_scope("default"):
            lineage = await restarted.get_document_by_external_id("default", "handbook.md")
            assert lineage is not None and lineage.current_version == 2
        stored, _stamp = await restarted.storage.get_setting(RBAC_STATE_KEY)
        alice_row = next(item for item in stored["users"] if item["email"] == "alice@example.com")
        assert alice_row["role"] == "member"
        assert alice_row["home_tenant_id"] and alice_row["home_tenant_id"] != home
        assert alice_row["tenant_roles"][alice_row["home_tenant_id"]] == "admin"
        assert alice_row["tenant_roles"]["default"] == "member"
        assert alice_row["tenant_roles"][archive["tenant_id"]] == "viewer"
        assert archive["tenant_id"] in {tenant["tenant_id"] for tenant in stored["tenants"]}
        with psycopg.connect(upgraded_dsn) as connection:
            after = connection.execute("SELECT COUNT(*) FROM embedding_jobs").fetchone()[0]
        assert after == before
    finally:
        await restarted.stop()
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (name,),
            )
            connection.execute(f'DROP DATABASE "{name}"')
