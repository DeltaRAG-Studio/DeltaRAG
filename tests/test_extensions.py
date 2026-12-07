from __future__ import annotations

import json
from pathlib import Path
from typing import Self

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


@pytest.mark.asyncio
async def test_deepseek_web_search_uses_tools_search(monkeypatch: pytest.MonkeyPatch) -> None:
    from deltarag.config import WebSearchConfig
    from deltarag.engine.extensions import execute_web_search

    seen: dict[str, object] = {}

    class _Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "results": [
                    {
                        "title": "DeepSeek docs",
                        "url": "https://api-docs.deepseek.com",
                        "snippet": "Search API",
                        "rerank_score": 2.5,
                    }
                ]
            }

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            seen["timeout"] = kwargs.get("timeout")

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, headers: dict[str, str] | None = None, json: dict[str, object] | None = None) -> _Resp:
            seen["url"] = url
            seen["headers"] = headers
            seen["json"] = json
            return _Resp()

    monkeypatch.setattr("deltarag.engine.extensions.httpx.AsyncClient", _Client)
    cfg = WebSearchConfig(
        provider="deepseek",
        api_key="sk-test",
        base_url="https://api.deepseek.com",
        max_results=3,
    )
    result = await execute_web_search(cfg, "  " + ("q" * 200))
    assert result["ok"] is True
    assert seen["url"] == "https://api.deepseek.com/v1/tools/search"
    body = seen["json"]
    assert isinstance(body, dict)
    assert body["query"] == "q" * 128
    assert body["count"] == 3
    assert body["need_content"] is False
    headers = seen["headers"]
    assert isinstance(headers, dict)
    assert headers["Authorization"] == "Bearer sk-test"
    assert result["results"][0]["title"] == "DeepSeek docs"
    assert result["results"][0]["score"] == 2.5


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
        admin = client.post("/api/v1/auth/register", json={
            "email": "mcp-admin@example.com", "username": "Admin", "password": "password123",
        })
        assert admin.status_code == 200
        headers = {"Authorization": f"Bearer {admin.json()['token']}"}
        bad_mcp = client.post(
            "/api/v1/mcp/external",
            headers=headers,
            json={
                "name": "Bad SSRF",
                "transport": "http",
                "url": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert bad_mcp.status_code == 400

        created_mcp = client.post(
            "/api/v1/mcp/external",
            headers=headers,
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

        toggled = client.patch(f"/api/v1/mcp/external/{mcp_id}", json={"enabled": False}, headers=headers)
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False

        listed = client.get("/api/v1/mcp/external", headers=headers).json()
        assert len(listed) == 1 and listed[0]["id"] == mcp_id

        del_mcp = client.delete(f"/api/v1/mcp/external/{mcp_id}", headers=headers)
        assert del_mcp.status_code == 200
        assert client.get("/api/v1/mcp/external", headers=headers).json() == []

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


def test_anonymous_search_and_fetch_settings_survive_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    secret = "firecrawl-fixture-key"
    with TestClient(create_app(_make_service(tmp_path))) as client:
        meta = client.get("/api/v1/chat/meta").json()
        providers = {tool["name"]: tool for tool in meta["tools"]}
        assert providers["web_search"]["provider"] == "exa_free"
        assert providers["web_search"]["configured"]
        assert providers["web_fetch"]["provider"] == "builtin"
        response = client.put("/api/v1/system/settings", json={
            "web_fetch": {"provider": "firecrawl", "api_key": secret},
            "llm": {
                "provider": "deepseek",
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com",
            },
        })
        assert response.status_code == 200
        assert secret not in response.text
    service = _make_service(tmp_path)
    with TestClient(create_app(service)) as client:
        assert service.cfg.models.web_fetch.resolved_api_key() == secret
        assert client.get("/api/v1/system/settings").json()["llm"]["provider"] == "deepseek"
        response = client.put("/api/v1/system/settings", json={"web_fetch": {"provider": "jina"}})
        assert response.status_code == 200
        assert service.cfg.models.web_fetch.api_key is None


@pytest.mark.parametrize("target", [
    "http://127.0.0.1/",
    "http://[::ffff:127.0.0.1]/",
    "http://169.254.169.254/",
    "http://user:pass@example.com/",
    "https://example.com:8000/",
])
async def test_builtin_fetch_rejects_nonpublic_targets(target):
    from deltarag.config import WebFetchConfig
    from deltarag.engine.web_fetch import execute_web_fetch

    result = await execute_web_fetch(WebFetchConfig(), target)
    assert result["ok"] is False


async def test_builtin_fetch_validates_redirect_and_extracts_title(monkeypatch):
    from deltarag.engine import web_fetch

    requested = []

    async def resolve(url):
        requested.append(str(url))
        return ["93.184.215.14"]

    async def request(client, url, addresses):
        origin = httpx.Request("GET", url)
        if url.path == "/next":
            return httpx.Response(
                200, headers={"Content-Type": "text/html"}, request=origin,
                stream=httpx.ByteStream(b"<title>Sample</title><p>Visible</p><script>Ignore</script>"),
            )
        return httpx.Response(
            302, headers={"Location": "/next" if url.path == "/" else "http://127.0.0.1/"},
            request=origin,
        )

    monkeypatch.setattr(web_fetch, "public_addresses", resolve)
    monkeypatch.setattr(web_fetch, "_request_public", request)
    config = web_fetch.WebFetchConfig()
    page = await web_fetch.execute_web_fetch(config, "https://example.com/")
    assert page["ok"] and page["title"] == "Sample" and page["content"] == "Visible"
    blocked = await web_fetch.execute_web_fetch(config, "https://example.com/redirect")
    assert not blocked["ok"]
    assert requested == ["https://example.com/", "https://example.com/next", "https://example.com/redirect"]


@pytest.mark.parametrize(
    ("system_ip", "resolver_ip", "allowed", "used_resolver"),
    [
        ("198.18.1.15", "192.0.43.8", True, True),
        ("198.18.1.15", "127.0.0.1", False, True),
        ("192.168.1.15", "192.0.43.8", False, False),
    ],
)
async def test_public_fetch_can_resolve_synthetic_proxy_dns(
    system_ip, resolver_ip, allowed, used_resolver, monkeypatch
):
    import asyncio

    from deltarag.engine import web_fetch

    monkeypatch.setenv("DELTARAG_WEB_FETCH_DOH_URL", "https://resolver.example.com/dns-query")
    calls = []

    async def system_dns(*args, **kwargs):
        return [(0, 0, 0, "", (system_ip, 443))]

    async def public_dns(host, resolver):
        calls.append((host, resolver))
        return [resolver_ip]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", system_dns)
    monkeypatch.setattr(web_fetch, "_resolve_proxy_address", public_dns)
    url = httpx.URL("https://www.iana.org/domains/reserved")
    if allowed:
        assert await web_fetch.public_addresses(url) == [resolver_ip]
    else:
        with pytest.raises(ValueError, match="public IP"):
            await web_fetch.public_addresses(url)
    assert bool(calls) is used_resolver


@pytest.mark.parametrize(
    ("provider", "endpoint", "response"),
    [
        ("deepseek", "https://api.deepseek.com/v1/tools/fetch", {"title": "Page", "content": "Body"}),
        (
            "firecrawl",
            "https://api.firecrawl.dev/v2/scrape",
            {"success": True, "data": {"metadata": {"title": "Page"}, "markdown": "Body"}},
        ),
    ],
)
async def test_keyed_web_fetch_provider_contract(provider, endpoint, response, monkeypatch):
    from deltarag.engine import web_fetch

    target = "https://www.iana.org/domains/reserved"

    def transport(request):
        assert str(request.url) == endpoint
        assert request.headers["Authorization"] == "Bearer fixture-web-key"
        assert json.loads(request.content)["url"] == target
        return httpx.Response(200, json=response)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        web_fetch.httpx, "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(transport), **kwargs),
    )
    cfg = web_fetch.WebFetchConfig(provider=provider, api_key="fixture-web-key")
    result = await web_fetch.execute_web_fetch(cfg, target)
    assert result["ok"] and result["title"] == "Page" and result["content"] == "Body"
