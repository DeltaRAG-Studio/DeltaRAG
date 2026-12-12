from __future__ import annotations

import json
import os
import stat
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig, EmbeddingModelConfig, RerankerModelConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.providers.dashscope import DashScopeMultimodalEmbedder, DashScopeMultimodalReranker
from deltarag.providers.openai_compat import OpenAICompatEmbedder, OpenAICompatReranker
from deltarag.providers.vllm import VLLMMultimodalEmbedder, VLLMMultimodalReranker
from deltarag.security import ENC_PREFIX, SecretBox, mask_secret, validate_provider_base_url


def test_secret_box_encryption_and_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DELTARAG_MASTER_KEY", raising=False)
    key_file = tmp_path / ".master.key"
    box = SecretBox(key_path=key_file)

    secret = "sk-live-dashscope-secret-9999"
    cipher = box.encrypt(secret)
    assert cipher.startswith(ENC_PREFIX)
    assert secret not in cipher
    assert box.decrypt(cipher) == secret
    assert key_file.exists()

    # Verify POSIX 0o600 permissions on generated key file (not applicable on Windows,
    # which has no POSIX permission bits and reports 0o666)
    if os.name == "posix":
        mode = stat.S_IMODE(os.stat(key_file).st_mode)
        assert mode == 0o600

    # Verify a fresh SecretBox instance reading the same file decrypts identically
    box2 = SecretBox(key_path=key_file)
    assert box2.decrypt(cipher) == secret

    # Masking contract
    assert mask_secret(secret) == "sk-••••••9999"
    assert mask_secret("short") == "•••••"
    assert mask_secret("") == ""


def test_ssrf_url_validator() -> None:
    assert (
        validate_provider_base_url("https://dashscope.aliyuncs.com/api/v1/")
        == "https://dashscope.aliyuncs.com/api/v1"
    )
    assert validate_provider_base_url("http://127.0.0.1:8001/v1", allow_local=True) == (
        "http://127.0.0.1:8001/v1"
    )

    for bad_url in [
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
        "ftp://example.com/v1",
        "javascript:alert(1)",
    ]:
        with pytest.raises(ValueError):
            validate_provider_base_url(bad_url, allow_local=True)

    # Localhost blocked when allow_local=False
    with pytest.raises(ValueError):
        validate_provider_base_url("http://127.0.0.1:8001/v1", allow_local=False)
    with pytest.raises(ValueError):
        validate_provider_base_url("http://localhost:8001/v1", allow_local=False)


