from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from test_routed_retrieval import seed
from test_usage_api_interop import _make_service, _register_admin

from deltarag.config import LabConfig, enforce_demo_config
from deltarag.engine.change_retrieval import section_changes
from deltarag.interfaces.api import create_app
from deltarag.models import RoutedSearchRequest, SystemSettingsUpdateRequest, TocNode


def _client(svc):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://test")


@pytest.mark.asyncio
async def test_lab_settings_are_platform_only_persisted_partial_and_demo_locked(tmp_path):
    svc = _make_service(tmp_path)
    settings = "/api/v1/system/settings"
    auth_status = "/api/v1/auth/status"
    await svc.start()
    enabled = {key: True for key in LabConfig().model_dump()}
    try:
        async with _client(svc) as client, _client(svc) as anonymous:
            assert LabConfig().login_prism_stage is True
            assert "lab" not in (await anonymous.get(settings)).json()
            assert (await anonymous.get(auth_status)).json()["login_prism_stage"] is True
            assert (await client.put(settings, json={"lab": enabled})).status_code == 403
            await _register_admin(client)
            user, token = await svc.rbac.register(
                email="workspace@example.com", username="workspace-admin", password="testpassword",
            )
            await svc.rbac.update_user(user["user_id"], tenant_roles={"default": "admin"})
            headers = {"Authorization": f"Bearer {token}"}
            assert (await client.get(settings, headers=headers)).status_code == 403
            assert (await client.put(settings, json={"lab": enabled}, headers=headers)).status_code == 403
            assert (await client.get(settings)).json()["lab"] == LabConfig().model_dump()
            assert (await client.put(settings, json={"lab": {"async_ingest_pipeline": "true"}})).status_code == 422
            assert (await client.put(settings, json={"lab": {"login_prism_stage": 1}})).status_code == 422
            prism = await client.put(settings, json={"lab": {"login_prism_stage": False}})
            assert prism.json()["lab"] == LabConfig(login_prism_stage=False).model_dump()
            public = (await anonymous.get(auth_status)).json()
            assert public["current_user"] is None
            assert public["login_prism_stage"] is False
            assert (await anonymous.get(settings)).status_code == 401
            assert (await client.put(settings, json={"lab": enabled})).json()["lab"] == enabled
            assert (await client.put(settings, json={"lab": {"async_ingest_pipeline": False}})).json()["lab"] == (
                enabled | {"async_ingest_pipeline": False}
            )
            overrides = {"async_ingest_pipeline": False, "login_prism_stage": False}
            assert (await client.put(settings, json={"lab": {"login_prism_stage": False}})).json()["lab"] == (
                enabled | overrides
            )
            stored, _ = await svc.storage.get_setting("runtime_config")
            assert stored["lab"] == enabled | overrides
            svc.cfg.demo.enabled = True
            enforce_demo_config(svc.cfg)
            assert (await client.put(settings, json={"lab": enabled})).status_code == 403
            assert (await client.get(settings)).json()["lab"] == LabConfig().model_dump()
            assert (await anonymous.get(auth_status)).json()["login_prism_stage"] is True
    finally:
        await svc.stop()
    restarted = _make_service(tmp_path)
    await restarted.start()
    try:
        assert restarted.cfg.lab.model_dump() == enabled | overrides
        async with _client(restarted) as anonymous:
            assert (await anonymous.get(auth_status)).json()["login_prism_stage"] is False
    finally:
        await restarted.stop()


