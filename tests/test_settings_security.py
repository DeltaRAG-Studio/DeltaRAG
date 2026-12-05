from __future__ import annotations

import json
import os
import stat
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

    # Verify POSIX 0o600 permissions on generated key file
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