@pytest.mark.asyncio
async def test_settings_write_only_hot_reload_and_mcp_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_MASTER_KEY", raising=False)
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "settings.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    svc = DeltaRAGService(cfg)
    app = create_app(svc)

    secret_key = "sk-test-bailian-topsecret-8f2a"

    with TestClient(app) as client:
        # 1. Save DashScope settings via PUT
        put_resp = client.put(
            "/api/v1/system/settings",
            json={
                "embedding": {
                    "provider": "dashscope",
                    "model": "qwen3-vl-embedding",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "api_key": secret_key,
                    "dimensions": 1024,
                    "supports_vision": True,
                },
                "reranker": {
                    "provider": "dashscope",
                    "model": "qwen3-vl-rerank",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "api_key": secret_key,
                    "supports_vision": True,
                },
                "parser": {
                    "backend": "docling",
                    "enable_page_skip": True,
                    "render_dpi": 200,
                    "min_text_chunk_chars": 60,
                    "max_text_chunk_chars": 1200,
                },
                "engine": {
                    "default_fusion_mode": "potas",
                    "default_tree_boost": True,
                    "default_async_embed": True,
                },
            },
        )
        assert put_resp.status_code == 200
        body = put_resp.json()
        # Plaintext API key MUST NEVER appear in any response
        assert secret_key not in json.dumps(body)
        assert body["embedding"]["provider"] == "dashscope"
        assert body["embedding"]["has_api_key"] is True
        assert body["embedding"]["api_key_source"] == "ui"
        assert body["embedding"]["api_key_masked"] == "sk-••••••8f2a"
        assert body["parser"]["render_dpi"] == 200
        assert body["engine"]["default_async_embed"] is True

        # Empty 'default' collection auto-aligned to new provider/model/dim
        cols = client.get("/api/v1/collections").json()
        default_col = next(c for c in cols if c["name"] == "default")
        assert default_col["embed_provider"] == "dashscope"
        assert default_col["embed_model"] == "qwen3-vl-embedding"
        assert default_col["embedding_dim"] == 1024

        # 2. Verify DB + WAL store ciphertext (enc:v1:...) and NEVER plaintext
        raw_db_bytes = (tmp_path / "settings.db").read_bytes()
        wal_path = tmp_path / "settings.db-wal"
        if wal_path.exists():
            raw_db_bytes += wal_path.read_bytes()
        assert secret_key.encode("utf-8") not in raw_db_bytes
        assert b"enc:v1:" in raw_db_bytes

        # 3. Re-saving without api_key preserves existing encrypted key
        put_resp2 = client.put(
            "/api/v1/system/settings",
            json={
                "embedding": {
                    "provider": "dashscope",
                    "model": "qwen3-vl-embedding",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "dimensions": 512,
                }
            },
        )
        assert put_resp2.status_code == 200
        body2 = put_resp2.json()
        assert body2["embedding"]["dimensions"] == 512
        assert body2["embedding"]["has_api_key"] is True
        assert body2["embedding"]["api_key_masked"] == "sk-••••••8f2a"

        # 4. SSRF blocked on test-connection & PUT
        bad_test = client.post(
            "/api/v1/system/settings/test-connection",
            json={
                "role": "embedding",
                "provider": "openai_compat",
                "model": "test",
                "base_url": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert bad_test.status_code == 400

        # 5. Mock test-connection succeeds
        mock_test = client.post(
            "/api/v1/system/settings/test-connection",
            json={
                "role": "embedding",
                "provider": "mock",
                "model": "mock-vl",
                "base_url": "local://mock",
                "dimensions": 1024,
            },
        )
        assert mock_test.status_code == 200
        assert mock_test.json()["ok"] is True
        assert mock_test.json()["dimensions"] == 1024

        # 6. MCP config reflects shared UI credentials (no plaintext env needed)
        mcp_resp = client.get("/api/v1/system/mcp-config").json()
        assert mcp_resp["shared_db_credentials"] is True
        assert "env" not in mcp_resp["stdio"]["mcpServers"]["deltarag"]

        # 7. Clear API key works
        clear_resp = client.put(
            "/api/v1/system/settings",
            json={
                "embedding": {
                    "provider": "dashscope",
                    "model": "qwen3-vl-embedding",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "clear_api_key": True,
                }
            },
        )
        assert clear_resp.status_code == 200
        assert clear_resp.json()["embedding"]["has_api_key"] is False

    # 8. Simulate MCP server booting in a fresh process: auto-loads DB settings & decrypted reranker key!
    cfg2 = DeltaRAGConfig()
    cfg2.storage.backend = "sqlite"
    cfg2.storage.sqlite_path = str(tmp_path / "settings.db")
    cfg2.storage.cas_dir = str(tmp_path / "blobs")
    mcp_svc = DeltaRAGService(cfg2)
    await mcp_svc.start()
    try:
        assert mcp_svc.cfg.models.embedding.provider == "dashscope"
        assert mcp_svc.cfg.models.embedding.dimensions == 512
        assert mcp_svc.cfg.models.reranker.resolved_api_key() == secret_key
        assert mcp_svc.cfg.parser.render_dpi == 200
    finally:
        await mcp_svc.stop()


def test_admin_token_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELTARAG_ADMIN_TOKEN", "super-secret-admin-token")
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "auth.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        assert client.get("/api/v1/system/settings").status_code == 401
        assert (
            client.get(
                "/api/v1/system/settings",
                headers={"X-DeltaRAG-Admin-Token": "wrong"},
            ).status_code
            == 401
        )
        ok_resp = client.get(
            "/api/v1/system/settings",
            headers={"X-DeltaRAG-Admin-Token": "super-secret-admin-token"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["security"]["admin_token_required"] is True


def test_cookie_secure_auto_derives_from_bind_host() -> None:
    loopback = DeltaRAGConfig()
    assert loopback.server.resolved_cookie_secure() is False

    exposed = DeltaRAGConfig(server={"host": "0.0.0.0"})
    assert exposed.server.resolved_cookie_secure() is True

    forced = DeltaRAGConfig(server={"host": "0.0.0.0", "cookie_secure": False})
    assert forced.server.resolved_cookie_secure() is False


def test_settings_denied_when_bound_to_public_interface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A proxied deployment must not reach settings via a spoofable client.host."""
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0"})
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "public.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        assert client.get("/api/v1/system/settings").status_code == 403


def test_uninitialized_workspace_access_allowed_on_loopback_but_not_when_exposed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zero-config single-user use keeps working on loopback; exposing the port closes workspace access."""
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)

    def _cfg(name: str, server: dict) -> DeltaRAGConfig:
        cfg = DeltaRAGConfig(server=server)
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(tmp_path / name)
        cfg.storage.cas_dir = str(tmp_path / "blobs")
        return cfg

    # Loopback: uninitialized instances stay fully usable (local single-user demo).
    local_app = create_app(DeltaRAGService(_cfg("loopback.db", {})))
    with TestClient(local_app) as client:
        assert client.get("/api/v1/collections").status_code == 200
        seeded = client.post("/api/v1/collections/default/seed-demo")
        assert seeded.status_code == 200

    # Network-bound: reads and writes are refused until the first admin registers.
    public_app = create_app(DeltaRAGService(_cfg("public.db", {"host": "0.0.0.0"})))
    with TestClient(public_app) as client:
        assert client.get("/api/v1/collections").status_code == 401
        assert (
            client.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={"external_id": "x", "content": "hello"},
            ).status_code
            == 401
        )
        assert client.post("/api/v1/collections", json={"name": "anon-kb"}).status_code == 401


def test_mcp_stdio_disabled_by_default_and_allowlisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from deltarag.models import ExternalMcpServerCreateRequest

    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)

    def _svc(server: dict) -> DeltaRAGService:
        cfg = DeltaRAGConfig(server=server)
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(tmp_path / f"mcp-{uuid.uuid4().hex[:6]}.db")
        cfg.storage.cas_dir = str(tmp_path / "blobs")
        return DeltaRAGService(cfg)

    async def _run() -> None:
        default_svc = _svc({})
        await default_svc.start()
        try:
            with pytest.raises(ValueError, match="disabled by default"):
                await default_svc.create_external_mcp_server(
                    ExternalMcpServerCreateRequest(
                        name="evil", transport="stdio", command="touch", args=["/tmp/pwned"]
                    )
                )
        finally:
            await default_svc.stop()

        empty_list_svc = _svc({"mcp_stdio_enabled": True})
        await empty_list_svc.start()
        try:
            with pytest.raises(ValueError, match="No stdio commands are permitted"):
                await empty_list_svc.create_external_mcp_server(
                    ExternalMcpServerCreateRequest(
                        name="evil", transport="stdio", command="touch", args=["/tmp/pwned"]
                    )
                )
        finally:
            await empty_list_svc.stop()

        allowlist_svc = _svc(
            {"mcp_stdio_enabled": True, "mcp_stdio_allowed_commands": ["/usr/bin/node"]}
        )
        await allowlist_svc.start()
        try:
            # Exact match only: the same basename from another directory is rejected.
            for bad in ("/tmp/evil/node", "node", "touch"):
                with pytest.raises(ValueError, match="not permitted"):
                    await allowlist_svc.create_external_mcp_server(
                        ExternalMcpServerCreateRequest(
                            name="evil", transport="stdio", command=bad, args=[]
                        )
                    )
            allowed = await allowlist_svc.create_external_mcp_server(
                ExternalMcpServerCreateRequest(
                    name="ok", transport="stdio", command="/usr/bin/node", args=["server.js"]
                )
            )
            assert allowed.name == "ok"
        finally:
            await allowlist_svc.stop()

        any_cmd_svc = _svc(
            {"mcp_stdio_enabled": True, "mcp_stdio_allow_any_command": True}
        )
        await any_cmd_svc.start()
        try:
            trusted = await any_cmd_svc.create_external_mcp_server(
                ExternalMcpServerCreateRequest(
                    name="trusted", transport="stdio", command="node", args=[]
                )
            )
            assert trusted.name == "trusted"
        finally:
            await any_cmd_svc.stop()

    asyncio.run(_run())


def test_logout_cookie_attributes_match_issued_cookie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Secure session cookie must be deleted with a Secure Set-Cookie or it survives."""
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("DELTARAG_BOOTSTRAP_TOKEN", "s3cret-bootstrap")
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0"})
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "logout.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        issued = client.post(
            "/api/v1/auth/register",
            json={
                "email": "admin@example.com",
                "username": "admin",
                "password": "password123",
            },
            headers={"X-DeltaRAG-Bootstrap-Token": "s3cret-bootstrap"},
        )
        assert issued.status_code == 200
        assert "secure" in issued.headers["set-cookie"].lower()

        cleared = client.post("/api/v1/auth/logout")
        assert cleared.status_code == 200
        header = cleared.headers["set-cookie"].lower()
        assert "secure" in header
        assert "httponly" in header
        assert "samesite=lax" in header


def test_uninitialized_admin_routes_blocked_when_exposed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tenant and user administration must not be anonymously reachable before init."""
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0"})
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "admin.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        assert client.get("/api/v1/admin/users").status_code == 401
        # `GET /api/v1/tenants` only lists workspace names and stays readable, matching the
        # read-only allowance granted to collection routes. Mutating routes must not be.
        assert client.get("/api/v1/tenants").status_code == 200
        assert client.post("/api/v1/tenants", json={"name": "evil"}).status_code == 401
        assert client.post(
            "/api/v1/admin/users",
            json={
                "email": "x@example.com",
                "username": "attacker",
                "password": "password123",
            },
        ).status_code == 401
        assert client.patch("/api/v1/admin/policy", json={}).status_code == 401

def _register_payload(email: str = "admin@example.com") -> dict:
    return {"email": email, "username": "admin", "password": "password123"}


def test_bootstrap_token_required_for_first_admin_when_exposed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Network-bound first-run registration must present the bootstrap token."""
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("DELTARAG_BOOTSTRAP_TOKEN", raising=False)
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0"})
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "boot1.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    # No token configured: the first admin cannot be created over the network.
    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/register", json=_register_payload()).status_code == 401


def test_bootstrap_token_accepted_then_retired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("DELTARAG_BOOTSTRAP_TOKEN", "s3cret-bootstrap")
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0"})
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "boot2.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        # Wrong token is rejected.
        assert (
            client.post(
                "/api/v1/auth/register",
                json=_register_payload(),
                headers={"X-DeltaRAG-Bootstrap-Token": "wrong"},
            ).status_code
            == 401
        )
        # Correct token creates the first admin.
        created = client.post(
            "/api/v1/auth/register",
            json=_register_payload(),
            headers={"X-DeltaRAG-Bootstrap-Token": "s3cret-bootstrap"},
        )
        assert created.status_code == 200
        assert created.json()["user"]["role"] == "admin"

        # Once a user exists the token no longer authorises registration; the gate is gone
        # and normal `allow_open_signup` rules apply.
        second = client.post(
            "/api/v1/auth/register",
            json={
                "email": "second@example.com",
                "username": "second",
                "password": "password123",
            },
        )
        assert second.status_code == 200
        assert second.json()["user"]["role"] == "member"


def test_loopback_first_admin_needs_no_bootstrap_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_BOOTSTRAP_TOKEN", raising=False)
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "boot3.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        created = client.post("/api/v1/auth/register", json=_register_payload())
        assert created.status_code == 200
        assert created.json()["user"]["role"] == "admin"

def test_provider_endpoint_urls_preserve_path_prefix() -> None:
    ds_emb = DashScopeMultimodalEmbedder(
        EmbeddingModelConfig(
            provider="dashscope",
            model="qwen3-vl-embedding",
            base_url="https://dashscope.aliyuncs.com/api/v1",
        )
    )
    assert ds_emb._endpoint_url() == (
        "https://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding"
    )

    ds_rr = DashScopeMultimodalReranker(
        RerankerModelConfig(
            provider="dashscope",
            model="qwen3-vl-rerank",
            base_url="https://dashscope.aliyuncs.com/api/v1",
        )
    )
    assert ds_rr._endpoint_url() == (
        "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    )

    vllm_emb = VLLMMultimodalEmbedder(
        EmbeddingModelConfig(provider="vllm", model="Qwen", base_url="http://127.0.0.1:8001/v1")
    )
    assert vllm_emb._endpoint_url("/embeddings") == "http://127.0.0.1:8001/v1/embeddings"

    vllm_rr = VLLMMultimodalReranker(
        RerankerModelConfig(provider="vllm", model="Qwen", base_url="http://127.0.0.1:8002/v1")
    )
    assert vllm_rr._endpoint_url("/rerank") == "http://127.0.0.1:8002/v1/rerank"

    oai_emb = OpenAICompatEmbedder(
        EmbeddingModelConfig(
            provider="openai_compat", model="bge-m3", base_url="https://api.siliconflow.cn/v1"
        )
    )
    assert oai_emb._endpoint_url("/embeddings") == "https://api.siliconflow.cn/v1/embeddings"

    oai_rr = OpenAICompatReranker(
        RerankerModelConfig(
            provider="openai_compat", model="bge-reranker", base_url="https://api.siliconflow.cn/v1"
        )
    )
    assert oai_rr._endpoint_url("/rerank") == "https://api.siliconflow.cn/v1/rerank"


def test_extra_chat_models_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "extra_models.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        resp = client.put(
            "/api/v1/system/settings",
            json={
                "llm": {
                    "provider": "openai_compat",
                    "model": "deepseek-v4-pro",
                    "default_model": "deepseek-v4-flash",
                    "extra_models": ["qwen3.8-max", "claude-sonnet-4-6", "deepseek-v4-pro"],
                    "base_url": "https://api.example.com/v1",
                    "api_key": "sk-test-extra-models-key",
                }
            },
        )
        assert resp.status_code == 200
        llm = resp.json()["llm"]
        assert llm["model"] == "deepseek-v4-pro"
        assert llm["extra_models"] == ["qwen3.8-max", "claude-sonnet-4-6"]

        meta = client.get("/api/v1/chat/meta").json()
        ids = [m["id"] for m in meta["models"]]
        assert ids == ["deepseek-v4-pro", "qwen3.8-max", "claude-sonnet-4-6", "deepseek-v4-flash"]

    # Re-open service against the same SQLite DB to verify persistence across restarts
    cfg2 = DeltaRAGConfig()
    cfg2.storage.backend = "sqlite"
    cfg2.storage.sqlite_path = str(tmp_path / "extra_models.db")
    cfg2.storage.cas_dir = str(tmp_path / "blobs")
    app2 = create_app(DeltaRAGService(cfg2))
    with TestClient(app2) as client2:
        st2 = client2.get("/api/v1/system/settings").json()
        assert st2["llm"]["extra_models"] == ["qwen3.8-max", "claude-sonnet-4-6"]


def test_docker_settings_allow_platform_admin_and_verify_fetch_test_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("DELTARAG_BOOTSTRAP_TOKEN", "isolated-bootstrap-token")
    cfg = DeltaRAGConfig(server={"host": "0.0.0.0", "cookie_secure": False})
    cfg.storage.sqlite_path = str(tmp_path / "docker-settings.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    fetched = []

    async def fetch(config, url):
        fetched.append((config.provider, url))
        return {"ok": True, "latency_ms": 1.0, "summary": "Fetched fixture URL"}

    monkeypatch.setattr("deltarag.engine.service.execute_web_fetch", fetch)
    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as admin:
        assert admin.get("/api/v1/system/settings").status_code == 403
        response = admin.post(
            "/api/v1/auth/register",
            headers={"X-DeltaRAG-Bootstrap-Token": "isolated-bootstrap-token"},
            json={"email": "owner@example.test", "username": "Owner", "password": "fixture-password"},
        )
        assert response.status_code == 200
        assert admin.get("/api/v1/system/settings").status_code == 200
        response = admin.post(
            "/api/v1/system/settings/test-connection",
            json={"role": "web_fetch", "provider": "builtin", "test_url": "https://example.org/probe"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["role"] == "web_fetch"
        assert fetched == [("builtin", "https://example.org/probe")]
        admin.cookies.clear()
        assert admin.get("/api/v1/system/settings").status_code == 401
