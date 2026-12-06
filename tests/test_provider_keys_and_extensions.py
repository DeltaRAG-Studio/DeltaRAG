from __future__ import annotations

import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig, LLMModelConfig
from deltarag.engine import mcp_http
from deltarag.engine.extensions import probe_external_mcp_server
from deltarag.engine.github_skills import _read_archive
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.providers.key_pool import SETTING


def make_service(directory):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(directory / "test.db")
    cfg.storage.cas_dir = str(directory / "blobs")
    cfg.models.embedding.provider = "mock"
    return DeltaRAGService(cfg)


@pytest.mark.asyncio
async def test_provider_keys_rotate_and_isolate_models_after_rate_limit(tmp_path):
    service = make_service(tmp_path)
    await service.start()
    try:
        pool = service.provider_keys
        settings = {"base_url": "https://model.example/v1", "provider": "openai_compat", "enabled": True}
        for label, models in [("key-alpha", ["chat"]), ("key-beta", ["chat"]), ("key-gamma", ["editor"])]:
            await pool.save(None, {
                **settings, "models": models, "label": f"Fixture {len(pool.views())}",
                "encrypted": service.secret_box.encrypt(label),
            })
        stored, _ = await service.storage.get_setting(SETTING)
        assert "key-alpha" not in json.dumps(stored)
        seen = []
        limited = False

        def handler(request):
            key = request.headers["Authorization"].removeprefix("Bearer ")
            seen.append(key)
            if limited and key == "key-alpha":
                return httpx.Response(429, headers={"Retry-After": "50"})
            return httpx.Response(200, json={"ok": True})

        cfg = LLMModelConfig(provider="openai_compat", model="chat", base_url=settings["base_url"])
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            async def call(model):
                response = await pool.post(model, client, model.base_url + "/chat/completions", json={})
                assert response.json() == {"ok": True}

            await call(cfg)
            await call(cfg)
            assert seen == ["key-alpha", "key-beta"]
            limited = True
            await call(cfg)
            await call(cfg)
            await call(cfg.model_copy(update={"model": "editor"}))
            assert seen[2:] == ["key-alpha", "key-beta", "key-beta", "key-gamma"]
            assert pool.views()[0]["cooldown_seconds"] >= 45
        assert not pool.managed(cfg.model_copy(update={"base_url": "https://other.example/v1"}))
        assert not pool.managed(cfg.model_copy(update={"public_endpoint_only": True}))
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_mcp_discovers_paginated_tools_only_after_initialized_notification(monkeypatch):
    methods = []

    def handler(request):
        payload = json.loads(request.content)
        method = payload["method"]
        methods.append(method)
        if method == "initialize":
            return httpx.Response(200, headers={"Mcp-Session-Id": "fixture"}, json={
                "jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "2025-06-18"},
            })
        assert request.headers["Mcp-Session-Id"] == "fixture"
        assert request.headers["MCP-Protocol-Version"] == "2025-06-18"
        if method == "notifications/initialized":
            assert "id" not in payload
            return httpx.Response(202)
        assert methods[1] == "notifications/initialized"
        if payload["params"].get("cursor") == "next":
            result = {"tools": [{"name": "second"}]}
        else:
            result = {"tools": [{"name": "first"}], "nextCursor": "next"}
        reply = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result})
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=f"data: {reply}\n\n")

    monkeypatch.setattr(mcp_http, "public_http_options", lambda _: {"transport": httpx.MockTransport(handler)})
    ok, tools, detail = await probe_external_mcp_server(transport="http", url="https://mcp.example")
    assert ok, detail
    assert [tool["name"] for tool in tools] == ["first", "second"]
    assert methods == ["initialize", "notifications/initialized", "tools/list", "tools/list"]


def test_github_import_is_idempotent_and_respects_its_scope(tmp_path, monkeypatch):
    async def fixture(_):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("repo-main/skills/basic/SKILL.md", "---\nname: Fixture\n---\nSummarize sources")
            bundle.writestr("repo-main/skills/basic/setup.py", "raise RuntimeError")
        archive.seek(0)
        return _read_archive(archive, "owner/repo", "skills")

    monkeypatch.setattr("deltarag.interfaces.routers.skills.fetch_github_skills", fixture)
    with TestClient(create_app(make_service(tmp_path))) as client:
        endpoint = "/api/v1/auth/register"
        admin = client.post(endpoint, json={"email": "admin@example.org", "username": "Admin", "password": "local-testing"}).json()
        member = client.post(endpoint, json={"email": "member@example.org", "username": "Member", "password": "local-testing"}).json()
        admin_auth = {"Authorization": f"Bearer {admin['token']}"}
        member_auth = {"Authorization": f"Bearer {member['token']}"}
        spec = {"repository": "owner/repo"}
        route = "/api/v1/me/settings/skills/import-github"
        assert client.post("/api/v1/platform/settings/skills/import-github", headers=member_auth, json=spec).status_code == 403
        imported = client.post(route, headers=member_auth, json=spec)
        assert imported.is_success, imported.text
        assert len(imported.json()) == 1
        skill_id = imported.json()[0]["id"]
        assert client.post(route, headers=member_auth, json=spec).json() == []
        meta = "/api/v1/chat/meta"
        assert skill_id in {row["id"] for row in client.get(meta, headers=member_auth).json()["skills"]}
        assert skill_id not in {row["id"] for row in client.get(meta, headers=admin_auth).json()["skills"]}
        keys = "/api/v1/platform/settings/provider-keys"
        assert client.get(keys, headers=member_auth).status_code == 403
        draft = {"provider": "openai_compat", "base_url": "https://model.example/v1", "label": "Test key", "key": "sk-fixture-key"}
        saved = client.post(keys, headers=admin_auth, json=draft)
        assert saved.is_success, saved.text
        assert draft["key"] not in saved.text
        assert "masked_key" in saved.json()[0]


@pytest.mark.asyncio
async def test_chat_refreshes_empty_legacy_mcp_catalog_once(tmp_path, monkeypatch):
    from deltarag.engine.chat_engine import list_all_chat_tools
    from deltarag.engine.resource_scopes import ResourceStore
    from deltarag.engine.scoped_skills import PLATFORM_SKILLS

    service = make_service(tmp_path)
    await service.start()
    try:
        source = ResourceStore(service, PLATFORM_SKILLS, "mcp")
        await source.write({
            "name": "Fixture", "url": "https://fixture.example", "transport": "http",
            "status": "connected", "tools": [],
        })
        calls = []

        async def probe(**options):
            calls.append(options["url"])
            return True, [{"name": "lookup", "inputSchema": {"type": "object"}}], "ok"

        monkeypatch.setattr("deltarag.engine.mcp_discovery.probe_external_mcp_server", probe)
        for _ in range(2):
            tools, _ = await list_all_chat_tools(service)
            assert any(tool["name"] == "ext_fixture_lookup" for tool in tools)
        assert calls == ["https://fixture.example"]
    finally:
        await service.stop()
