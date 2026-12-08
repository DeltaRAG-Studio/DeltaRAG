from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from deltarag.config import (
    JINA_BASE_URL,
    DeltaRAGConfig,
    EmbeddingModelConfig,
    RerankerModelConfig,
    model_key_env,
)
from deltarag.engine.pricing import CatalogPriceIndex
from deltarag.engine.resource_scopes import MODEL_HOSTS
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.routers.provider_keys import ProviderKeyInput
from deltarag.model_catalog import catalog_service
from deltarag.models import SystemSettingsUpdateRequest
from deltarag.models import TestConnectionRequest as ConnectionRequest
from deltarag.providers import jina
from deltarag.providers.base import ModalInput, RankedItem
from deltarag.providers.factory import create_embedder, create_reranker, inspect_providers_config
from deltarag.token_counts import reported_model_usage


@pytest.fixture
def mock_api(monkeypatch: pytest.MonkeyPatch) -> Callable[[Callable], None]:
    def mount(handler: Callable[[httpx.Request], httpx.Response]) -> None:
        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(jina, "httpx", SimpleNamespace(
            AsyncClient=lambda **kwargs: httpx.AsyncClient(**{**kwargs, "transport": transport}),
        ))

    return mount


async def test_batch_modal_embedding_and_asymmetric_query_tasks(mock_api, monkeypatch):
    monkeypatch.setenv("JINA_API_KEY", "fixture-key")
    requests = []

    def respond(request):
        assert str(request.url) == f"{JINA_BASE_URL}/embeddings"
        assert request.headers["Authorization"] == "Bearer fixture-key"
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(200, json={
            "data": [
                {"index": index, "embedding": [3.0 + index, 4.0] + [0.0] * 126}
                for index in reversed(range(len(body["input"])))
            ],
            "usage": {"total_tokens": 8},
        })

    mock_api(respond)
    cfg = EmbeddingModelConfig(provider="jina", model="jina-embeddings-v4", dimensions=128, batch_size=2)
    embedder = create_embedder(cfg)
    usage = []
    token = reported_model_usage.set(usage)
    try:
        assert embedder.supports_vision
        assert await embedder.embed_items([]) == []
        image = ModalInput(text="visual OCR", image_bytes=b"test")
        vectors = await embedder.embed_items([ModalInput(text="a"), image, ModalInput(text="b")])
        assert [vector[:2] for vector in vectors] == [
            pytest.approx([0.6, 0.8]), pytest.approx([2 ** -0.5, 2 ** -0.5]), pytest.approx([0.6, 0.8]),
        ]
        assert (await embedder.embed_query(image))[:2] == pytest.approx([0.6, 0.8])
    finally:
        reported_model_usage.reset(token)
        await embedder.close()
    assert [r["task"] for r in requests] == ["retrieval.passage", "retrieval.passage", "retrieval.query"]
    assert requests[0]["input"] == [{"text": "a"}, {"image": "data:image/png;base64,dGVzdA=="}]
    assert requests[1]["input"] == [{"text": "b"}]
    assert requests[2]["input"] == [{"image": "data:image/png;base64,dGVzdA=="}]
    assert all(r["embedding_type"] == "float" and r["dimensions"] == 128 for r in requests)
    assert all("normalized" not in r for r in requests)
    assert usage == [(8, None)] * 3


async def test_text_only_embedding_rejects_images_and_wrong_width(mock_api):
    def respond(request):
        assert json.loads(request.content)["input"] == ["OCR caption"]
        assert request.headers["Authorization"] == "Bearer explicit-key"
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    mock_api(respond)
    cfg = EmbeddingModelConfig(
        provider="jina", model="jina-embeddings-v3", base_url=f"{JINA_BASE_URL}/embeddings",
        supports_vision=True, api_key="explicit-key",
    )
    embedder = create_embedder(cfg)
    try:
        assert not embedder.supports_vision
        assert not embedder.supports_input(ModalInput(image_bytes=b"image"))
        with pytest.raises(ValueError, match="text embeddings only"):
            await embedder.embed_query(ModalInput(image_bytes=b"image"))
        with pytest.raises(RuntimeError, match="1024-dimension"):
            await embedder.embed_items([ModalInput(text="OCR caption", image_bytes=b"image")])
    finally:
        await embedder.close()


