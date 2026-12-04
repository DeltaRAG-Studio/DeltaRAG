from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.extensions import parse_uploaded_skill_file
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "ext.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return DeltaRAGService(cfg)


def test_parse_uploaded_skill_file_formats() -> None:
    md_skill = """---
name: Financial Auditor
description: Verify quarterly tables and growth rates.
---
Always extract revenue tables and verify YoY deltas with LaTeX formulas.
"""
    name, desc, prompt = parse_uploaded_skill_file("SKILL.md", md_skill)
    assert name == "Financial Auditor"
    assert desc == "Verify quarterly tables and growth rates."
    assert "LaTeX formulas" in prompt

    json_skill = json.dumps(
        {
            "name": "Compliance Reviewer",
            "description": "Check SLA clauses",
            "prompt": "Highlight every SLA penalty clause.",
        }
    )
    name2, desc2, prompt2 = parse_uploaded_skill_file("compliance.json", json_skill)
    assert name2 == "Compliance Reviewer"
    assert desc2 == "Check SLA clauses"
    assert prompt2 == "Highlight every SLA penalty clause."


@pytest.mark.asyncio
async def test_web_search_default_model_external_mcp_and_skills_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_MASTER_KEY", raising=False)
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("EXA_API_KEY", raising=False)

    svc = _make_service(tmp_path)
    app = create_app(svc)

    tavily_secret = "tvly-secret-key-xyz9876"
    mcp_secret = "mcp-bearer-secret-4321"

    with TestClient(app) as client:
        # 1. Save default_model + Tavily web_search settings
        put_resp = client.put(
            "/api/v1/system/settings",
            json={
                "llm": {
                    "provider": "openai_compat",
                    "model": "qwen3.5-plus",
                    "default_model": "qwen3.5-flash",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                },
                "web_search": {
                    "provider": "tavily",
                    "base_url": "https://api.tavily.com",
                    "api_key": tavily_secret,
                    "max_results": 7,
                    "search_depth": "advanced",
                },
            },
        )
        assert put_resp.status_code == 200
        body = put_resp.json()
        assert tavily_secret not in json.dumps(body)
        assert body["llm"]["default_model"] == "qwen3.5-flash"
        assert body["web_search"]["provider"] == "tavily"
        assert body["web_search"]["has_api_key"] is True
        assert body["web_search"]["max_results"] == 7
        assert body["web_search"]["search_depth"] == "advanced"
        assert body["web_search"]["api_key_masked"].endswith("9876")

        # 2. Verify chat/meta reflects web_search + default_utility_model
        meta = client.get("/api/v1/chat/meta").json()
        assert meta["default_utility_model"] == "qwen3.5-flash"
        assert meta["web_search_configured"] is True
        assert meta["web_search_provider"] == "tavily"
        assert any(t["name"] == "web_search" for t in meta["tools"])

        # 3. External MCP CRUD + SSRF validation + encrypted token
        bad_mcp = client.post(
            "/api/v1/mcp/external",
            json={
                "name": "Bad SSRF",
                "transport": "http",
                "url": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert bad_mcp.status_code == 400

        created_mcp = client.post(
            "/api/v1/mcp/external",
            json={
                "name": "Context7 Docs",
                "transport": "http",
                "url": "https://mcp.context7.com/mcp",
                "auth_token": mcp_secret,
            },
        )
        assert created_mcp.status_code == 200
        mcp_body = created_mcp.json()
        assert mcp_secret not in json.dumps(mcp_body)
        assert mcp_body["has_auth_token"] is True
        assert mcp_body["auth_token_masked"].endswith("4321")
        mcp_id = mcp_body["id"]

        toggled = client.patch(f"/api/v1/mcp/external/{mcp_id}", json={"enabled": False})
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False

        listed = client.get("/api/v1/mcp/external").json()
        assert len(listed) == 1 and listed[0]["id"] == mcp_id

        del_mcp = client.delete(f"/api/v1/mcp/external/{mcp_id}")
        assert del_mcp.status_code == 200
        assert client.get("/api/v1/mcp/external").json() == []

        # 4. Skills upload (.md with YAML frontmatter) & toggle & chat/meta sync
        skill_bytes = (
            b"---\nname: Patent Reviewer\ndescription: Inspect claims carefully.\n---\n"
            b"Always cite claim numbers."
        )
        up_resp = client.post(
            "/api/v1/skills/upload",
            files={"file": ("SKILL.md", skill_bytes, "text/markdown")},
        )
        assert up_resp.status_code == 200
        sk = up_resp.json()
        assert sk["name"] == "Patent Reviewer"
        assert sk["description"] == "Inspect claims carefully."
        assert sk["source_filename"] == "SKILL.md"
        skill_id = sk["id"]

        meta2 = client.get("/api/v1/chat/meta").json()
        assert any(s["id"] == skill_id for s in meta2["skills"])

        # Disabling removes it from active chat/meta skills
        client.patch(f"/api/v1/skills/{skill_id}", json={"enabled": False})
        meta3 = client.get("/api/v1/chat/meta").json()
        assert not any(s["id"] == skill_id for s in meta3["skills"])

        # Delete skill
        assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 200
        assert client.get("/api/v1/skills").json()["custom"] == []

        # 5. Chat message deletion endpoint
        conv = client.post(
            "/api/v1/chat/conversations",
            json={"collection_name": "default", "title": "Msg Del Test"},
        ).json()
        cid = conv["conversation_id"]
        saved_msg = await svc.storage.append_chat_message(
            message_id="msg-del-1",
            conversation_id=cid,
            role="user",
            content="Delete me please",
        )
        assert len(client.get(f"/api/v1/chat/conversations/{cid}/messages").json()) == 1
        del_msg_resp = client.delete(
            f"/api/v1/chat/conversations/{cid}/messages/{saved_msg['message_id']}"
        )
        assert del_msg_resp.status_code == 200
        assert client.get(f"/api/v1/chat/conversations/{cid}/messages").json() == []
        # Deleting again returns 404
        assert (
            client.delete(
                f"/api/v1/chat/conversations/{cid}/messages/{saved_msg['message_id']}"
            ).status_code
            == 404
        )

    # 5. Verify no plaintext secrets in SQLite DB or WAL
    raw_db = (tmp_path / "ext.db").read_bytes()
    wal = tmp_path / "ext.db-wal"
    if wal.exists():
        raw_db += wal.read_bytes()
    assert tavily_secret.encode("utf-8") not in raw_db
    assert mcp_secret.encode("utf-8") not in raw_db

    # 6. Verify fresh restart loads default_model and decrypted web_search key
    svc2 = _make_service(tmp_path)
    await svc2.start()
    try:
        assert svc2.cfg.models.llm.resolved_default_model() == "qwen3.5-flash"
        assert svc2.cfg.models.web_search.provider == "tavily"
        assert svc2.cfg.models.web_search.resolved_api_key() == tavily_secret
    finally:
        await svc2.stop()


@pytest.mark.asyncio
async def test_fetch_provider_models_dashscope_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _make_service(tmp_path)
    app = create_app(svc)

    captured_urls: list[str] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str, headers: dict | None = None) -> httpx.Response:
            captured_urls.append(url)
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json={
                    "data": [
                        {"id": "qwen3.5-plus", "owned_by": "alibaba"},
                        {"id": "qwen3-vl-embedding", "owned_by": "alibaba"},
                        {"id": "text-embedding-v4", "owned_by": "alibaba"},
                    ]
                },
            )

    monkeypatch.setattr("deltarag.engine.service.httpx.AsyncClient", FakeAsyncClient)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/system/settings/fetch-models",
            json={
                "role": "embedding",
                "provider": "dashscope",
                "base_url": "https://dashscope.aliyuncs.com/api/v1",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True, data
        assert data["source"] == "remote"
        assert captured_urls == ["https://dashscope.aliyuncs.com/compatible-mode/v1/models"]
        # Embedding models should be ranked first
        ids = [m["id"] for m in data["models"]]
        assert ids[:2] == ["qwen3-vl-embedding", "text-embedding-v4"]
