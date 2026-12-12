from __future__ import annotations

import json
from pathlib import Path

import pymupdf as fitz
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import mcp_server


def _create_sample_pdf(path: Path, page_texts: list[str]) -> None:
    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=14)
    doc.save(str(path))
    doc.close()


@pytest.mark.asyncio
async def test_pdf_stage0_page_skip_and_delta_reuse(tmp_path: Path):
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "pdf_test.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"

    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        pdf_v1 = tmp_path / "manual_v1.pdf"
        pdf_v2 = tmp_path / "manual_v2.pdf"

        pages_v1 = [
            "Page 1: System Introduction and Overview",
            "Page 2: Authentication Token Policy v1 (TTL 12 hours)",
            "Page 3: Network Firewall Rules and Port Allocation",
            "Page 4: Disaster Recovery and Backup Schedule",
        ]
        pages_v2 = [
            "Page 1: System Introduction and Overview",
            "Page 2: Authentication Token Policy v2 (TTL 24 hours with rotation)",
            "Page 3: Network Firewall Rules and Port Allocation",
            "Page 4: Disaster Recovery and Backup Schedule",
        ]
        _create_sample_pdf(pdf_v1, pages_v1)
        _create_sample_pdf(pdf_v2, pages_v2)

        r1 = await svc.upsert_file(
            collection_name="default",
            external_id="manuals/ops.pdf",
            file_path=pdf_v1,
            title="Operations Manual",
        )
        assert r1.version == 1
        assert r1.summary.pages_total == 4
        assert r1.summary.pages_skipped == 0

        r2 = await svc.upsert_file(
            collection_name="default",
            external_id="manuals/ops.pdf",
            file_path=pdf_v2,
            title="Operations Manual",
        )
        assert r2.version == 2
        # Stage-0 fast-reject MUST skip the 3 untouched PDF pages!
        assert r2.summary.pages_total == 4
        assert r2.summary.pages_skipped == 3
        assert r2.summary.reused == 3
        assert r2.summary.inserted == 1
        assert r2.summary.reuse_ratio == 0.75
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_mcp_tools_end_to_end(tmp_path: Path):
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "mcp_test.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"

    svc = DeltaRAGService(cfg)
    await svc.start()
    mcp_server._service = svc
    try:
        # 1. upsert_document v1 & v2
        r1 = json.loads(
            await mcp_server.upsert_document(
                collection="default",
                external_id="api/auth.md",
                title="Auth Spec",
                content="# Auth\n\n## Rate Limit\nDefault rate limit is 60 req/min.\n\n## TLS\nTLS 1.3 required.",
            )
        )
        assert r1["version"] == 1

        r2 = json.loads(
            await mcp_server.upsert_document(
                collection="default",
                external_id="api/auth.md",
                title="Auth Spec",
                content="# Auth\n\n## Rate Limit\nDefault rate limit is 300 req/min.\n\n## TLS\nTLS 1.3 required.",
            )
        )
        assert r2["version"] == 2
        assert r2["summary"]["reused"] == 1
        assert r2["summary"]["inserted"] == 1

        # 2. search_latest
        s_latest = json.loads(await mcp_server.search_latest(query="rate limit", collection="default"))
        assert len(s_latest["results"]) >= 1
        assert "300 req/min" in s_latest["results"][0]["context_envelope"]
        assert "60 req/min" not in s_latest["results"][0]["context_envelope"]

        # 3. time_travel_search at v1 timestamp
        s_pit = json.loads(
            await mcp_server.time_travel_search(
                query="rate limit",
                at_time=r1["committed_at"],
                collection="default",
            )
        )
        assert any("60 req/min" in item["context_envelope"] for item in s_pit["results"])

        # 4. compare_versions
        cmp = json.loads(
            await mcp_server.compare_versions(external_id="api/auth.md", collection="default")
        )
        assert cmp["version_a"] == 1 and cmp["version_b"] == 2
        assert cmp["summary"]["modified"] == 1

        # 5. browse_doc_tree
        tree = json.loads(
            await mcp_server.browse_doc_tree(external_id="api/auth.md", collection="default")
        )
        assert tree["version"] == 2
        assert len(tree["toc_tree"]) >= 1

        # 6. list_collections + list_files discover what the other tools accept
        listed = json.loads(await mcp_server.list_collections())
        assert [col["name"] for col in listed["collections"]] == ["default"]
        assert listed["collections"][0]["document_count"] == 1
        files = json.loads(await mcp_server.list_files())
        assert (files["collection"], files["total"], files["returned"]) == ("default", 1, 1)
        doc = files["files"][0]
        assert (doc["external_id"], doc["lineage_id"], doc["current_version"]) == (
            "api/auth.md", r2["lineage_id"], 2,
        )
        paged = json.loads(await mcp_server.list_files(limit=1, offset=1))
        assert (paged["total"], paged["returned"], paged["files"]) == (1, 0, [])
        # A mistyped name must reach the caller as a readable tool error, not a generic crash.
        with pytest.raises(mcp_server.ToolError) as missing:
            await mcp_server.list_files(collection="made-up")
        assert str(missing.value).startswith("not_found: Collection 'made-up' not found.")
        assert "list_collections" in str(missing.value)

        # 7. delete_document
        d_res = json.loads(
            await mcp_server.delete_document(external_id="api/auth.md", collection="default")
        )
        assert d_res["archived_or_deleted_chunks"] == 2
    finally:
        mcp_server._service = None
        await svc.stop()