@pytest.mark.parametrize("model", [
    "jina-reranker-m0", "jina-reranker-v3.5", "jina-reranker-v3", "jina-reranker-v2-base-multilingual",
])
async def test_multimodal_and_text_rerank_contract(mock_api, model):
    supports_vision = model == "jina-reranker-m0"
    image = ModalInput(text="OCR caption", image_bytes=b"page")
    data_uri = "data:image/png;base64,cGFnZQ=="

    def respond(request):
        assert str(request.url) == f"{JINA_BASE_URL}/rerank"
        assert json.loads(request.content) == {
            "model": model,
            "query": {"image": data_uri} if supports_vision else "OCR caption",
            "documents": [{"text": "text passage"}, {"image": data_uri}] if supports_vision else [
                "text passage", "OCR caption",
            ],
            "top_n": 1,
            "return_documents": False,
        }
        return httpx.Response(200, json={"results": [{"index": 1, "relevance_score": 0.94}]})

    mock_api(respond)
    reranker = create_reranker(RerankerModelConfig(
        provider="jina", model=model, base_url="https://api.jina.ai", api_key="fixture-key",
    ))
    try:
        assert reranker.supports_vision is supports_vision
        assert await reranker.rerank(image, [], top_n=5) == []
        assert await reranker.rerank(image, [ModalInput(text="text passage"), image], top_n=1) == [
            RankedItem(index=1, score=0.94),
        ]
    finally:
        await reranker.close()


def test_jina_defaults_health_catalog_and_prices(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "different-provider-key")
    monkeypatch.delenv("JINA_API_KEY", raising=False)
    cfg = DeltaRAGConfig(models={
        "embedding": {"provider": "jina", "model": "jina-embeddings-v3"},
        "reranker": {"provider": "jina", "model": "jina-reranker-m0"},
    })
    embedding, reranker, _ = inspect_providers_config(cfg)
    assert embedding.base_url == reranker.base_url == JINA_BASE_URL
    assert not embedding.configured and not reranker.configured
    assert not embedding.supports_vision and reranker.supports_vision
    monkeypatch.setenv("JINA_API_KEY", "fixture-key")
    assert cfg.models.embedding.resolved_api_key() == cfg.models.reranker.resolved_api_key() == "fixture-key"
    entries, _ = catalog_service().cached_entries()
    models = {entry.model_id: entry for entry in entries if entry.provider == "jina" and entry.source == "builtin"}
    assert set(models) == {
        "jina-embeddings-v4", "jina-embeddings-v3", "jina-reranker-m0", "jina-reranker-v3.5",
        "jina-reranker-v3", "jina-reranker-v2-base-multilingual",
    }
    assert models["jina-embeddings-v4"].dimensions == 1024
    assert models["jina-reranker-v3.5"].context_window == 131072
    assert all(entry.base_url == JINA_BASE_URL and entry.input_price_per_m == 0.05 for entry in models.values())
    assert all(CatalogPriceIndex([]).resolve("jina", model).input_per_m == 0.05 for model in models)
    assert "api.jina.ai" in MODEL_HOSTS
    proxy = EmbeddingModelConfig(provider="jina", base_url="https://private-gateway.example/v1")
    assert proxy.resolved_api_key() == ""
    assert model_key_env("dashscope", "https://dashscope.aliyuncs.com/api/v1", "JINA_API_KEY") == ""


