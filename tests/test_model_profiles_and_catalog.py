from __future__ import annotations

from pathlib import Path

import pytest

from deltarag.config import DeltaRAGConfig, enforce_demo_config
from deltarag.engine import service as service_module
from deltarag.engine.service import DeltaRAGService
from deltarag.models import (
    ModelProfileUpdate,
    ProviderRoleUpdate,
    SystemSettingsUpdateRequest,
)


def _make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "profiles.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return DeltaRAGService(cfg)


VISION_EMBED = ModelProfileUpdate(
    id="emb_vision",
    role="embedding",
    provider="mock",
    model="mock-vision-embed",
    base_url="local://mock",
    dimensions=1024,
    supports_vision=True,
)
TEXT_EMBED = ModelProfileUpdate(
    id="emb_text",
    role="embedding",
    provider="mock",
    model="mock-text-embed",
    base_url="local://mock",
    dimensions=512,
    supports_vision=False,
)
TEXT_RERANK = ModelProfileUpdate(
    id="rr_text",
    role="reranker",
    provider="mock",
    model="mock-text-rerank",
    base_url="local://mock",
    supports_vision=False,
)


async def test_rerank_budget_defaults_and_preserves_explicit_values(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    assert svc.cfg.models.reranker.top_n_candidates == svc.retrieval.rerank_candidates == 8
    demo = DeltaRAGConfig(demo={"enabled": True})
    assert enforce_demo_config(demo).models.reranker.top_n_candidates == 8

    await svc.start()
    try:
        response = await svc.update_settings(
            SystemSettingsUpdateRequest(
                reranker=ProviderRoleUpdate(
                    provider="mock", model="qwen3-vl-rerank", base_url="", top_n_candidates=20
                ),
                model_profiles=[TEXT_RERANK],
            )
        )
        assert response.reranker.top_n_candidates == svc.retrieval.rerank_candidates == 20
        assert response.model_profiles[0].top_n_candidates == 8
        default_profile = TEXT_RERANK.model_copy(update={"id": "rr_default"})

        response = await svc.update_settings(
            SystemSettingsUpdateRequest(
                model_profiles=[TEXT_RERANK.model_copy(update={"top_n_candidates": 1}), default_profile],
            )
        )
        assert {p.id: p.top_n_candidates for p in response.model_profiles} == {
            "rr_text": 1, "rr_default": 8
        }
        for name, profile_id, budget in (("small", "rr_text", 1), ("normal", "rr_default", 8)):
            col = await svc.ensure_collection(name, rerank_profile_id=profile_id)
            assert svc.retrieval_for_collection(col).rerank_candidates == budget
            await svc.upsert_text(
                collection_name=name, external_id="budget.md", text_content="Rerank budget check.",
            )

        results, _, _ = await svc.search_multi(
            collection_names=["small", "normal"], query="rerank budget", top_k=2
        )
        assert {name for name, _ in results} == {"small", "normal"}
    finally:
        await svc.stop()

    reloaded = _make_service(tmp_path)
    await reloaded.start()
    try:
        assert reloaded.retrieval.rerank_candidates == 20
        profile = reloaded.cfg.models.profile("rr_text")
        assert profile is not None and profile.top_n_candidates == 1
    finally:
        await reloaded.stop()


@pytest.mark.asyncio
async def test_profile_pool_persists_and_masks_keys(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        embed = VISION_EMBED.model_copy(update={"api_key": "sk-test-123"})
        response = await svc.update_settings(
            SystemSettingsUpdateRequest(model_profiles=[embed, TEXT_EMBED, TEXT_RERANK])
        )
        assert {p.id for p in response.model_profiles} == {"emb_vision", "emb_text", "rr_text"}
        masked = next(p for p in response.model_profiles if p.id == "emb_vision")
        assert masked.has_api_key is True
        assert "sk-test-123" not in masked.api_key_masked

        # Persisted through the encrypted runtime settings row, not plaintext.
        row = await svc.storage.get_setting(service_module.RUNTIME_SETTINGS_KEY)
        assert row is not None
        raw = str(row[0])
        assert "sk-test-123" not in raw
        assert "emb_vision" in raw

        reloaded = _make_service(tmp_path)
        await reloaded.start()
        try:
            assert reloaded.cfg.models.profile("emb_vision") is not None
            assert reloaded.cfg.models.profile("emb_vision").resolved_api_key() == "sk-test-123"
        finally:
            await reloaded.stop()
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_collection_binds_per_profile_and_locks_embedding(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.update_settings(
            SystemSettingsUpdateRequest(model_profiles=[VISION_EMBED, TEXT_EMBED, TEXT_RERANK])
        )
        col = await svc.ensure_collection(
            "kb_vis",
            embedding_profile_id="emb_text",
            rerank_profile_id="rr_text",
        )
        assert col.embed_model == "mock-text-embed"
        assert col.embedding_dim == 512
        assert col.embedding_profile_id == "emb_text"
        assert col.rerank_profile_id == "rr_text"
        assert svc.embedder_for_collection(col).dimensions == 512

        # Ingestion uses the bound model and keeps the collection width.
        receipt = await svc.upsert_text(
            collection_name="kb_vis",
            external_id="doc.md",
            text_content="# Title\nA short deterministic paragraph.",
        )
        assert receipt.summary.embed_status == "READY"
        col = await svc.get_collection("kb_vis")
        assert col is not None and col.has_vectors is True

        with pytest.raises(ValueError, match="immutable"):
            await svc.update_collection("kb_vis", embedding_profile_id="emb_vision")

        # Rerankers never change stored vectors, so they stay switchable.
        updated = await svc.update_collection("kb_vis", rerank_profile_id="")
        assert updated.rerank_profile_id == ""

        # Removing a profile still referenced by an indexed base is rejected.
        with pytest.raises(ValueError, match="still uses"):
            await svc.update_settings(SystemSettingsUpdateRequest(deleted_profile_ids=["emb_text"]))

        # Clearing drops the vectors and releases the binding.
        await svc.clear_collection(col.collection_id)
        cleared = await svc.get_collection("kb_vis")
        assert cleared is not None
        assert cleared.embedding_profile_id == ""
        assert cleared.has_vectors is False
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_multimodal_binding_requires_vision_models(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.update_settings(
            SystemSettingsUpdateRequest(model_profiles=[VISION_EMBED, TEXT_EMBED, TEXT_RERANK])
        )
        with pytest.raises(ValueError, match="vision-capable embedding"):
            await svc.ensure_collection(
                "kb_images",
                embedding_profile_id="emb_text",
                rerank_profile_id="rr_text",
                requires_vision=True,
            )

        with pytest.raises(ValueError, match="global embedding model outputs"):
            await svc.ensure_collection("kb_bad_width", embedding_dim=512)

        ok = await svc.ensure_collection(
            "kb_ok",
            embedding_profile_id="emb_vision",
            requires_vision=True,
        )
        assert ok.requires_vision is True
        assert svc.embedder_for_collection(ok).supports_vision is True
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_catalog_merges_live_metadata_and_falls_back_offline(monkeypatch) -> None:
    from deltarag.model_catalog import ModelCatalogService
    from deltarag.models import ModelCatalogEntry

    async def _offline(self):
        return [], [], "offline"

    offline = ModelCatalogService()
    monkeypatch.setattr(offline, "_fetch_remote", _offline.__get__(offline))
    response = await offline.load(refresh=True)
    assert response.source == "builtin"
    assert response.models
    embedding = offline.filter(response, role="embedding", query="qwen3-vl")
    assert embedding and embedding[0].dimensions == 1024
    assert embedding[0].supports_vision is True

    async def _live(self):
        return (
            [
                ModelCatalogEntry(
                    id="dashscope/qwen3-vl-embedding",
                    model_id="qwen3-vl-embedding",
                    name="Qwen3-VL Embedding",
                    provider="dashscope",
                    provider_label="Alibaba",
                    role_hint="embedding",
                    context_window=65536,
                    supports_vision=True,
                    input_modalities=["text", "image"],
                    source="models.dev",
                )
            ],
            ["models.dev"],
            "",
        )

    live = ModelCatalogService()
    monkeypatch.setattr(live, "_fetch_remote", _live.__get__(live))
    merged = await live.load(refresh=True)
    assert merged.source == "live"
    enriched = next(
        e for e in merged.models if e.role_hint == "embedding" and e.model_id == "qwen3-vl-embedding"
    )
    assert enriched.dimensions == 1024
    assert enriched.context_window == 65536


@pytest.mark.asyncio
async def test_rest_api_model_pool_and_collection_bindings(tmp_path: Path, monkeypatch) -> None:
    import httpx

    from deltarag.interfaces.api import create_app
    from deltarag.model_catalog import catalog_service

    async def _no_remote():
        return [], [], "offline"

    monkeypatch.setattr(catalog_service(), "_fetch_remote", _no_remote)

    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.put(
                "/api/v1/system/settings",
                json={
                    "model_profiles": [
                        {
                            "id": "emb_text",
                            "role": "embedding",
                            "provider": "mock",
                            "model": "mock-text-embed",
                            "base_url": "local://mock",
                            "dimensions": 512,
                            "supports_vision": False,
                        }
                    ]
                },
            )
            assert r.status_code == 200, r.text
            assert [p["id"] for p in r.json()["model_profiles"]] == ["emb_text"]

            r = await client.get("/api/v1/collections/model-options")
            assert r.status_code == 200
            options = r.json()
            assert [p["id"] for p in options] == ["emb_text"]
            assert "api_key_masked" in options[0]

            r = await client.post(
                "/api/v1/collections",
                json={
                    "name": "kb_bound",
                    "description": "bound",
                    "embedding_profile_id": "emb_text",
                },
            )
            assert r.status_code == 200, r.text
            col = r.json()
            assert col["embed_model"] == "mock-text-embed"
            assert col["embedding_dim"] == 512

            # Index something so the embedding model becomes immutable.
            receipt = await svc.upsert_text(
                collection_name="kb_bound",
                external_id="a.md",
                text_content="# A\nBound model paragraph.",
            )
            assert receipt.summary.embed_status == "READY"

            r = await client.patch(
                "/api/v1/collections/kb_bound",
                json={"embedding_profile_id": ""},
            )
            assert r.status_code == 409
            assert "immutable" in r.json()["detail"]

            # Catalog endpoint returns the builtin baseline without network access.
            r = await client.get("/api/v1/system/model-catalog?role=embedding&q=qwen3-vl")
            assert r.status_code == 200
            assert r.json()["models"]
            assert r.json()["models"][0]["dimensions"] == 1024
    finally:
        await svc.stop()
