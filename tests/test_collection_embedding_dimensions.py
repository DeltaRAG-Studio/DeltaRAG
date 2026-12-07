import asyncio
from pathlib import Path

import pytest
import pytest_asyncio
import test_storage_contract
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.models import ModelProfileUpdate, RoutedSearchRequest, SystemSettingsUpdateRequest

storage_service = test_storage_contract.service

POLICY = "# Incident policy\n\n## Escalation\n\nThe on-call lead must acknowledge a critical incident within fifteen minutes."


def make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "dimensions.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return DeltaRAGService(cfg)


@pytest_asyncio.fixture
async def started_service(tmp_path):
    svc = make_service(tmp_path)
    await svc.start()
    try:
        yield svc
    finally:
        await svc.stop()


async def assert_ready(svc, collection, lineage_id, version, dimensions):
    chunks = await svc.storage.get_version_chunks_with_embeddings(lineage_id, version)
    assert chunks and all(len(chunk.embedding or []) == dimensions for chunk in chunks)
    col = await svc.get_collection(collection)
    toc = await svc.storage.get_toc_vectors_for_versions(col.collection_id, {(lineage_id, version)})
    assert toc and all(len(node.anchor_embedding or []) == dimensions for node in toc)
    response = await svc.search(
        collection_name=collection, query="critical incident acknowledgment"
    )
    assert response.hits and response.channels.dense_text > 0
    assert not any(d.code == "query_embedding_dimension_mismatch" for d in response.degradations)
    assert svc.retrieval_for_collection(col).embedder.dimensions == dimensions


@pytest.mark.parametrize("profile_id", ["", "profile"])
async def test_sync_embeddings_use_collection_width_even_with_a_profile(
    started_service, profile_id
):
    svc = started_service
    profile = ModelProfileUpdate(
        id="profile",
        role="embedding",
        provider="mock",
        model="profile-model",
        dimensions=1024,
    )
    await svc.update_settings(SystemSettingsUpdateRequest(model_profiles=[profile]))
    col = await svc.ensure_collection("narrow", embedding_dim=512, embedding_profile_id=profile_id)
    wide = await svc.ensure_collection("wide", embedding_profile_id=profile_id)
    assert svc.cfg.models.embedding.dimensions == 1024
    assert col.embedding_dim == 512 and wide.embedding_dim == 1024
    assert svc.retrieval_for_collection(col) is not svc.retrieval_for_collection(wide)

    receipt = await svc.upsert_text(
        collection_name=col.name, external_id="policy", text_content=POLICY
    )
    assert receipt.summary.embed_status == "READY"
    await assert_ready(svc, col.name, receipt.lineage_id, receipt.version, 512)
    routed = await svc.routed_search(
        collection_name=col.name,
        request=RoutedSearchRequest(query="critical incident", route_mode="corpus_hybrid"),
    )
    assert routed.search and routed.search.hits
    assert not any(
        d.code == "query_embedding_dimension_mismatch" for d in routed.search.degradations
    )

    saved = await svc.update_settings(SystemSettingsUpdateRequest(model_profiles=[profile]))
    assert not saved.collection_warnings
    with pytest.raises(ValueError, match="immutable"):
        await svc.update_collection(col.name, embedding_dim=768)
    await svc.clear_collection(col.collection_id)
    assert (await svc.get_collection(col.name)).embedding_dim == 512
    rebuilt = await svc.upsert_text(
        collection_name=col.name, external_id="new-policy", text_content=POLICY
    )
    await assert_ready(svc, col.name, rebuilt.lineage_id, rebuilt.version, 512)


@pytest.mark.parametrize("profile_id", ["", "profile"])
def test_create_and_update_empty_kb_width_via_api(tmp_path, profile_id):
    with TestClient(create_app(make_service(tmp_path))) as client:
        if profile_id:
            profile = {
                "id": profile_id,
                "role": "embedding",
                "provider": "mock",
                "model": "profile-model",
            }
            assert client.put(
                "/api/v1/system/settings", json={"model_profiles": [profile]}
            ).is_success
        create = client.post(
            "/api/v1/collections",
            json={"name": "narrow", "embedding_dim": 512, "embedding_profile_id": profile_id},
        )
        assert create.is_success, create.text
        assert create.json()["embedding_dim"] == 512

        path = "/api/v1/collections/narrow"
        update = client.patch(path, json={"embedding_dim": 768, "embedding_profile_id": profile_id})
        assert update.is_success, update.text
        assert update.json()["embedding_dim"] == 768
        response = client.post(
            f"{path}/documents/upsert-text",
            json={"external_id": "policy", "content": POLICY},
        )
        assert response.is_success, response.text
        assert client.patch(path, json={"embedding_dim": 512}).status_code == 409


