import json
from pathlib import Path

import httpx
import pytest

from deltarag.config import DeltaRAGConfig, EmbeddingModelConfig, LLMModelConfig
from deltarag.dashscope_endpoints import DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST
from deltarag.engine.resource_scopes import MODEL_HOSTS, scoped_https
from deltarag.engine.service import DeltaRAGService
from deltarag.models import (
    FetchModelsRequest,
    ModelProfileUpdate,
    SystemSettingsUpdateRequest,
)
from deltarag.models import (
    TestConnectionRequest as ConnectionRequest,
)


def config(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "dashscope.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return cfg


@pytest.mark.parametrize("host", [DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST])
async def test_dashscope_chat_profiles_keep_the_region(tmp_path, host):
    native = f"https://{host}/api/v1"
    compatible = f"https://{host}/compatible-mode/v1"
    svc = DeltaRAGService(config(tmp_path))
    await svc.start()
    try:
        with pytest.raises(ValueError):
            scoped_https(f"https://{host}.example.test/api/v1", MODEL_HOSTS)
        assert scoped_https(native, MODEL_HOSTS) == native
        profile = ModelProfileUpdate(
            id="regional",
            provider="dashscope",
            role="llm",
            model="qwen-plus",
            base_url=native,
            api_key="saved-regional",
        )
        await svc.update_settings(SystemSettingsUpdateRequest(model_profiles=[profile]))
        llm = svc.resolve_chat_llm_config("qwen-plus")
        assert (llm.provider, llm.base_url, llm.resolved_api_key()) == (
            "openai_compat",
            compatible,
            "saved-regional",
        )
        await svc.update_settings(
            SystemSettingsUpdateRequest(
                model_profiles=[
                    profile.model_copy(update={"base_url": compatible, "api_key": None})
                ],
            )
        )
        llm = svc.resolve_chat_llm_config("qwen-plus")
        assert (llm.base_url, llm.resolved_api_key()) == (compatible, "saved-regional")
    finally:
        await svc.stop()


@pytest.mark.parametrize("saved_host", [DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST])
async def test_models_and_connection_use_only_same_region_keys(tmp_path, monkeypatch, saved_host):
    cfg = config(tmp_path)
    cfg.models.llm = LLMModelConfig(
        base_url=f"https://{saved_host}/compatible-mode/v1",
        api_key="saved-global",
    )
    svc = DeltaRAGService(cfg)
    seen = []

    def respond(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "qwen-plus"}], "choices": []})

    monkeypatch.setattr(
        "deltarag.engine.service.runtime_model_client",
        lambda *_args, **_kwargs: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    await svc.start()
    try:
        profile = ModelProfileUpdate(
            id="regional",
            provider="dashscope",
            role="llm",
            model="qwen-plus",
            base_url=f"https://{saved_host}/compatible-mode/v1",
            api_key="saved-profile",
        )
        await svc.update_settings(SystemSettingsUpdateRequest(model_profiles=[profile]))
        for host in (DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST, f"{saved_host}.example.test"):
            official = host in {DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST}
            native = f"https://{host}/api/v1"
            compatible = f"https://{host}/compatible-mode/v1" if official else native
            for profile_id in (None, "regional"):
                expected_key = "saved-profile" if profile_id else "saved-global"
                authorization = f"Bearer {expected_key}" if host == saved_host else None
                models = await svc.fetch_provider_models(
                    FetchModelsRequest(
                        provider="dashscope",
                        base_url=native,
                        profile_id=profile_id,
                    )
                )
                assert models.ok and models.models[0]["id"] == "qwen-plus"
                assert seen[-1] == (f"{compatible}/models", authorization)

                connected = await svc.test_provider_connection(
                    ConnectionRequest(
                        role="llm",
                        provider="dashscope",
                        model="qwen-plus",
                        base_url=native,
                        profile_id=profile_id,
                    )
                )
                assert connected.ok
                assert seen[-1] == (f"{compatible}/chat/completions", authorization)

        direct = await svc.fetch_provider_models(
            FetchModelsRequest(
                provider="dashscope",
                base_url=f"https://{saved_host}/compatible-mode/v1/models",
                api_key="explicit",
            )
        )
        assert direct.ok
        assert seen[-1] == (f"https://{saved_host}/compatible-mode/v1/models", "Bearer explicit")

        new_host = DASHSCOPE_INTL_HOST if saved_host == DASHSCOPE_CN_HOST else DASHSCOPE_CN_HOST
        await svc.update_settings(
            SystemSettingsUpdateRequest(
                model_profiles=[
                    profile.model_copy(
                        update={
                            "base_url": f"https://{new_host}/api/v1",
                            "api_key": None,
                        }
                    )
                ],
            )
        )
        assert svc.cfg.models.profile("regional").api_key is None
    finally:
        await svc.stop()


def test_dashscope_environment_credentials_are_region_specific(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "mainland")
    monkeypatch.setenv("DASHSCOPE_INTL_API_KEY", "overseas")
    for model in (EmbeddingModelConfig, LLMModelConfig):
        assert (
            model(base_url=f"https://{DASHSCOPE_CN_HOST}/api/v1").resolved_api_key() == "mainland"
        )
        assert (
            model(base_url=f"https://{DASHSCOPE_INTL_HOST}/api/v1").resolved_api_key() == "overseas"
        )
        assert not model(base_url=f"https://{DASHSCOPE_CN_HOST}.example.test/v1").resolved_api_key()


@pytest.mark.parametrize("host", [DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST])
async def test_native_dashscope_connections_pass_dimensions_and_region_key(
    tmp_path, monkeypatch, host
):
    cfg = config(tmp_path)
    seen = []
    async_client = httpx.AsyncClient

    def respond(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "output": {
                    "embeddings": [{"embedding": [1.0] * 1024}],
                    "results": [{"index": 0, "relevance_score": 0.9}],
                },
            },
        )

    monkeypatch.setattr(
        "deltarag.providers.dashscope.httpx.AsyncClient",
        lambda **kwargs: async_client(**{**kwargs, "transport": httpx.MockTransport(respond)}),
    )
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        native = f"https://{host}/api/v1"
        settings = {
            "embedding": {
                "provider": "dashscope",
                "model": "qwen3-vl-embedding",
                "base_url": native,
                "api_key": "embedding-regional",
                "dimensions": 512,
            },
            "reranker": {
                "provider": "dashscope",
                "model": "qwen3-vl-rerank",
                "base_url": native,
                "api_key": "reranker-regional",
            },
        }
        await svc.update_settings(SystemSettingsUpdateRequest.model_validate(settings))
        for role, entry in settings.items():
            probe = {**entry, "role": role, "api_key": None}
            result = await svc.test_provider_connection(ConnectionRequest.model_validate(probe))
            assert result.ok, result.detail
            assert seen[-1].url.host == host
            assert seen[-1].url.path.startswith("/api/v1/services/")
            assert seen[-1].headers["authorization"] == f"Bearer {role}-regional"
            if role == "embedding":
                assert result.dimensions == 512
                assert json.loads(seen[-1].content)["parameters"]["dimension"] == 512

            other = DASHSCOPE_INTL_HOST if host == DASHSCOPE_CN_HOST else DASHSCOPE_CN_HOST
            count = len(seen)
            probe["base_url"] = f"https://{other}/api/v1"
            assert not (
                await svc.test_provider_connection(ConnectionRequest.model_validate(probe))
            ).ok
            assert len(seen) == count
    finally:
        await svc.stop()
