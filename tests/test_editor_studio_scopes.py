from __future__ import annotations

import asyncio
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from deltarag.config import DeltaRAGConfig, PurposeModelConfig
from deltarag.engine.chat_engine import stream_chat_turn
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.web_fetch import public_addresses
from deltarag.interfaces.api import create_app


def config(tmp_path) -> DeltaRAGConfig:
    return DeltaRAGConfig.model_validate({
        "storage": {"backend": "sqlite", "sqlite_path": str(tmp_path / "studio.db"), "cas_dir": str(tmp_path / "blobs")},
        "models": {"embedding": {"provider": "mock"}, "reranker": {"provider": "none"}},
    })


def login(client: TestClient, username: str) -> dict[str, str]:
    result = client.post(
        "/api/v1/auth/register", json={
            "email": f"{username}@example.test", "password": "test-only-password", "username": username,
        },
    )
    assert result.is_success, result.text
    return {"Authorization": f"Bearer {result.json()['token']}"}


def test_uploaded_editor_image_commits_as_visual_chunk_and_preserves_source(tmp_path):
    with TestClient(create_app(DeltaRAGService(config(tmp_path)))) as client:
        headers = login(client, "owner")
        buffer = io.BytesIO()
        Image.new("RGB", (80, 50), (70, 90, 110)).save(buffer, "PNG")
        response = client.post("/api/v1/editor/default/images", headers=headers, files={
            "file": ("image.png", buffer.getvalue(), "image/png"),
        })
        assert response.is_success, response.text
        asset = response.json()
        assert asset["visual_index"]
        assert client.get(asset["url"], headers=headers).is_success
        markdown = f"# Studio image\n\n**Bold text.**\n\n![Caption for retrieval]({asset['url']})"
        uri = "/api/v1/collections/default/documents"
        for content in [markdown, markdown + "\n\nSecond revision."]:
            saved = client.post(uri + "/upsert-text", json={
                "external_id": "image.md", "content": content, "source_format": "md",
            }, headers=headers)
            assert saved.is_success, saved.text
            loaded = client.get(uri + "/image.md/content", headers=headers)
            assert loaded.json()["content"] == content
        assert client.get(uri, headers=headers).json()[0]["active_visual_chunks"] == 1
        assert client.get(asset["url"], headers=headers).is_success


def test_member_personal_chat_model_survives_a_new_process(tmp_path):
    database = tmp_path / "studio.db"

    def open_app():
        return create_app(DeltaRAGService(config(tmp_path)))

    with TestClient(open_app()) as client:
        login(client, "owner")
        registered = client.post("/api/v1/auth/register", json={
            "email": "member@example.test", "password": "test-only-password", "username": "member",
        })
        assert registered.is_success, registered.text
        user = registered.json()["user"]
        assert user["role"] == "member"
        workspace = user["tenant_id"]
        headers = {"Authorization": f"Bearer {registered.json()['token']}"}
        created = client.post("/api/v1/me/settings/models", headers=headers, json={
            "name": "Member chat", "provider": "openai_compat", "model": "gpt-4o-mini",
            "url": "https://api.openai.com/v1", "secret": "fixture-not-a-real-key",
        })
        assert created.is_success, created.text
        model_id = created.json()["id"]
        saved = client.put(
            f"/api/v1/me/workspaces/{workspace}/settings/defaults", headers=headers, json={"chat": model_id},
        )
        assert saved.is_success, saved.text

    assert database.is_file()
    with TestClient(open_app()) as client:
        logged = client.post("/api/v1/auth/login", json={
            "email": "member@example.test", "password": "test-only-password",
        })
        assert logged.is_success, logged.text
        headers = {"Authorization": f"Bearer {logged.json()['token']}"}
        listed = client.get("/api/v1/me/settings/models", headers=headers)
        assert listed.is_success, listed.text
        assert model_id in {item["id"] for item in listed.json()}
        defaults = client.get(f"/api/v1/me/workspaces/{logged.json()['user']['tenant_id']}/settings/defaults", headers=headers)
        assert defaults.json()["chat"] == model_id
        meta = client.get("/api/v1/chat/meta", headers=headers)
        assert meta.is_success, meta.text
        assert meta.json()["default_model"] == model_id