async def test_global_settings_keep_empty_custom_width_after_restart(tmp_path):
    svc = make_service(tmp_path)
    await svc.start()
    try:
        await svc.ensure_collection("narrow", embedding_dim=512)
        await svc.ensure_collection("explicit-default-width", embedding_dim=1024)
        await svc.update_settings(
            SystemSettingsUpdateRequest.model_validate(
                {
                    "embedding": {
                        "provider": "mock",
                        "model": "new-global",
                        "base_url": "local://mock",
                        "dimensions": 768,
                    },
                }
            )
        )
        assert (await svc.get_collection("default")).embedding_dim == 768
    finally:
        await svc.stop()

    reloaded = make_service(tmp_path)
    await reloaded.start()
    try:
        for name, dimensions in (("narrow", 512), ("explicit-default-width", 1024)):
            col = await reloaded.get_collection(name)
            assert (col.embed_model, col.embedding_dim) == ("new-global", dimensions)
            await reloaded.clear_collection(col.collection_id)
            assert (await reloaded.get_collection(name)).embedding_dim == dimensions
    finally:
        await reloaded.stop()


@pytest.mark.parametrize("legacy", [False, True])
async def test_background_backfill_recovers_mixed_widths_after_restart(
    tmp_path, monkeypatch, legacy
):
    svc = make_service(tmp_path)
    await svc.start()
    await svc._stop_backfill_worker()
    receipts = []
    try:
        for name, dimensions in (("default", 1024), ("narrow", 512)):
            col = await svc.ensure_collection(name, embedding_dim=dimensions)
            engine = svc.diff_engine_for(svc.embedder_for_collection(col))

            async def defer_embedding(**_kwargs):
                return 0

            monkeypatch.setattr(engine, "process_pending_embedding_jobs", defer_embedding)
            receipt = await svc.upsert_text(
                collection_name=name,
                external_id="policy",
                text_content=POLICY,
                async_embed=True,
            )
            assert receipt.summary.embed_status == "PENDING"
            receipts.append((name, receipt.lineage_id, receipt.version, dimensions))
        if legacy:
            await svc.storage.conn.execute("DELETE FROM embedding_jobs WHERE job_kind = 'chunk'")
            await svc.storage.conn.commit()
    finally:
        await svc.stop()

    reloaded = make_service(tmp_path)
    await reloaded.start()
    try:
        async with asyncio.timeout(8):
            for name, *_ in receipts:
                col = await reloaded.get_collection(name)
                while not await reloaded.storage.get_active_toc_vectors(col.collection_id):
                    await asyncio.sleep(0.05)
        for record in receipts:
            await assert_ready(reloaded, *record)
    finally:
        await reloaded.stop()


async def test_queued_file_ingest_with_custom_width(started_service, tmp_path):
    svc = started_service
    path = tmp_path / "policy.md"
    path.write_text(POLICY, encoding="utf-8")
    await svc.ensure_collection("narrow", embedding_dim=512)
    job = await svc.enqueue_file_ingest(
        collection_name="narrow", external_id="policy", file_path=path
    )
    async with asyncio.timeout(8):
        while True:
            job = await svc.get_ingest_job("narrow", job.job_id)
            assert job.status != "FAILED", job.error_message
            if job.status == "READY":
                break
            await asyncio.sleep(0.05)
    await assert_ready(svc, "narrow", job.lineage_id, job.version, 512)


async def test_postgres_dimension_limit_before_write(started_service):
    svc = started_service
    svc.cfg.storage.backend = "postgres"
    with pytest.raises(ValueError, match=r"PostgreSQL supports up to 1024 embedding dimensions\."):
        await svc.ensure_collection("too-wide", embedding_dim=1025)
    assert await svc.get_collection("too-wide") is None
    with pytest.raises(ValueError, match="1024"):
        await svc.update_collection("default", embedding_dim=1025)
    assert (await svc.get_collection("default")).embedding_dim == 1024


async def test_backend_contract_for_custom_width(storage_service):
    svc = storage_service
    col = await svc.ensure_collection("contract-custom-width", embedding_dim=512)
    receipt = await svc.upsert_text(
        collection_name=col.name, external_id="policy", text_content=POLICY
    )
    await assert_ready(svc, col.name, receipt.lineage_id, receipt.version, 512)


async def test_stale_ingestion_cannot_commit_after_empty_kb_changes_width(started_service):
    svc = started_service
    old = await svc.ensure_collection("narrow", embedding_dim=512)
    engine = svc.diff_engine_for(svc.embedder_for_collection(old))
    await svc.update_collection(old.name, embedding_dim=768)
    with pytest.raises(ValueError, match="embedding settings changed during ingestion"):
        await engine.upsert(
            collection=old, external_id="policy", title="Policy", text_content=POLICY
        )
    assert (await svc.get_collection(old.name)).active_chunks == 0

    receipt = await svc.upsert_text(
        collection_name=old.name, external_id="policy", text_content=POLICY
    )
    await assert_ready(svc, old.name, receipt.lineage_id, receipt.version, 768)
