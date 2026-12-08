from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import IDENTITY_CONFIG_KEY, load_identity
from deltarag.interfaces.api import create_app
from deltarag.interfaces.request_origin import resolve_request_origin
from deltarag.interfaces.routers import mcp_config

MCP_CONFIG = "/api/v1/system/mcp-config"
IDENTITY = "/api/v1/identity/config"
EXTERNAL = "/api/v1/mcp/external"
ADMIN = {"email": "admin@example.test", "username": "Admin", "password": "password123"}
MCP_FIELDS = {"name": "Workspace MCP", "transport": "http", "url": "https://8.8.8.8/mcp"}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "security.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return DeltaRAGService(cfg)


def _login(client, account):
    response = client.post("/api/v1/auth/login", json=account)
    assert response.is_success, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _setup(client):
    registered = client.post("/api/v1/auth/register", json=ADMIN)
    assert registered.is_success, registered.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {registered.json()['token']}"}


def _create_user(client, admin, role, **fields):
    account = {"email": f"{role}@example.test", "username": f"User {role}", "password": "password123"}
    created = client.post("/api/v1/admin/users", json={**account, "role": role, **fields}, headers=admin)
    assert created.is_success, created.text
    session = _login(client, account)
    client.cookies.clear()
    return session


def test_mcp_config_requires_auth_and_redacts_host_details(service, monkeypatch):
    with TestClient(create_app(service), base_url="http://localhost") as client:
        admin = _setup(client)
        viewer = _create_user(client, admin, "viewer")
        secret_path = "/private/data/host"
        with monkeypatch.context() as patch:
            patch.setattr(mcp_config.Path, "cwd", lambda: mcp_config.Path(secret_path))
            host_view = client.get(MCP_CONFIG, headers=admin)
        assert host_view.json()["project_root"] == secret_path
        assert client.get(MCP_CONFIG).status_code == 401

        def forbidden():
            pytest.fail("Non-admin requested host harness paths")

        with monkeypatch.context() as patch:
            patch.setattr(mcp_config, "_resolve_harness_config_paths", forbidden)
            response = client.get(MCP_CONFIG, headers=viewer)
        assert response.is_success
        body = response.json()
        assert body["project_root"] == "<path-to-DeltaRAG>"
        assert body["shared_db_credentials"] is False
        assert all(not row["can_local_install"] for row in body["harnesses"])
        assert all(row["config_path"].startswith("~/") for row in body["harnesses"] if "config_path" in row)
        assert body["streamable_http"]["mcpServers"]["deltarag"]["url"] == "http://localhost/mcp"
        codex = next(row for row in body["harnesses"] if row["id"] == "codex")
        assert codex["cli_command"] == (
            "codex mcp add deltarag --url http://localhost/mcp --bearer-token-env-var DELTARAG_API_KEY"
        )

        monkeypatch.setenv("DELTARAG_ADMIN_TOKEN", "local-fixture-admin-token")
        assert client.get(MCP_CONFIG, headers={"X-DeltaRAG-Admin-Token": "local-fixture-admin-token"}).is_success


def test_mcp_mutations_require_platform_or_workspace_permission(service):
    with TestClient(create_app(service)) as client:
        assert client.get(EXTERNAL).status_code == 401
        assert client.post("/api/v1/system/mcp-install/cursor").status_code == 401
        admin = _setup(client)
        viewer = _create_user(client, admin, "viewer")
        member = _create_user(client, admin, "member", tenant_roles={"default": "admin"})
        for kind, payload in (
            ("mcp", MCP_FIELDS), ("models", {"name": "Model", "model": "fixture"}),
        ):
            base = f"/api/v1/me/settings/{kind}"
            assert client.post(base, headers=viewer, json=payload).status_code == 403
            assert client.patch(base + "/resource", headers=viewer, json=payload).status_code == 403
            assert client.delete(base + "/resource", headers=viewer).status_code == 403
            assert client.post(base + "/resource/test", headers=viewer).status_code == 403

        other = client.post("/api/v1/tenants", headers=admin, json={"name": "Other workspace"}).json()["tenant_id"]
        policy = client.put(
            "/api/v1/platform/settings/policy", headers=admin, json={"mcp_hosts": ["8.8.8.8"]},
        )
        assert policy.is_success, policy.text
        private = f"/api/v1/workspaces/{other}/settings/mcp"
        created = client.post(private, headers=admin, json=MCP_FIELDS)
        assert created.is_success, created.text
        record = private + "/" + created.json()["id"]
        assert client.get(private, headers=member).status_code == 403
        assert client.post(private, headers=member, json=MCP_FIELDS).status_code == 403
        assert client.patch(record, headers=member, json={"enabled": False}).status_code == 403
        assert client.delete(record, headers=member).status_code == 403
        assert client.post(record + "/test", headers=member).status_code == 403
        assert client.get("/api/v1/workspaces/default/settings/mcp", headers=member).json() == []
        for method, path, body in (
            ("GET", EXTERNAL, None), ("POST", EXTERNAL, MCP_FIELDS),
            ("PATCH", EXTERNAL + "/fixture", {"enabled": False}), ("DELETE", EXTERNAL + "/fixture", None),
            ("POST", EXTERNAL + "/fixture/test", None), ("POST", "/api/v1/system/mcp-install/cursor", None),
        ):
            assert client.request(method, path, json=body, headers=member).status_code == 403