@pytest.mark.asyncio
async def test_routed_blend_and_historical_defaults(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        doc = await seed(svc)
        await svc.update_settings(SystemSettingsUpdateRequest(
            lab=LabConfig(routed_retrieval_default=True, historical_tree_boost_default=True),
        ))
        run = AsyncMock(wraps=svc.routed_search)
        monkeypatch.setattr(svc, "routed_search", run)
        valid = datetime.now(UTC)
        res = await svc.search(
            collection_name="default", query="section access", temporal_mode="point_in_time",
            at_time=valid, lineage_ids=["guide.md"],
        )
        assert res.hits and res.historical_tree_boost
        req = run.await_args.kwargs["request"]
        assert req.route_mode == "blended" and req.lineage_ids == [doc.lineage_id]
        res = await svc.search(
            collection_name="default", query="access", temporal_mode="point_in_time",
            at_time=valid, historical_tree_boost=False,
        )
        assert not res.historical_tree_boost
        hits, _, _ = await svc.search_multi(
            collection_names=["default"], query="orchid", lineage_ids=[doc.lineage_id],
        )
        assert hits and run.await_args.kwargs["request"].route_mode == "blended"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_async_ingest_toggle_keeps_sync_receipt_and_returns_job_when_enabled(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        async with _client(svc) as client:
            await _register_admin(client)
            endpoint = "/api/v1/collections/default/documents/upsert-file"
            response = await client.post(endpoint, files={"file": ("sync.txt", b"a test document")})
            assert response.status_code == 200 and "job_id" not in response.json()
            settings = "/api/v1/system/settings"
            assert (await client.put(settings, json={"lab": {"async_ingest_pipeline": True}})).status_code == 200
            response = await client.post(endpoint, files={"file": ("async.txt", b"a queued test document")})
            assert response.status_code == 202, response.text
            job_id = response.json()["job_id"]
            assert (await svc.get_ingest_job("default", job_id)).external_id == "async.txt"
    finally:
        await svc.stop()


def _node(title, page, content_hash, parent=""):
    path = f"{parent} > {title}" if parent else title
    return TocNode(node_id=path, title=title, level=2 if parent else 1, section_path=path,
                   page_num=page, node_hash=content_hash)


def test_tree_changes_distinguish_add_remove_move_rename():
    before = [_node("Old heading", 3, "a"), _node("Then", 5, "b"), _node("Gone", 6, "c")]
    after = [_node("New heading", 3, "a"), _node("Then", 7, "b"), _node("New", 8, "d")]
    result = section_changes("lineage", "guide", 1, 2, before, after)
    assert [(ch.change_type, ch.section_path) for ch in result.changes] == [
        ("renamed", "New heading"), ("moved", "Then"), ("added", "New"), ("removed", "Gone"),
    ]
    assert result.changes[0].previous_section_path == "Old heading"


@pytest.mark.asyncio
async def test_explicit_version_route_never_calls_embedder_and_respects_snapshot(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        doc = await seed(svc)
        await seed(svc, marker="replacement", target="New Keys")
        req = RoutedSearchRequest(lineage_id=doc.lineage_id, version_a=1, version_b=2)
        svc.cfg.lab.tree_diff_change_routing = False
        with pytest.raises(ValueError, match="lab setting"):
            await svc.routed_search(collection_name="default", request=req)
        svc.cfg.lab.tree_diff_change_routing = True
        no_model = AsyncMock(side_effect=AssertionError("should not run embedding"))
        monkeypatch.setattr(svc.embedder, "embed_query", no_model)
        result = await svc.routed_search(collection_name="default", request=req)
        assert result.selected_mode == "tree_diff" and result.search is None
        assert result.section_changes.version_b == 2 and result.section_changes.changes
        assert {ch.change_type for ch in result.section_changes.changes} >= {"modified"}
        no_model.assert_not_awaited()
        with pytest.raises(KeyError, match="at the requested snapshot"):
            await svc.routed_search(collection_name="default", request=req.model_copy(update={
                "at_tx_time": datetime.now(UTC) - timedelta(days=1),
            }))
        response = await svc.search(
            collection_name="default", query="changes", temporal_mode="timeline_diff",
            lineage_ids=[doc.lineage_id],
        )
        assert response.section_changes.version_b == 2
        no_model.assert_not_awaited()
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_rrf_visual_reservation_can_change_final_top_k(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        doc = await seed(svc)
        col = await svc.get_collection("default")
        chunks = await svc.storage.get_section_chunks(doc.lineage_id, 1)
        text, graphic = chunks[0], chunks[1].model_copy(update={"modality": "visual_region"})
        entries = [{
            "chunk": ch, "collection_id": col.collection_id, "collection_name": col.name,
            "vector_score": None, "visual_score": vis, "bm25_score": None,
            "fused": score, "tree_prior_score": None,
        } for ch, vis, score in [(text, None, 1.0), (graphic, 0.5, 0.5)]]

        async def recall(*args, **kwargs):
            return entries, 0.0, 0.0

        for enabled, fusion, expected in [
            (False, "rrf", "text"), (True, "rrf", "visual_region"), (True, "potas", "text"),
        ]:
            if enabled != svc.cfg.lab.rrf_visual_slot_reservation_no_rerank:
                await svc.update_settings(SystemSettingsUpdateRequest(
                    lab=LabConfig(rrf_visual_slot_reservation_no_rerank=enabled),
                ))
            monkeypatch.setattr(svc.retrieval, "_recall_and_fuse_collection", recall)
            result = await svc.search(collection_name="default", query="orchid", fusion_mode=fusion, top_k=1)
            assert result.hits[0].chunk.modality == expected
    finally:
        await svc.stop()


async def test_concurrent_lab_patches_preserve_values_and_running_providers(tmp_path, monkeypatch):
    import asyncio

    svc = _make_service(tmp_path)
    await svc.start()
    try:
        rebuild = AsyncMock()
        monkeypatch.setattr(svc, "_rebuild_runtime_components", rebuild)
        patches = (
            LabConfig(routed_retrieval_default=True),
            LabConfig(rrf_visual_slot_reservation_no_rerank=True),
        )
        await asyncio.gather(*(svc.update_settings(SystemSettingsUpdateRequest(lab=patch)) for patch in patches))
        assert svc.cfg.lab.routed_retrieval_default
        assert svc.cfg.lab.rrf_visual_slot_reservation_no_rerank
        assert svc.retrieval.rrf_visual_slot_reservation_no_rerank
        rebuild.assert_not_awaited()
    finally:
        await svc.stop()
