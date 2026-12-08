from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.requests import Request
from test_usage_api_interop import _make_service, _register_admin

from deltarag.config import StorageConfig
from deltarag.engine.demo_mode import client_ip_from_request
from deltarag.interfaces.api import create_app
from deltarag.interfaces.routers import documents
from deltarag.models import SystemSettingsUpdateRequest
from deltarag.storage.adapters import inspect_infrastructure_readiness
from deltarag.storage.postgres import PostgresStorage


def _client(svc):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://test")


async def _viewer(svc):
    user, token = await svc.rbac.register(
        email="viewer@example.com", username="viewer", password="testpassword",
    )
    await svc.rbac.update_user(user["user_id"], role="viewer", tenant_ids=["default"])
    await svc.rbac.switch_tenant(token, "default")
    return user, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_writes_require_workspace_permission_for_missing_collection(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        async with _client(svc) as client:
            await _register_admin(client)
            viewer, headers = await _viewer(svc)
            body = {"external_id": "new.md", "content": "# Guide\n\nA document for testing."}
            path = "/api/v1/collections"
            assert (await client.post(f"{path}/missing/documents/upsert-text", json=body, headers=headers)).status_code == 403
            assert await svc.get_collection("missing") is None
            await svc.rbac.set_collection_access(
                name="default", tenant_id="default", mode="custom", grants={viewer["user_id"]: "write"},
            )
            assert (await client.post(f"{path}/default/documents/upsert-text", json=body, headers=headers)).status_code == 200

            monkeypatch.setattr(documents, "MAX_DOCUMENT_UPLOAD_BYTES", 4)
            for endpoint in ("upsert-file", "upsert-file-async"):
                url = f"{path}/default/documents/{endpoint}"
                assert (await client.post(url, files={"file": ("doc.txt", b"12345")})).status_code == 413
            svc.cfg.demo.enabled = True
            base = f"{path}/default"
            assert (await client.post(f"{base}/documents/upsert-text", json=body)).status_code == 403
            for endpoint in ("upsert-file", "upsert-file-async"):
                assert (await client.post(f"{base}/documents/{endpoint}", files={"file": ("d.txt", b"x")})).status_code == 403
            assert (await client.delete(f"{base}/documents/new.md")).status_code == 403
            assert (await client.post(f"{base}/seed-demo")).status_code == 403
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_system_admin_gate_and_blob_acl(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        async with _client(svc) as client:
            infra = "/api/v1/system/infrastructure"
            probe = "/api/v1/system/health?probe=true"
            health = await client.get("/api/v1/system/health")
            assert health.status_code == 200
            assert all(not provider["base_url"] for provider in health.json()["providers"])
            for endpoint in (infra, probe):
                assert (await client.get(endpoint)).status_code == 401
            await _register_admin(client)
            viewer, headers = await _viewer(svc)
            assert (await client.get("/api/v1/system/health", headers=headers)).status_code == 200
            assert (await client.get(probe, headers=headers)).status_code == 403
            assert (await client.get(infra, headers=headers)).status_code == 403
            await svc.rbac.update_user(viewer["user_id"], tenant_roles={"default": "admin"})
            assert (await client.get(infra, headers=headers)).status_code == 403
            await svc.rbac.update_user(viewer["user_id"], tenant_roles={})
            assert (await client.get(infra)).status_code == 200
            col = await svc.get_collection("default")
            await svc.rbac.set_collection_access(name=col.name, tenant_id=col.tenant_id, mode="custom", grants={})
            receipt = (await svc.seed_demo("default"))[-1]
            doc_uri = next(event.blob_uri for event in receipt.events if event.blob_uri)
            editor_uri, _, _ = svc.cas.put_bytes(b"<svg/>", ext=".svg")
            await svc.storage.add_blob_acl(
                blob_uri=editor_uri, resource_kind="editor_image",
                resource_id=f"{col.collection_id}:{viewer['user_id']}",
                tenant_id=col.tenant_id, owner_user_id=viewer["user_id"],
            )
            for uri in (doc_uri, editor_uri):
                assert (await client.get(f"/{uri}", headers=headers)).status_code == 404
            await svc.rbac.set_collection_access(
                name=col.name, tenant_id=col.tenant_id, mode="custom", grants={viewer["user_id"]: "read"},
            )
            assert (await client.get(f"/{doc_uri}", headers=headers)).status_code == 200
            result = await client.get(f"/{editor_uri}", headers=headers)
            assert result.status_code == 200
            assert result.headers["content-security-policy"] == "default-src 'none'; sandbox"
            assert result.headers["x-content-type-options"] == "nosniff"
            assert (await client.get(f"/{editor_uri}")).status_code == 404
            await svc.storage.add_blob_acl(
                blob_uri=doc_uri, resource_kind="avatar", resource_id="another-workspace-avatar",
                tenant_id="another-workspace", owner_user_id="another-user",
            )
            await svc.delete_document(collection_name="default", external_id=receipt.external_id, hard_delete=True)
            assert svc.cas.read_bytes(doc_uri) is not None
            assert (await client.get(f"/{doc_uri}", headers=headers)).status_code == 404
            assert (await client.get(probe)).status_code == 200
            client.cookies.clear()
            assert (await client.get(infra)).status_code == 401
            assert (await client.get(probe)).status_code == 401
    finally:
        await svc.stop()


def test_credentials_are_removed_from_infrastructure_output():
    cfg = StorageConfig(
        postgres_dsn="postgresql://private-user:p%40ss@postgres:5432/db?password=second-secret",
        redis_url="rediss://cache-user:private-secret@[::1]:6379/1",
    )
    items = inspect_infrastructure_readiness(cfg)
    assert items[0]["endpoint"] == "postgresql://postgres:5432"
    assert items[-1]["endpoint"] == "rediss://[::1]:6379"
    assert "secret" not in json.dumps(items)
    cfg.postgres_dsn = "host=postgres user=private-user password=private-secret"
    assert inspect_infrastructure_readiness(cfg)[0]["endpoint"] == ""


@pytest.mark.asyncio
async def test_reset_attempts_and_disabled_account(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        async with _client(svc) as client:
            await _register_admin(client)
            viewer, _headers = await _viewer(svc)
            _, correct = await svc.rbac.request_password_code("viewer")
            monkeypatch.setattr(
                "deltarag.interfaces.routers.identity.load_identity",
                AsyncMock(return_value={"smtp": {"enabled": True, "allow_password_reset": True}}),
            )
            url = "/api/v1/auth/password-reset/confirm"
            wrong = "000000" if correct != "000000" else "000001"
            for _ in range(5):
                response = await client.post(url, json={"account": "viewer", "code": wrong})
                assert response.status_code == 400
            response = await client.post(url, json={"account": "viewer", "code": correct})
            assert response.status_code == 400
            assert "expired" in response.text
            await svc.rbac.update_user(viewer["user_id"], is_active=False)
            response = await client.post(url, json={"account": "viewer", "code": correct})
            assert response.status_code == 403
    finally:
        await svc.stop()


def test_forwarding_requires_trusted_direct_peer(monkeypatch):
    req = Request({
        "type": "http", "client": ("192.0.2.10", 1234),
        "headers": [(b"x-forwarded-for", b"203.0.113.1, 203.0.113.2, 192.0.2.11")],
    })
    monkeypatch.delenv("DELTARAG_TRUSTED_PROXY_IPS", raising=False)
    assert client_ip_from_request(req) == "192.0.2.10"
    monkeypatch.setenv("DELTARAG_TRUSTED_PROXY_IPS", "192.0.2.10, 192.0.2.11")
    assert client_ip_from_request(req) == "203.0.113.2"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai_compat", "jina", "vllm", "ollama", "dashscope", "mock"])
async def test_postgres_dimension_guard_for_all_providers(tmp_path, provider):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        svc.cfg.storage.backend = "postgres"
        with pytest.raises(ValueError, match="up to 1024"):
            await svc.update_settings(SystemSettingsUpdateRequest(embedding={
                "provider": provider, "model": "test", "base_url": "https://example.com/v1", "dimensions": 1536,
            }))
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_bm25_error_degrades_without_losing_dense_results(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="http.md", text_content="HTTP/2 (RFC 9113)")
        monkeypatch.setattr(svc.storage, "bm25_search_active", AsyncMock(side_effect=RuntimeError("lexical error")))
        for query in ("HTTP/2 (RFC 9113)", "error: timeout", "C++"):
            res = await svc.search(collection_name="default", query=query)
            assert res.hits
            assert any(note.code == "lexical_search_failed" for note in res.degradations)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_postgres_literal_bm25_query():
    from contextlib import asynccontextmanager

    conn = AsyncMock()
    conn.execute.return_value.fetchall.return_value = []

    @asynccontextmanager
    async def acquire():
        yield conn

    class Storage:
        acquire_connection = staticmethod(acquire)

    await PostgresStorage.bm25_search_active(
        Storage(), "00000000-0000-0000-0000-000000000001",
        'HTTP/2 (RFC 9113) error: timeout C++ AND "test"',
        as_of_valid=datetime.now(UTC),
    )
    _sql, params = conn.execute.await_args.args
    assert params[2] == params[3] == '"HTTP" OR "2" OR "RFC" OR "9113" OR "error" OR "timeout" OR "C" OR "AND" OR "test"'


def test_full_deployment_includes_enterprise_services(tmp_path):
    plan = subprocess.run(
        ["sh", "scripts/deploy.sh", "--full", "--data-dir", str(tmp_path), "--plan"],
        check=True, capture_output=True, text=True,
    )
    assert "services=app paradedb qdrant rustfs redis" in plan.stdout


def test_full_deployment_upgrades_without_replacing_configured_backends(tmp_path, monkeypatch):
    import os

    docker = tmp_path / "docker"
    docker.write_text(
        '#!/bin/sh\n'
        'case "$*" in\n'
        '  "compose "*" up -d "*) printf "%s\\n" "$*" "$DELTARAG_VECTOR_BACKEND" "$DELTARAG_OBJECT_STORE" "$DELTARAG_CACHE_BACKEND" ;;\n'
        'esac\n'
    )
    docker.chmod(0o755)
    for tool in ("lsof", "nc"):
        port_probe = tmp_path / tool
        port_probe.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        port_probe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("DELTARAG_VECTOR_BACKEND", "embedded")
    monkeypatch.setenv("DELTARAG_OBJECT_STORE", "local")
    monkeypatch.setenv("DELTARAG_CACHE_BACKEND", "memory")
    result = subprocess.run(
        ["sh", "scripts/deploy.sh", "--full", "--latest", "--data-dir", str(tmp_path / "instance")],
        check=True, capture_output=True, text=True,
    )
    assert "-f docker-compose.yml --profile enterprise" in result.stdout
    assert "up -d --no-deps --wait --wait-timeout 180 paradedb qdrant rustfs redis" in result.stdout
    assert "up -d --no-deps --no-build --wait --wait-timeout 180 app" in result.stdout
    assert "embedded\nlocal\nmemory\n" in result.stdout
