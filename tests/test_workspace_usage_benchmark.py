"""Regression coverage for model metering and workspace-scoped benchmark results."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine.model_usage import measure_model_call, model_usage_scope
from deltarag.interfaces.api import create_app
from deltarag.providers.base import ModalInput
from deltarag.token_counts import capture_provider_usage


@pytest.mark.asyncio
async def test_provider_token_counts_replace_estimates(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        async def call():
            capture_provider_usage({"usage": {"input_tokens": 17}})
            return [0.5]

        with model_usage_scope(svc.usage, "default", user_id="test-user"):
            result = await measure_model_call(
                call(), SimpleNamespace(provider_name="test", model_name="embed"),
                "search.embed", [ModalInput(text="a")],
            )
        assert result == [0.5]
        summary = await svc.usage_summary("default", user_id="test-user")
        assert summary["totals"]["total_tokens"] == 17
        assert summary["estimated_share"] == 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_knowledge_base_benchmark_reads_the_selected_index(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    transport = httpx.ASGITransport(app=create_app(service=svc))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)
            await svc.upsert_text(
                collection_name="default", external_id="guide.md", text_content="rollback checkpoints",
            )
            other = await svc.rbac.create_tenant(name="Unrelated")
            await svc.ensure_collection("unrelated", tenant_id=other["tenant_id"])
            payload = {
                "dataset": "knowledge_base", "collection": "default",
                "queries": [{"query": "rollback checkpoints", "qrels": {"guide.md": 2}}],
            }
            assert (await client.post(
                "/api/v1/benchmark/runs", json={**payload, "collection": "unrelated"},
            )).status_code == 403
            result = await client.post("/api/v1/benchmark/runs", json=payload)
            assert result.status_code == 200, result.text
            run_id = result.json()["run_id"]
            for _ in range(100):
                run = (await client.get(f"/api/v1/benchmark/runs/{run_id}")).json()
                if run["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.02)
            assert run["status"] == "completed", run
            assert run["collection"] == "default"
            assert run["result"]["per_query"][0]["retrieved"] == ["guide.md"]
            assert run["result"]["comparisons"] == []
            assert [doc.current_version for doc in await svc.list_documents("default")] == [1]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_benchmark_comparison_and_workspace_key_isolation(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    transport = httpx.ASGITransport(app=create_app(service=svc))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            await _register_admin(admin)
            key = (await admin.post(
                "/api/v1/api-keys",
                json={"name": "benchmark", "scopes": ["benchmark:run", "usage:read", "search:read"]},
            )).json()
            bearer = {"Authorization": f"Bearer {key['plaintext']}"}
            tenant = (await admin.post("/api/v1/tenants", json={"name": "Second"})).json()
            second = await svc.ensure_collection("second-only", tenant_id=tenant["tenant_id"])
            denied = await admin.post(
                "/api/v1/tools/search", headers=bearer,
                json={"collection": second.name, "query": "anything"},
            )
            assert denied.status_code == 403

            launched = await admin.post(
                "/api/v1/tools/benchmark", headers=bearer,
                json={"dataset": "deltarag_core", "mode": "full"},
            )
            assert launched.status_code == 200, launched.text
            poll = launched.json()["poll"]
            switched = await admin.post("/api/v1/auth/switch-tenant", json={"tenant_id": tenant["tenant_id"]})
            assert switched.status_code == 200, switched.text
            assert (await admin.get(poll)).status_code == 404
            assert (await admin.get("/api/v1/benchmark/runs")).json()["runs"] == []
            assert (await admin.get("/api/v1/api-keys")).json() == []

            for _ in range(100):
                run = (await admin.get(poll, headers=bearer)).json()
                if run["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert run["status"] == "completed", run
            assert {row["system"] for row in run["result"]["comparisons"]} == {
                "LlamaIndex · BM25", "Haystack · InMemoryBM25",
            }
            usage = (await admin.get("/api/v1/usage/summary", headers=bearer)).json()
            assert "benchmark.search.embed" in {row["source"] for row in usage["by_source"]}
            assert usage["by_user"][0]["username"].startswith("benchmark (dr_")

            custom = {
                "documents": [{"external_id": "one", "content": "rainfall in Shanghai"}],
                "queries": [{"query": "rainfall", "qrels": {"one": 1}}],
            }
            started = await admin.post(
                "/api/v1/benchmark/runs",
                json={"dataset": "custom", "mode": "full", "custom_dataset": custom},
            )
            assert started.status_code == 200, started.text
            poll = f"/api/v1/benchmark/runs/{started.json()['run_id']}"
            for _ in range(100):
                run = (await admin.get(poll)).json()
                if run["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert run["status"] == "completed", run
            assert run["result"]["comparisons"] == []
            assert run["result"]["per_query"][0]["retrieved"] == ["one"]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_viewer_cannot_read_other_members_usage_or_start_benchmark(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    transport = httpx.ASGITransport(app=create_app(service=svc))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            await _register_admin(admin)
        viewer = await svc.rbac.create_user_admin(
            email="viewer@example.test", username="Viewer", password="test-password", role="viewer",
        )
        await svc.usage.record(source="chat", user_id="different-user", prompt_tokens=71)
        await svc.usage.record(source="search.embed", user_id=viewer["user_id"], prompt_tokens=11)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login", json={"email": "viewer@example.test", "password": "test-password"},
            )
            assert login.status_code == 200
            usage = (await client.get("/api/v1/usage/summary?scope=workspace")).json()
            assert usage["scope"] == "me"
            assert usage["totals"]["total_tokens"] == 11
            assert (await client.post("/api/v1/benchmark/runs", json={})).status_code == 403
            keys = await client.get("/api/v1/api-keys")
            assert keys.status_code == 200 and keys.json() == []
    finally:
        await svc.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("degraded", [False, True])
async def test_public_benchmark_suppresses_nonrepresentative_comparisons(
    tmp_path, monkeypatch, degraded
) -> None:
    from deltarag.engine import benchmark
    from deltarag.models import SearchDegradation

    svc = _make_service(tmp_path)
    await svc.start()
    try:
        load_dataset = benchmark.load_dataset
        monkeypatch.setattr(
            benchmark, "list_datasets", lambda: [{"id": "beir_scifact", "available": True}],
        )
        monkeypatch.setattr(
            benchmark, "load_dataset", lambda _dataset, mode: load_dataset("deltarag_core", mode),
        )
        if degraded:
            search = svc.search

            async def search_with_degradation(**options):
                response = await search(**options)
                response.degradations.append(SearchDegradation(code="query_embedding_failed"))
                return response

            monkeypatch.setattr(svc, "search", search_with_degradation)

        runner = svc.benchmark_runner()
        started = await runner.start(dataset="beir_scifact", mode="full", latency_mode="fast")
        for _ in range(100):
            run = runner.get(started["run_id"], "default", "")
            if run["status"] in {"completed", "failed"}:
                break
            await asyncio.sleep(0.02)

        assert run["status"] == "completed", run
        result = run["result"]
        assert len(result["per_query"]) == 12
        assert result["comparison_blocker"] == ("degraded" if degraded else "mock")
        assert result["degraded_queries"] == (12 if degraded else 0)
        assert result["comparisons"] == []
        assert result["comparable"] is False
        assert result["retrieval_config"]["rerank_enabled"] is False
    finally:
        await svc.stop()
