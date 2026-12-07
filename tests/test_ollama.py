from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.providers import local_net


def test_ollama_settings_catalog_and_chat(tmp_path: Path, monkeypatch) -> None:
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "ollama.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "unrelated-secret")
    monkeypatch.setattr(local_net, "is_running_in_docker", lambda: False)
    original_client = httpx.AsyncClient

    def provider_response(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        assert "authorization" not in request.headers
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "local-embed"}, {"name": "chat"}]})
        body = json.loads(request.content)
        if request.url.path == "/api/embed":
            assert body["model"] == "local-embed"
            assert body["dimensions"] == 64
            assert all(isinstance(value, str) and value.strip() for value in body["input"])
            return httpx.Response(200, json={"embeddings": [[0.125] * 64 for _ in body["input"]]})
        assert request.url.path == "/v1/chat/completions"
        assert body["model"] == "chat"
        assert "reasoning_effort" not in body
        if body.get("stream"):
            chunk = {"choices": [{"delta": {"content": "Local reply"}}]}
            return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    def local_http(**kwargs):
        return original_client(transport=httpx.MockTransport(provider_response), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", local_http)
    base = {"provider": "ollama", "base_url": "http://127.0.0.1:11434/api"}
    embedding = {**base, "model": "local-embed", "dimensions": 64}
    llm = {**base, "model": "chat"}
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        catalog = client.post(
            "/api/v1/system/settings/fetch-models", json={**base, "role": "embedding"}
        )
        assert catalog.status_code == 200
        assert [item["id"] for item in catalog.json()["models"]] == ["local-embed", "chat"]
        for role, settings in (("embedding", embedding), ("llm", llm)):
            check = client.post(
                "/api/v1/system/settings/test-connection", json={**settings, "role": role}
            )
            assert check.status_code == 200
            assert check.json()["ok"]
        save = client.put("/api/v1/system/settings", json={"embedding": embedding, "llm": llm})
        assert save.status_code == 200
        assert save.json()["embedding"]["supports_vision"] is False
        assert save.json()["embedding"]["has_api_key"] is False
        assert (
            client.post(
                "/api/v1/system/settings/test-connection", json={**base, "role": "reranker"}
            ).status_code
            == 400
        )
        assert client.get("/api/v1/chat/meta").json()["models"][0]["id"] == "chat"

        conversation = client.post(
            "/api/v1/chat/conversations", json={"title": "Local test"}
        ).json()
        response = client.post(
            f"/api/v1/chat/conversations/{conversation['conversation_id']}/stream",
            data={"message": "Hello", "enabled_tools": "[]"},
        )
        assert response.status_code == 200
        assert "Local reply" in response.text
        assert '"type": "done"' in response.text