async def test_jina_connection_settings_and_managed_key_rotation(tmp_path: Path, mock_api, monkeypatch):
    monkeypatch.delenv("JINA_API_KEY", raising=False)
    storage = {
        "backend": "sqlite", "sqlite_path": str(tmp_path / "jina.db"), "cas_dir": str(tmp_path / "blobs"),
    }
    seen = []

    def respond(request):
        key = request.headers["Authorization"]
        seen.append(key)
        if key == "Bearer limited-key":
            return httpx.Response(429)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0] * 1024}]})
        return httpx.Response(200, json={"results": [{"index": 1, "relevance_score": 0.94}]})

    mock_api(respond)
    service = DeltaRAGService(DeltaRAGConfig(storage=storage))
    await service.start()
    try:
        spec = {"provider": "jina", "base_url": JINA_BASE_URL}
        embedding = {**spec, "model": "jina-embeddings-v4", "supports_vision": True}
        reranker = {**spec, "model": "jina-reranker-v3.5", "api_key": "explicit-key"}
        settings = await service.update_settings(SystemSettingsUpdateRequest.model_validate({
            "embedding": embedding, "reranker": reranker,
            "model_profiles": [{**embedding, "id": "jina-embedding", "role": "embedding"}],
        }))
        assert settings.embedding.provider == settings.reranker.provider == "jina"
        assert settings.embedding.api_key_env == "JINA_API_KEY"
        assert settings.model_profiles[0].provider == "jina"
        assert settings.reranker.has_api_key and not settings.reranker.supports_vision
        assert "explicit-key" not in settings.model_dump_json()

        for key in ("limited-key", "fallback-key"):
            body = ProviderKeyInput(**spec, label=key, models=[embedding["model"]], key=key)
            fields = body.model_dump(exclude={"key"})
            fields["encrypted"] = service.secret_box.encrypt(body.key.get_secret_value())
            await service.provider_keys.save(None, fields)

        emb_result = await service.test_provider_connection(ConnectionRequest(
            role="embedding", provider="jina", model=embedding["model"],
        ))
        assert emb_result.ok and emb_result.dimensions == 1024
        rr_result = await service.test_provider_connection(ConnectionRequest(role="reranker", **reranker))
        assert rr_result.ok and "ranked 1 docs" in rr_result.detail
        monkeypatch.setenv("JINA_API_KEY", "environment-key")
        rr_result = await service.test_provider_connection(ConnectionRequest(
            role="reranker", provider="jina", model=reranker["model"],
            base_url=f"{JINA_BASE_URL}/rerank",
        ))
        assert rr_result.ok
        assert seen == ["Bearer limited-key", "Bearer fallback-key", "Bearer explicit-key", "Bearer environment-key"]
    finally:
        await service.stop()

    reloaded = DeltaRAGService(DeltaRAGConfig(storage=storage))
    await reloaded.start()
    try:
        assert reloaded.cfg.models.embedding.provider == "jina"
        assert reloaded.cfg.models.reranker.resolved_api_key() == "explicit-key"
        assert reloaded.cfg.models.profile("jina-embedding").provider == "jina"
    finally:
        await reloaded.stop()


@pytest.mark.parametrize(("role", "expected"), [
    ("embedding", {"jina-embeddings-v4", "jina-embeddings-v3"}),
    ("reranker", {"jina-reranker-m0", "jina-reranker-v3.5", "jina-reranker-v3", "jina-reranker-v2-base-multilingual"}),
])
async def test_native_model_discovery_uses_the_supported_role_catalog(tmp_path, mock_api, role, expected):
    from deltarag.models import FetchModelsRequest

    def no_network(request):
        pytest.fail(f"Unexpected model discovery request: {request.url}")

    mock_api(no_network)
    svc = DeltaRAGService(DeltaRAGConfig(storage={
        "sqlite_path": str(tmp_path / "jina.db"), "cas_dir": str(tmp_path / "blobs"),
    }))
    try:
        result = await svc.fetch_provider_models(FetchModelsRequest(role=role, provider="jina", base_url=""))
        assert result.ok and result.source == "curated"
        assert {model["id"] for model in result.models} == expected
    finally:
        await svc.stop()
