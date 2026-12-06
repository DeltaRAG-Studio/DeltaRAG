from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig, WebFetchConfig
from deltarag.engine import web_fetch
from deltarag.engine.scoped_skills import SkillScope
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import mcp_server
from deltarag.interfaces.api import create_app
from deltarag.models import CustomSkillCreateRequest


def make_config(tmp_path):
    return DeltaRAGConfig.model_validate({
        "storage": {"backend": "sqlite", "sqlite_path": str(tmp_path / "test.db"), "cas_dir": str(tmp_path / "blobs")},
        "models": {"embedding": {"provider": "mock"}, "reranker": {"provider": "none"}},
    })


def register(client, name):
    response = client.post("/api/v1/auth/register", json={
        "email": f"{name}@example.test", "username": name, "password": "local-test-password",
    })
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.mark.asyncio
async def test_fetch_fallback_uses_builtin_only_when_enabled(monkeypatch):
    primary = AsyncMock(side_effect=httpx.ConnectError("provider unavailable"))
    builtin = AsyncMock(return_value=("Title", "Readable text", "https://example.test/page"))
    # Keep the real provider dispatch for builtin and mock only the outbound calls.
    async def dispatch(config, url):
        return await (builtin if config.provider == "builtin" else primary)(config, url)

    monkeypatch.setattr(web_fetch, "_fetch_provider", dispatch)
    url = "https://example.test/page"
    active = await web_fetch.execute_web_fetch(WebFetchConfig(provider="jina"), url)
    assert active["ok"] and active["provider"] == "builtin" and active["fallback_from"] == "jina"
    inactive = await web_fetch.execute_web_fetch(WebFetchConfig(provider="jina", fallback_to_builtin=False), url)
    disabled = await web_fetch.execute_web_fetch(WebFetchConfig(provider="none"), url)
    invalid = await web_fetch.execute_web_fetch(WebFetchConfig(provider="jina"), "file:///invalid")
    assert not inactive["ok"] and not disabled["ok"] and not invalid["ok"]
    assert primary.await_count == 2
    builtin.assert_awaited_once()


def test_scoped_skills_and_explicit_workspace_keys(tmp_path):
    cfg = make_config(tmp_path)
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        admin = register(client, "owner")
        member = register(client, "member")
        payload = {"name": "Fixture", "prompt": "Summarize the source"}
        personal = "/api/v1/me/settings/skills"
        platform = "/api/v1/platform/settings/skills"
        workspace = "/api/v1/workspaces/default/settings/skills"
        assert client.post(platform, json=payload, headers=member).status_code == 403
        assert client.post(workspace, json=payload, headers=member).status_code == 403
        for path in (platform, workspace):
            response = client.post(path, json=payload, headers=admin)
            assert response.is_success, response.text
        own = client.post(personal, json=payload, headers=member)
        assert own.is_success, own.text
        skill_id = own.json()["id"]
        path = f"{personal}/{skill_id}"
        assert client.patch(path, json={"enabled": False}, headers=admin | {"If-Match": '"1"'}).status_code == 404
        assert client.patch(path, json={"enabled": False}, headers=member).status_code == 428
        saved = client.patch(path, json={"enabled": False}, headers=member | {"If-Match": '"1"'})
        assert saved.is_success and saved.json()["version"] == 2
        assert client.delete(path, headers=member | {"If-Match": '"1"'}).status_code == 412
        assert skill_id not in {row["id"] for row in client.get("/api/v1/chat/meta", headers=member).json()["skills"]}
        assert client.patch(path, json={"enabled": True}, headers=member | {"If-Match": '"2"'}).is_success
        assert skill_id in {row["id"] for row in client.get("/api/v1/chat/meta", headers=member).json()["skills"]}
        assert skill_id not in {row["id"] for row in client.get("/api/v1/chat/meta", headers=admin).json()["skills"]}
        endpoint = "/api/v1/workspaces/default/api-keys"
        assert client.get(endpoint, headers=member).status_code == 403
        assert client.post(endpoint, headers=admin, json={"name": "all", "scopes": ["*"]}).status_code == 400


@pytest.mark.asyncio
async def test_concurrent_skill_creates_do_not_overwrite_each_other(tmp_path):
    service = DeltaRAGService(make_config(tmp_path))
    await service.start()
    try:
        scope = SkillScope("workspace", "default")
        req = CustomSkillCreateRequest(name="Fixture", prompt="Summarize the source")
        created = await asyncio.gather(*(service.skills.create(scope, req) for _ in range(4)))
        assert {row.id for row in await service.skills.list(scope)} == {row.id for row in created}
    finally:
        await service.stop()


def test_mcp_http_checks_current_workspace_key_on_calls(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    with TestClient(create_app(DeltaRAGService(cfg))) as studio:
        admin = register(studio, "owner")
        endpoint = "/api/v1/workspaces/default/api-keys"
        issued = studio.post(endpoint, headers=admin, json={"name": "MCP reads", "scopes": ["search:read"]})
        assert issued.is_success, issued.text
        secret = issued.json()
        other_workspace = studio.post("/api/v1/tenants", headers=admin, json={"name": "Second workspace"})
        assert other_workspace.is_success, other_workspace.text
        other_id = other_workspace.json()["tenant_id"]
        other = studio.post(f"/api/v1/workspaces/{other_id}/api-keys", headers=admin, json={
            "name": "Second workspace reads", "scopes": ["search:read"],
        })
        assert other.is_success, other.text
        other_key = other.json()["plaintext"]
        response = studio.post("/api/v1/tools/search", headers={"Authorization": f"Bearer {other_key}"}, json={
            "collection": "default", "query": "fixture",
        })
        assert response.status_code == 403
        monkeypatch.setattr(mcp_server, "_service", None)
        monkeypatch.setattr(mcp_server, "load_config", lambda: make_config(tmp_path))
        app = mcp_server.mcp.streamable_http_app(stateless_http=True, json_response=True)
        with TestClient(app, base_url="http://127.0.0.1:8001") as mcp:
            def call(name, arguments, *, token=secret["plaintext"]):
                headers = {"Accept": "application/json, text/event-stream"}
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                response = mcp.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                })
                assert response.is_success, response.text
                return response.json()["result"]

            assert call("search_latest", {"query": "fixture"}, token=None)["isError"]
            assert not call("search_latest", {"query": "fixture"})["isError"]
            assert call("search_latest", {"query": "fixture"}, token=other_key)["isError"]
            assert call("search_latest", {"query": "fixture", "collections": ["*"]})["isError"]
            assert call("upsert_document", {"external_id": "fixture", "content": "fixture"})["isError"]
            policy = "/api/v1/workspaces/default/settings/policy"
            assert studio.put(policy, headers=admin, json={"denied_tool_scopes": ["search:read"]}).is_success
            assert call("search_latest", {"query": "fixture"})["isError"]
            assert studio.put(policy, headers=admin, json={}).is_success
            assert not call("search_latest", {"query": "fixture"})["isError"]
            assert studio.delete(endpoint + "/" + secret["key"]["key_id"], headers=admin).is_success
            assert call("search_latest", {"query": "fixture"})["isError"]
        if mcp_server._service:
            asyncio.run(mcp_server._service.stop())
