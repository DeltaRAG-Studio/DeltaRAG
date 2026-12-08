"""An actual model tool-call frame consumes the files from the current chat turn."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy

import httpx
from fastapi.testclient import TestClient
from test_mcp_multimodal_http import fixture_png
from test_usage_api_interop import _make_service

from deltarag.config import LLMModelConfig, PurposeModelConfig
from deltarag.interfaces.api import create_app


def test_model_searches_image_and_file_without_receiving_raw_tool_arguments(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    service.cfg.models.llm = LLMModelConfig(
        provider="ollama", model="fixture-text", base_url="http://127.0.0.1:11434",
        purposes={key: PurposeModelConfig(enabled=False) for key in ("title", "follow_ups")},
    )
    service.cfg.lab.async_ingest_pipeline = False
    model_payloads = []

    @asynccontextmanager
    async def provider(_client, _url, _headers, payload):
        model_payloads.append(deepcopy(payload))
        if len(model_payloads) == 1:
            delta = {"tool_calls": [{"index": 0, "id": "call_search", "function": {
                "name": "search_latest", "arguments": '{"query":"find this"}',
            }}]}
        else:
            delta = {"content": "Verified."}
        frame = json.dumps({"choices": [{"delta": delta}]})
        yield httpx.Response(200, text=f"data: {frame}\n\ndata: [DONE]\n\n")

    monkeypatch.setattr("deltarag.engine.chat_engine._chat_response", provider)
    with TestClient(create_app(service)) as web:
        response = web.post("/api/v1/auth/register", json={
            "email": "author@example.test", "username": "Author", "password": "local-test-password",
        })
        assert response.is_success, response.text
        uploaded = web.post("/api/v1/collections/default/documents/upsert-file", data={
            "external_id": "chart.png",
        }, files={"file": ("chart.png", fixture_png(), "image/png")})
        assert uploaded.is_success, uploaded.text
        text = web.post("/api/v1/collections/default/documents/upsert-text", json={
            "external_id": "runbook.md", "content": "# Orchid checkpoint\n\nUse regional traffic weights for rollout.",
        })
        assert text.is_success, text.text
        response = web.post("/api/v1/chat/conversations/attachments/stream", data={"enabled_tools": '["search_latest"]'}, files=[
            ("files", ("compare.png", fixture_png(), "image/png")),
            ("files", ("keywords.md", b"# Orchid checkpoint\nRegional traffic weights", "text/markdown")),
        ])
        assert response.is_success, response.text
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        result = next(event["result"] for event in events if event["type"] == "tool_result")
        assert result["ok"] and {hit["external_id"] for hit in result["hits"]} >= {"chart.png", "runbook.md"}
        assert result["retrieval_health"]["channels"]["dense_visual"] > 0
        assert "Visual attachments are available" in model_payloads[0]["messages"][-1]["content"]
        assert "Regional traffic weights" in model_payloads[0]["messages"][-1]["content"]


def test_chat_rejects_a_private_knowledge_base_in_the_same_workspace(tmp_path):
    with TestClient(create_app(_make_service(tmp_path))) as web:
        owner = web.post("/api/v1/auth/register", json={
            "email": "owner@example.test", "username": "Owner", "password": "local-test-password",
        }).json()
        admin = {"Authorization": f"Bearer {owner['token']}"}
        assert web.post("/api/v1/collections", headers=admin, json={"name": "private-kb"}).is_success
        assert web.put("/api/v1/collections/private-kb/access", headers=admin, json={
            "mode": "custom", "grants": {owner["user"]["user_id"]: "write"},
        }).is_success
        member = web.post("/api/v1/admin/users", headers=admin, json={
            "email": "member@example.test", "username": "Member", "password": "local-test-password",
            "role": "member", "tenant_ids": ["default"],
        })
        assert member.is_success, member.text
        login = web.post("/api/v1/auth/login", json={"email": "member@example.test", "password": "local-test-password"})
        assert login.is_success, login.text
        denied = web.post("/api/v1/chat/conversations/private-scope/stream", data={
            "message": "Find the policy", "collection_name": "private-kb",
        }, files={"files": ("query.png", fixture_png(), "image/png")})
        assert denied.status_code == 403, denied.text
