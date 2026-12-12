from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import test_storage_contract
from fastapi.testclient import TestClient
from test_demo_mode import _make_demo_config
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import mcp_server
from deltarag.interfaces.api import create_app
from deltarag.models import RoutedSearchRequest

storage_service = test_storage_contract.service


def guide(marker: str, target: str = "Keys") -> str:
    return (
        "# Operations Handbook\n\n"
        f"## 1 Access\n\nOrchid checkpoint {marker} governs production access. See Section 2 for details.\n\n"
        f"## 2 {target}\n\nRotate signing keys every sixty days.\n\n"
        "## 3 Recovery\n\nThe emergency restoration playbook is managed by operations.\n"
    )


async def seed(service, *, external_id="guide.md", marker="evergreen", collection="default", **options):
    return await service.upsert_text(
        collection_name=collection, external_id=external_id,
        text_content=guide(marker, options.pop("target", "Keys")), **options,
    )


@pytest.mark.asyncio
async def test_routes_channels_scope_and_one_query_embedding(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    # Exercise per-request embedding counts and a provider outage without warm cache hits.
    svc.cfg.lab.search_model_cache = False
    await svc.start()
    try:
        doc = await seed(svc)
        decoy = await svc.upsert_text(
            collection_name="default", external_id=doc.lineage_id,
            text_content="# Unrelated\n\nOrchid is also a flower that grows in a tropical forest.",
        )
        calls = 0
        embed = svc.embedder.embed_query

        async def track(modal):
            nonlocal calls
            calls += 1
            return await embed(modal)

        monkeypatch.setattr(svc.embedder, "embed_query", track)

        async def run(**kwargs):
            return await svc.routed_search(collection_name="default", request=RoutedSearchRequest(**kwargs))

        corpus = await run(query="orchid checkpoint")
        assert corpus.selected_mode == "corpus_hybrid" and corpus.routing_reason == "corpus_scope"
        assert corpus.search.fusion_mode == "potas" and corpus.search.channels.lexical
        assert corpus.search.result_status == "ok" and corpus.search.vector_readiness == "ready"
        scoped = await run(query="orchid checkpoint", route_mode="corpus_hybrid", lineage_id=doc.lineage_id)
        assert {hit.chunk.lineage_id for hit in scoped.search.hits} == {doc.lineage_id}
        short = await run(query="orchid", lineage_id=decoy.lineage_id)
        assert short.selected_mode == "corpus_hybrid"
        explicit = await run(
            external_id=doc.external_id, section_path="Operations Handbook > 1 Access",
            max_section_chunks=1,
        )
        assert explicit.selected_mode == "tree_drilldown" and explicit.search is None
        assert explicit.drilldown_status == "ok" and explicit.routing_reason == "section_path"
        section = explicit.drilldown[0]
        assert len(section.chunks) == 1
        assert any(edge.target_section_path.endswith("2 Keys")
                   for edges in section.cross_refs.values() for edge in edges)
        structural = await run(query="Section 1 access", lineage_id=doc.lineage_id)
        assert structural.selected_mode == "blended" and structural.search is not None
        assert structural.routing_signals["structural_cue"].casefold() == "section"
        before = calls
        blended = await run(query="orchid checkpoint", external_id=doc.external_id)
        assert calls == before + 1
        assert blended.selected_mode == "blended" and blended.search.hits and blended.drilldown
        before = calls
        located = await run(query="keys signing", route_mode="tree_drilldown")
        assert calls == before + 1
        assert located.drilldown[0].lineage_id == doc.lineage_id
        assert "outline_lexical" in located.drilldown[0].matched_by
        assert "outline_vector" in located.drilldown[0].matched_by
        explicit_blend = await run(query="orchid checkpoint", route_mode="blended")
        assert explicit_blend.search.hits and explicit_blend.drilldown[0].lineage_id == doc.lineage_id
        missing = await run(external_id=doc.external_id, section_path="missing")
        assert missing.drilldown_status == "no_visible_content"

        async def offline(_):
            raise RuntimeError("offline fixture")

        monkeypatch.setattr(svc.embedder, "embed_query", offline)
        degraded = await run(query="orchid", route_mode="blended", lineage_id=doc.lineage_id)
        assert degraded.search.hits and degraded.drilldown
        assert "query_embedding_failed" in {event.code for event in degraded.search.degradations}
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_experimental_intent_routing_preserves_snapshot_and_separates_channels(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        now = datetime.now(UTC)
        first = await seed(svc, marker="ORIGINAL", valid_from=now - timedelta(days=2))
        await seed(svc, marker="FUTURE", target="Replacement", valid_from=now + timedelta(days=1))
        options = {
            "lineage_id": first.lineage_id, "intent_routing": True,
            "at_time": now, "at_tx_time": first.committed_at,
        }

        async def run(query, **overrides):
            return await svc.routed_search(collection_name="default", request=RoutedSearchRequest(
                query=query, **{**options, **overrides},
            ))

        structure = await run("Show me Section 2.")
        assert structure.selected_mode == "tree_drilldown" and structure.search is None
        assert structure.drilldown[0].section_path.endswith("2 Keys")
        assert structure.drilldown[0].version == first.version

        content = await run("Rotate signing keys every sixty days")
        assert content.selected_mode == "corpus_hybrid" and not content.drilldown
        assert content.search.hits and not content.search.tree_boost_enabled

        mixed = await run("How often does Section 2 require key rotation?")
        assert mixed.selected_mode == "blended" and mixed.search.hits
        assert mixed.drilldown[0].section_path == structure.drilldown[0].section_path
        assert "hybrid_hit" not in mixed.drilldown[0].matched_by
        assert mixed.search.snapshot_valid_time == mixed.drilldown[0].at_time == now
        assert mixed.search.snapshot_tx_time == mixed.drilldown[0].at_tx_time == first.committed_at
        assert {hit.chunk.version for hit in mixed.search.hits} == {first.version}

        paraphrase = await run("Which subsection discusses signing keys?")
        assert paraphrase.selected_mode == "blended" and paraphrase.search.hits
        assert paraphrase.drilldown[0].section_path.endswith("2 Keys")
        unknown = await run("Section 21")
        assert unknown.search is not None
        ordinary = await run("Section 2", intent_routing=False)
        assert ordinary.selected_mode == "blended" and ordinary.routing_reason == "single_long_document"
        unscoped = await run("Section 2", lineage_id=None)
        assert unscoped.selected_mode == "corpus_hybrid" and unscoped.routing_reason == "corpus_scope"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_bitemporal_routing_matches_tree_and_search(storage_service):
    svc = storage_service
    now = datetime.now(UTC)
    day = timedelta(days=1)
    first = await seed(svc, marker="FIRSTVERSION", valid_from=now - 60 * day)
    corrected = await seed(
        svc, marker="CORRECTEDVERSION", target="New-Keys", title="retroactive mutable title",
        valid_from=now - 30 * day, valid_to=now - 10 * day,
    )
    future = await seed(svc, marker="FUTUREVERSION", title="future mutable title", valid_from=now + 10 * day)
    assert future.staged

    for valid, tx, expected, expected_ref, version in [
        (now - 20 * day, first.committed_at, "FIRSTVERSION", "2 Keys", first.version),
        (now - 20 * day, corrected.committed_at, "CORRECTEDVERSION", "2 New-Keys", corrected.version),
        (now - 10 * day, future.committed_at, "FIRSTVERSION", "2 Keys", first.version),
        (now, future.committed_at, "FIRSTVERSION", "2 Keys", first.version),
    ]:
        request = RoutedSearchRequest(
            query="orchid checkpoint", route_mode="blended", lineage_id=first.lineage_id,
            section_path="Operations Handbook > 1 Access", at_time=valid, at_tx_time=tx,
        )
        result = await svc.routed_search(collection_name="default", request=request)
        nav = await svc.browse_doc_tree(
            collection_name="default", lineage_id=first.lineage_id, at_time=valid,
            at_tx_time=tx, section_path=request.section_path,
        )
        assert result.search.snapshot_valid_time == valid and result.search.snapshot_tx_time == tx
        assert len(result.drilldown) == 1 and result.drilldown[0].version == version == nav["version"]
        section = result.drilldown[0]
        assert {c.chunk_id for c in section.chunks} == {c["chunk_id"] for c in nav["chunks"]}
        assert expected in section.chunks[0].text_content and "FUTUREVERSION" not in result.model_dump_json()
        assert "future mutable title" not in result.model_dump_json()
        visible = await svc.storage.get_lineage_chunks_at(first.lineage_id, valid, tx)
        assert {hit.chunk.chunk_id for hit in result.search.hits} <= {chunk.chunk_id for chunk in visible}
        incompatible = "FIRSTVERSION" if expected == "CORRECTEDVERSION" else "CORRECTEDVERSION"
        assert incompatible not in result.model_dump_json()
        assert any(edge.target_section_path.endswith(expected_ref)
                   for edges in section.cross_refs.values() for edge in edges)
    at = await svc.routed_search(collection_name="default", request=RoutedSearchRequest(
        external_id=first.external_id, section_path="Operations Handbook > 1 Access",
        at_time=now - 80 * day,
    ))
    assert at.drilldown_status == "no_visible_content"
    await svc.delete_document(collection_name="default", external_id=first.external_id)
    archived = await svc.routed_search(collection_name="default", request=RoutedSearchRequest(
        external_id=first.external_id, section_path="Operations Handbook > 1 Access",
    ))
    assert archived.drilldown_status == "no_visible_content"
    restored_view = await svc.routed_search(collection_name="default", request=RoutedSearchRequest(
        external_id=first.external_id, section_path="Operations Handbook > 1 Access",
        at_time=now, at_tx_time=future.committed_at,
    ))
    assert restored_view.drilldown[0].version == first.version


@pytest.mark.asyncio
async def test_rest_scoped_tools_and_registered_mcp(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        doc = await seed(svc)
        await svc.ensure_collection("other", tenant_id="other-workspace")
        foreign = await seed(svc, external_id="secret.md", collection="other", marker="TENANTSECRET")
        transport = httpx.ASGITransport(app=create_app(svc))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)
            retrieve = "/api/v1/collections/default/retrieve"
            body = {"query": "Section 1 Access", "lineage_id": doc.lineage_id}
            response = await client.post(retrieve, json=body)
            assert response.status_code == 200, response.text
            assert response.json()["drilldown"][0]["lineage_id"] == doc.lineage_id
            experiment = await client.post(retrieve, json={**body, "intent_routing": True})
            assert experiment.status_code == 200 and experiment.json()["selected_mode"] == "tree_drilldown"
            for selector in [
                {"lineage_id": foreign.lineage_id},
                {"lineage_ids": [doc.lineage_id, foreign.lineage_id]},
                {"external_id": foreign.external_id},
            ]:
                denied = await client.post(retrieve, json={"query": "orchid", **selector})
                assert denied.status_code == 404 and "TENANTSECRET" not in denied.text
            assert (await client.post(retrieve, json={"lineage_id": "invalid"})).status_code == 404
            _, key = await svc.create_api_key(tenant_id="default", created_by="", name="read", scopes=["search:read"])
            headers = {"Authorization": f"Bearer {key}"}
            tool = "/api/v1/tools/routed-search"
            scoped = await client.post(tool, json={**body, "collection": "default"}, headers=headers)
            assert scoped.status_code == 200, scoped.text
            assert scoped.json()["selected_mode"] == "blended"
            denied = await client.post(tool, json={"query": "orchid", "collection": "other"}, headers=headers)
            assert denied.status_code == 403
            _, docs_only = await svc.create_api_key(tenant_id="default", created_by="", name="docs", scopes=["docs:read"])
            denied_scope = await client.post(
                tool, json={**body, "collection": "default"},
                headers={"Authorization": f"Bearer {docs_only}"},
            )
            assert denied_scope.status_code == 403

        monkeypatch.setattr(mcp_server, "_service", svc)
        mcp_app = mcp_server.mcp.streamable_http_app(stateless_http=True, json_response=True)
        async with (
            mcp_app.router.lifespan_context(mcp_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=mcp_app), base_url="http://127.0.0.1:8001",
                headers={**headers, "Accept": "application/json, text/event-stream"},
            ) as mcp_client,
        ):
            async def rpc(method, params):
                response = await mcp_client.post("/mcp", json={
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
                })
                assert response.status_code == 200, response.text
                return response.json()["result"]

            tools = await rpc("tools/list", {})
            assert "routed_search" in {tool["name"] for tool in tools["tools"]}
            result = await rpc("tools/call", {
                "name": "routed_search",
                "arguments": {**body, "route_mode": "blended", "collection": "default"},
            })
            assert not result.get("isError"), result
            payload = json.loads(result["content"][0]["text"])
            assert payload["routing"]["selected_mode"] == "blended"
            assert payload["retrieval_health"]["result_status"] == "ok"
            assert payload["results"] and payload["drilldown"]
            experiment = await rpc("tools/call", {
                "name": "routed_search",
                "arguments": {**body, "intent_routing": True, "collection": "default"},
            })
            assert not experiment.get("isError"), experiment
            assert json.loads(experiment["content"][0]["text"])["routing"]["selected_mode"] == "tree_drilldown"
            denied = await rpc("tools/call", {
                "name": "routed_search",
                "arguments": {"query": "orchid", "collection": "other"},
            })
            assert denied["isError"] and "TENANTSECRET" not in json.dumps(denied)
    finally:
        await svc.stop()


def test_demo_viewer_can_route_search(tmp_path):
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        assert client.post("/api/v1/auth/demo-login").status_code == 200
        routed = client.post("/api/v1/collections/default/retrieve", json={"query": "pricing"})
        assert routed.status_code == 200 and routed.json()["search"]["hits"]
        tool = client.post("/api/v1/tools/routed-search", json={"collection": "default", "query": "pricing"})
        assert tool.status_code == 200 and tool.json()["search"]["hits"]
        rejected = client.post(
            "/api/v1/collections/default/documents/upsert-file-async",
            files={"file": ("try.txt", b"no writes")},
        )
        assert rejected.status_code == 403