def test_identity_and_mcp_config_use_https_behind_a_trusted_proxy(service):
    proxy_headers = {"X-Forwarded-Proto": "https,http", "X-Forwarded-Host": "studio.example.test:443"}
    with TestClient(create_app(service), base_url="http://internal:8000", client=("172.16.1.42", 45001)) as client:
        admin = _setup(client)
        identity = client.get(IDENTITY, headers=admin | proxy_headers).json()
        assert identity["resolved_base_url"] == "https://studio.example.test"
        assert identity["oauth"]["github"]["callback_url"].startswith("https://studio.example.test/")
        mcp = client.get(MCP_CONFIG, headers=admin | proxy_headers).json()
        assert mcp["ssl_detected"] is True
        assert mcp["streamable_http"]["mcpServers"]["deltarag"]["url"] == "https://studio.example.test/mcp"

        saved = client.put(IDENTITY, headers=admin | proxy_headers, json={
            "public_base_url": " https://override.example.test/ ",
            "smtp": {"enabled": False, "require_verification": True, "allow_password_reset": True},
        }).json()
        assert saved["resolved_base_url"] == "https://override.example.test"
        assert saved["smtp"]["require_verification"] is False
        assert saved["smtp"]["allow_password_reset"] is False
        assert client.get(MCP_CONFIG, headers=admin | proxy_headers).json()["resolved_base_url"] == saved["resolved_base_url"]


@pytest.mark.parametrize(("client_ip", "headers", "trusted", "expected"), [
    ("8.8.8.8", {"x-forwarded-proto": "https", "x-forwarded-host": "ignored.example"}, (), "http://app.example"),
    ("8.8.8.8", {"x-forwarded-proto": "https"}, ("8.8.8.8",), "https://app.example"),
    ("fd01::1", {"forwarded": 'for=8.8.8.8;proto=https;host="proxy.example:443"'}, (), "https://proxy.example"),
    ("169.254.1.2", {"x-forwarded-ssl": "on", "x-forwarded-host": "evil.example@bad.example"}, (), "https://app.example"),
    ("192.168.0.3", {"cf-visitor": '{"scheme":"https"}'}, (), "https://app.example"),
    ("8.8.8.8", {"referer": "https://app.example:443/login"}, (), "https://app.example"),
    ("8.8.8.8", {"origin": "https://unrelated.example"}, (), "http://app.example"),
])
def test_resolve_request_origin_validates_trusted_hop_and_host(client_ip, headers, trusted, expected):
    request = Request({
        "type": "http", "scheme": "http", "path": "/", "client": (client_ip, 10000),
        "headers": [(k.encode(), v.encode()) for k, v in {"host": "app.example", **headers}.items()],
    })
    assert resolve_request_origin(request, trusted_proxy_ips=trusted) == expected
    assert resolve_request_origin(request, configured_base_url=" https://override.example/ ") == "https://override.example"
    assert resolve_request_origin(request, configured_base_url="https://evil.example@override.example/", trusted_proxy_ips=trusted) == expected


async def test_loading_legacy_config_enforces_smtp_gate(service):
    await service.storage.init()
    try:
        await service.storage.put_setting(IDENTITY_CONFIG_KEY, {
            "smtp": {"enabled": False, "require_verification": True, "allow_password_reset": True},
        })
        smtp = (await load_identity(service.storage))["smtp"]
        assert not smtp["require_verification"] and not smtp["allow_password_reset"]
    finally:
        await service.storage.close()


def test_studio_serves_mcp_transport_with_workspace_key(service):
    with TestClient(create_app(service), base_url="https://studio.example.test") as client:
        admin = _setup(client)
        request = {
            "jsonrpc": "2.0", "method": "initialize", "id": 1,
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        }
        headers = {"Accept": "application/json, text/event-stream"}
        assert client.post("/mcp", headers=headers, json=request).status_code == 401
        key = client.post("/api/v1/workspaces/default/api-keys", headers=admin, json={
            "name": "Studio transport", "scopes": ["search:read"],
        })
        assert key.is_success, key.text
        headers["Authorization"] = "Bearer " + key.json()["plaintext"]
        assert client.post("/mcp", headers=headers | {"Origin": "https://unrelated.example"}, json=request).status_code == 403
        initialized = client.post("/mcp", headers=headers | {"Origin": "https://studio.example.test"}, json=request)
        assert initialized.is_success, initialized.text
        assert "serverInfo" in initialized.text
