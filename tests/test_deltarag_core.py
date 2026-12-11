from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _make_test_config(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "test_deltarag.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.storage.default_embedding_dim = 1024
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return cfg


@pytest.mark.asyncio
async def test_delta_diff_bitemporal_and_multimodal_e2e(tmp_path: Path):
    svc = DeltaRAGService(_make_test_config(tmp_path))
    await svc.start()
    try:
        receipts = await svc.seed_demo("default")
        assert len(receipts) == 4

        pricing_v1, pricing_v2, _report_v1, report_v2 = receipts

        # 1. Verify v2 pricing doc reused untouched sections & caught 999 -> 1299 edit
        assert pricing_v2.version == 2
        assert pricing_v2.summary.reused >= 3
        assert pricing_v2.summary.inserted >= 1
        assert pricing_v2.summary.expired >= 1
        assert pricing_v2.summary.llm_tokens_used == 0
        assert pricing_v2.summary.reuse_ratio > 0.3

        # 2. Verify multimodal report v2:
        #    - Unchanged Executive Summary reused
        #    - Unchanged Topology PNG moved page 2 -> page 3 is SHIFTED (zero re-embedding!)
        #    - Modified Chart PNG (3.8s -> 0.62s) is INSERTED (exact hash catches numeric edit!)
        #      and inherits the SAME anchor_id via pHash + cosine alignment!
        assert report_v2.version == 2
        assert report_v2.summary.reused >= 1
        assert report_v2.summary.shifted >= 2  # Topology diagram + Storage Efficiency text
        assert report_v2.summary.inserted >= 2  # New section 1.1 + updated Chart 1

        visual_inserted = [
            e for e in report_v2.events if e.action == "inserted" and e.modality == "visual_region"
        ]
        assert len(visual_inserted) == 1
        assert visual_inserted[0].prev_blob_uri is not None
        assert visual_inserted[0].blob_uri != visual_inserted[0].prev_blob_uri

        # 3. Zero-Stale Latest Search: obsolete Basic Auth clause MUST NOT appear in latest search!
        latest_auth = await svc.search(
            collection_name="default",
            query="Basic Auth 遗留脚本 白名单 IP",
            temporal_mode="latest",
            top_k=5,
        )
        assert all("Basic base64" not in h.chunk.text_content for h in latest_auth.hits)

        # 4. Point-in-Time Time-Travel: query at pricing_v1.committed_at MUST recover v1 Basic Auth & 999元!
        pit_res = await svc.search(
            collection_name="default",
            query="基础版年费 999 Basic Auth",
            temporal_mode="point_in_time",
            at_time=pricing_v1.committed_at,
            top_k=5,
        )
        assert any("999" in h.chunk.text_content or "Basic base64" in h.chunk.text_content for h in pit_res.hits)
        assert any(h.chunk.status == "SUPERSEDED" for h in pit_res.hits)

        # 5. Timeline Diff Search returns evolution chain
        tl_res = await svc.search(
            collection_name="default",
            query="Q3 50-page PDF latency DeltaRAG",
            temporal_mode="timeline_diff",
            top_k=3,
        )
        assert len(tl_res.hits) >= 1
        assert any(len(h.evolution_chain) >= 2 for h in tl_res.hits)

        # 6. Zero-Vector TOC Tree Diff + browse_doc_tree
        cmp = await svc.compare_versions(
            collection_name="default",
            external_id="docs/pricing-and-sla.md",
            version_a=1,
            version_b=2,
        )
        assert cmp.version_a == 1 and cmp.version_b == 2
        assert len(cmp.toc_diff) >= 1
        assert cmp.summary["modified"] >= 1 or cmp.summary["added"] >= 1

        tree = await svc.browse_doc_tree(
            collection_name="default",
            external_id="docs/pricing-and-sla.md",
            section_path="DeltaCloud API 定价与安全规范 > 2. 订阅定价标准",
        )
        assert tree["version"] == 2
        assert len(tree["chunks"]) >= 1

        # 7. Soft Delete -> zero active chunks, then Hard Purge -> CAS blobs physically removed
        del_soft = await svc.delete_document(
            collection_name="default",
            external_id="reports/q3-multimodal-benchmark.pdf",
            hard_delete=False,
        )
        assert del_soft.archived_or_deleted_chunks >= 4

        blobs_before, _ = svc.cas.stats()
        assert blobs_before >= 3  # chart v1, chart v2, topology png

        del_hard = await svc.delete_document(
            collection_name="default",
            external_id="reports/q3-multimodal-benchmark.pdf",
            hard_delete=True,
        )
        assert del_hard.blobs_purged >= 3
        blobs_after, _ = svc.cas.stats()
        assert blobs_after == 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_fastapi_rest_endpoints(tmp_path: Path):
    svc = DeltaRAGService(_make_test_config(tmp_path))
    await svc.start()
    app = create_app(service=svc)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        _, token = await svc.rbac.register(
            email="platform@example.com", username="platform", password="test-password",
        )
        client.headers["Authorization"] = f"Bearer {token}"
        r = await client.get("/api/v1/system/health?probe=true")
        assert r.status_code == 200
        health = r.json()
        assert health["embedding_dim"] == 1024
        assert health["providers"][0]["status"] == "ready"

        r_seed = await client.post("/api/v1/collections/default/seed-demo")
        assert r_seed.status_code == 200
        receipts = r_seed.json()
        assert len(receipts) == 4

        lineage_id = receipts[3]["lineage_id"]
        r_diff = await client.get(f"/api/v1/collections/default/lineages/{lineage_id}/diff?from_v=1&to_v=2")
        assert r_diff.status_code == 200
        assert r_diff.json()["version_b"] == 2

        # Serve cropped visual PNG from CAS
        visual_ev = next(e for e in receipts[3]["events"] if e.get("blob_uri"))
        r_blob = await client.get(f"/{visual_ev['blob_uri']}")
        assert r_blob.status_code == 200
        assert r_blob.headers["content-type"] == "image/png"

        # Search endpoint
        r_search = await client.post(
            "/api/v1/collections/default/search",
            json={"query": "基础版年费 1299", "temporal_mode": "latest", "top_k": 3},
        )
        assert r_search.status_code == 200
        assert len(r_search.json()["hits"]) >= 1

        # MCP config endpoint
        r_mcp = await client.get("/api/v1/system/mcp-config")
        assert r_mcp.status_code == 200
        assert {tool["name"] for tool in r_mcp.json()["tools"]} == {
            "upsert_document",
            "delete_document",
            "search_latest",
            "time_travel_search",
            "routed_search",

            "compare_versions",
            "browse_doc_tree",
            "web_fetch",
            "list_collections",
            "list_files",
        }

    await svc.stop()
