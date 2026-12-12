"""API keys, token usage, interoperability adapters and the benchmark runner."""

from __future__ import annotations

import asyncio
import io
import zipfile

import httpx
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _make_service(tmp_path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "gateway.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


async def _register_admin(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.com",
            "username": "owner",
            "password": "password123",
            "accept_terms": True,
            "terms_version": "2026-12-06",
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_scoped_api_keys_gate_tool_endpoints(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            assert (await admin.get("/api/v1/api-keys")).status_code == 401
            await _register_admin(admin)
            await svc.upsert_text(
                collection_name="default",
                external_id="guide.md",
                text_content="# Guide\n\nBlue-green cutover moves ten percent of traffic.\n",
            )

            created = await admin.post(
                "/api/v1/api-keys",
                json={"name": "search only", "scopes": ["search:read"]},
            )
            assert created.status_code == 200, created.text
            payload = created.json()
            plaintext = payload["plaintext"]
            assert plaintext.startswith("dr_")
            assert payload["key"]["scopes"] == ["search:read"]
            # The digest is never exposed.
            assert "key_hash" not in payload["key"]

            headers = {"Authorization": f"Bearer {plaintext}"}
            ok = await admin.post(
                "/api/v1/tools/search",
                headers=headers,
                json={"collection": "default", "query": "cutover traffic"},
            )
            assert ok.status_code == 200, ok.text
            body = ok.json()
            assert body["results"], "search must return the guide"
            assert body["retrieval_health"]["result_status"] == "ok"
            catalog = await admin.get("/api/v1/tools", headers=headers)
            assert catalog.status_code == 200
            assert {entry["name"] for entry in catalog.json()["tools"] if entry["allowed"]} == {"search", "routed_search"}
            wildcard = await admin.post(
                "/api/v1/tools/search", headers=headers,
                json={"collections": ["*"], "query": "cutover"},
            )
            assert wildcard.status_code == 422

            # Catalogue discovery is its own scope: search keys cannot enumerate the workspace.
            reader = (
                await admin.post(
                    "/api/v1/api-keys", json={"name": "catalogue", "scopes": ["docs:read"]},
                )
            ).json()
            reader_headers = {"Authorization": f"Bearer {reader['plaintext']}"}
            collections = await admin.get("/api/v1/tools/collections", headers=reader_headers)
            assert collections.status_code == 200, collections.text
            assert [col["name"] for col in collections.json()["collections"]] == ["default"]
            assert (
                await admin.get("/api/v1/tools/collections", headers=headers)
            ).status_code == 403
            files = await admin.get(
                "/api/v1/tools/files", headers=reader_headers, params={"collection": "default"},
            )
            assert files.status_code == 200, files.text
            listing = files.json()
            assert (listing["total"], listing["returned"]) == (1, 1)
            assert [(row["external_id"], row["current_version"]) for row in listing["files"]] == [
                ("guide.md", 1)
            ]
            assert (
                await admin.get(
                    "/api/v1/tools/files", headers=headers, params={"collection": "default"},
                )
            ).status_code == 403
            assert (
                await admin.get(
                    "/api/v1/tools/files", headers=reader_headers, params={"collection": "made-up"},
                )
            ).status_code == 404
            assert (
                await admin.get(
                    "/api/v1/tools/files", headers=reader_headers,
                    params={"collection": "default", "limit": 0},
                )
            ).status_code == 422

            # Missing scope is a 403, not a silent downgrade.
            denied = await admin.post(
                "/api/v1/tools/ingest-text",
                headers=headers,
                json={"collection": "default", "external_id": "x.md", "content": "# X"},
            )
            assert denied.status_code == 403
            assert "ingest:write" in denied.json()["detail"]

            # A key is never an administrator.
            keys_with_key = await admin.get("/api/v1/api-keys", headers=headers)
            assert keys_with_key.status_code in {401, 403}

            # Revocation is immediate.
            key_id = payload["key"]["key_id"]
            revoked = await admin.delete(f"/api/v1/api-keys/{key_id}")
            assert revoked.status_code == 200
            after = await admin.post(
                "/api/v1/tools/search",
                headers=headers,
                json={"collection": "default", "query": "cutover"},
            )
            assert after.status_code == 401

            # A wildcard key still respects workspace ownership.
            wild = (
                await admin.post("/api/v1/api-keys", json={"name": "all", "scopes": ["*"]})
            ).json()
            unknown = await admin.post(
                "/api/v1/tools/search",
                headers={"Authorization": f"Bearer {wild['plaintext']}"},
                json={"collection": "made-up", "query": "x"},
            )
            assert unknown.status_code == 404
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_usage_records_ingest_and_search(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            await _register_admin(admin)
            ingested = await admin.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={
                    "external_id": "usage.md",
                    "title": "Usage",
                    "content": "# Usage\n\nThe queue retries failed embedding jobs.",
                    "source_format": "md",
                    "async_embed": True,
                },
            )
            assert ingested.status_code == 200, ingested.text
            for _ in range(60):
                activity = await svc.usage_summary("default")
                if any(row["source"] == "ingest.embed" for row in activity["by_source"]):
                    break
                await asyncio.sleep(0.05)
            searched = await admin.post(
                "/api/v1/collections/default/search",
                json={"query": "embedding retries", "top_k": 3},
            )

            assert searched.status_code == 200, searched.text
            summary = await admin.get("/api/v1/usage/summary?days=7&scope=workspace")
            assert summary.status_code == 200, summary.text
            data = summary.json()
            sources = {row["source"] for row in data["by_source"]}
            assert "ingest.embed" in sources
            assert "search.embed" in sources
            assert data["totals"]["total_tokens"] > 0
            assert data["estimated_share"] > 0

            mine = await admin.get("/api/v1/usage/summary?days=7&scope=me")
            assert mine.status_code == 200
            assert mine.json()["scope"] == "me"
            assert mine.json()["totals"]["total_tokens"] == data["totals"]["total_tokens"]
            assert mine.json()["by_user"][0]["username"] == "owner"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_okf_roundtrip_and_nlweb_answers(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            await _register_admin(admin)
            await svc.upsert_text(
                collection_name="default",
                external_id="ops/queue.md",
                title="Embedding queue",
                text_content="# Embedding queue\n\nFailed jobs retry with exponential backoff.",
            )

            manifest = await admin.get("/api/v1/interop/manifest")
            assert manifest.status_code == 200
            protocols = {item["id"] for item in manifest.json()["protocols"]}
            assert {"okf", "nlweb", "openai-vector-store", "mcp"} <= protocols

            exported = await admin.get("/api/v1/interop/okf/default")
            assert exported.status_code == 200, exported.text
            bundle = exported.json()
            assert bundle["okf_version"] == "0.3"
            assert "index.md" in bundle["files"]
            assert any(path.startswith("concepts/") for path in bundle["files"])
            concept = next(
                content
                for path, content in bundle["files"].items()
                if path.startswith("concepts/")
            )
            assert concept.startswith("---\ntype: document")
            zipped = await admin.get("/api/v1/interop/okf/default?format=zip")
            assert zipped.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
                assert set(archive.namelist()) == set(bundle["files"])

            imported = await admin.post(
                "/api/v1/interop/okf/handbook/import",
                json={"files": bundle["files"]},
            )
            assert imported.status_code == 200, imported.text
            assert imported.json()["imported_count"] == 1
            assert imported.json()["skipped"], "index.md and log.md are reserved"

            # A concept without the required type is rejected, per the OKF spec.
            invalid = await admin.post(
                "/api/v1/interop/okf/handbook/import",
                json={"files": {"concepts/bad.md": "---\nname: x\n---\nbody"}},
            )
            assert invalid.status_code == 200
            assert invalid.json()["imported_count"] == 0

            ask = await admin.post(
                "/api/v1/interop/ask",
                json={"query": {"text": "exponential backoff retry"}, "collection": "default"},
            )
            assert ask.status_code == 200, ask.text
            answer = ask.json()
            assert answer["_meta"]["version"]
            assert answer["_meta"]["response_type"] == "answer"
            assert answer["results"][0]["@type"] == "DigitalDocument"

            vector = await admin.post(
                "/api/v1/interop/openai/vector_stores/default/search",
                json={"query": "exponential backoff", "max_num_results": 3},
            )
            assert vector.status_code == 200
            page = vector.json()
            assert page["object"] == "vector_store.search_results.page"
            assert page["data"][0]["content"][0]["type"] == "text"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_benchmark_core_suite_produces_metrics_and_trace(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            await _register_admin(admin)
            catalog = await admin.get("/api/v1/benchmark/datasets")
            assert catalog.status_code == 200
            datasets = {row["id"]: row for row in catalog.json()["datasets"]}
            assert datasets["deltarag_core"]["available"] is True
            assert datasets["deltarag_core"]["comparable"] is True

            started = await admin.post(
                "/api/v1/benchmark/runs",
                json={"dataset": "deltarag_core", "mode": "sample", "top_k": 10},
            )
            assert started.status_code == 200, started.text
            run_id = started.json()["run_id"]

            status = "queued"
            payload = {}
            for _ in range(120):
                poll = await admin.get(f"/api/v1/benchmark/runs/{run_id}")
                payload = poll.json()
                status = payload["status"]
                if status in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.2)

            assert status == "completed", payload.get("error")
            result = payload["result"]
            assert result["documents"] == 10
            assert result["metrics"]["ndcg@10"] >= 0.0
            assert set(result["metrics"]) >= {
                "ndcg@10",
                "mrr@10",
                "recall@5",
                "recall@10",
                "p50_latency_ms",
                "p95_latency_ms",
            }
            assert len(result["per_query"]) == 12
            trace = result["per_query"][0]
            assert trace["retrieved"] and "channels" in trace
            # A sampled or self-built suite must never claim a public comparison.
            assert result["comparisons"] == []
            assert result["comparable"] is False
            assert result["comparison_note"]

            # The scratch collection is gone once the run finishes.
            names = {col["name"] for col in (await admin.get("/api/v1/collections")).json()}
            assert not any(name.startswith("__bench_") for name in names)
    finally:
        await svc.stop()