def test_scoped_models_defaults_mcp_and_tool_policy(tmp_path):
    with TestClient(create_app(DeltaRAGService(config(tmp_path)))) as client:
        admin = login(client, "owner")
        member = login(client, "member")
        platform = "/api/v1/platform/settings"
        workspace = "/api/v1/workspaces/default/settings"
        personal = "/api/v1/me/settings"
        effective = workspace + "/effective"
        resource = {"name": "Member model", "provider": "openai_compat", "model": "provider-model",
                    "url": "https://api.openai.com/v1", "secret": "fixture-not-a-real-key"}
        assert client.post(workspace + "/models", headers=member, json=resource).status_code == 403
        created = client.post(personal + "/models", headers=member, json=resource)
        assert created.is_success and resource["secret"] not in created.text
        model = created.json()
        assert any(item["id"] == model["id"] for item in client.get("/api/v1/chat/meta", headers=member).json()["models"])
        assert not any(item["id"] == model["id"] for item in client.get("/api/v1/chat/meta", headers=admin).json()["models"])
        assert client.patch(personal + "/models/" + model["id"], headers=admin | {"If-Match": '"1"'}, json={
            "enabled": False,
        }).status_code == 404

        shared = client.post(workspace + "/models", headers=admin, json=resource | {"name": "Shared model"})
        assert shared.is_success, shared.text
        shared_id = shared.json()["id"]
        defaults = client.put(workspace + "/defaults", headers=admin, json={"chat": shared_id})
        assert defaults.is_success, defaults.text
        assert client.get(effective, headers=admin).json()["defaults"]["chat"] == shared_id

        mcp = {"name": "Approved MCP", "url": "https://mcp.example.com/rpc"}
        assert client.post(workspace + "/mcp", headers=admin, json=mcp).status_code == 400
        assert client.put(platform + "/policy", headers=admin, json={"mcp_hosts": ["mcp.example.com"]}).is_success
        assert client.post(workspace + "/mcp", headers=admin, json=mcp).is_success
        key = client.post("/api/v1/workspaces/default/api-keys", headers=admin, json={
            "name": "Search", "scopes": ["search:read"],
        }).json()["plaintext"]
        assert client.put(workspace + "/policy", headers=admin, json={
            "blocked_ids": [shared_id], "denied_tool_scopes": ["search:read"],
        }).is_success
        assert not client.get(effective, headers=admin).json()["defaults"].get("chat")
        catalog = client.get("/api/v1/tools", headers={"Authorization": f"Bearer {key}"}).json()["tools"]
        assert not next(item["allowed"] for item in catalog if item["scope"] == "search:read")


@pytest.mark.asyncio
async def test_default_thinking_omits_fields_and_independent_purposes(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    cfg.models.llm.provider = "deepseek"
    cfg.models.llm.api_key = "fixture-only"
    cfg.models.llm.purposes = {
        "title": PurposeModelConfig(enabled=False), "follow_ups": PurposeModelConfig(model="followup-fixture"),
    }
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.storage.create_conversation(conversation_id="c", collection_name="default", title="New Chat")
        original = httpx.AsyncClient
        payloads = []

        def reply(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            payloads.append(payload)
            if payload.get("stream"):
                return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Answer"}}]}\n\ndata: [DONE]\n\n')
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"follow_ups":["Why?"]}'}}]})

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(reply), **kwargs))
        events = [item async for item in stream_chat_turn(
            svc, collection_name="default", conversation_id="c", user_content="Hello",
            reasoning_effort="default", enabled_tools=[],
        )]
        assert len(payloads) == 2
        assert not {"thinking", "enable_thinking", "thinking_budget", "reasoning_effort"} & payloads[0].keys()
        assert payloads[1]["model"] == "followup-fixture"
        assert [item["questions"] for item in events if item["type"] == "follow_ups"] == [["Why?"]]
        assert not any(item["type"] == "title" for item in events)
        assert (await svc.storage.list_chat_messages("c"))[-1]["follow_ups"] == ["Why?"]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_fake_ip_diagnostics_identify_ipv4_mapped_proxy_addresses(monkeypatch):
    loop = asyncio.get_running_loop()

    async def fake_dns(*args, **kwargs):
        return [(0, 0, 0, "", ("198.18.1.15",)), (0, 0, 0, "", ("::ffff:198.18.1.15",))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_dns)
    monkeypatch.delenv("DELTARAG_WEB_FETCH_DOH_URL", raising=False)
    with pytest.raises(ValueError, match="Fake-IP"):
        await public_addresses(httpx.URL("https://example.com"))
