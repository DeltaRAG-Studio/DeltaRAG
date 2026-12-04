from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pymupdf as fitz
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.hasher import compute_text_exact_hash, fastcdc_split_cjk_safe
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ParsedUnit
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs, stitch_cross_page_tables
from deltarag.parsers.page_skip import tall_box_gated_xy_cut


def _make_cfg(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "v02_test.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.storage.default_embedding_dim = 1024
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return cfg


def test_blake3_exact_and_cjk_fastcdc_self_synchronization():
    # 1. Single digit change MUST invalidate BLAKE3 hash
    h1 = compute_text_exact_hash("基础版年费 999 元/年")
    h2 = compute_text_exact_hash("基础版年费 1299 元/年")
    assert h1 != h2
    assert len(h1) == 64  # 256-bit BLAKE3 hex

    # 2. CJK Sentence-Boundary FastCDC self-synchronization
    sentences = [
        f"第{i}条规则说明了多模态增量索引在高频动态文档更新中的一致性保障机制与边界条件。"
        for i in range(1, 90)
    ]
    base_doc = "".join(sentences)
    edited_doc = "新增前置声明：本条款适用于全体生产环境租户与审计系统。" + base_doc

    chunks_a = fastcdc_split_cjk_safe(base_doc, min_chars=250, avg_chars=500, max_chars=900)
    chunks_b = fastcdc_split_cjk_safe(edited_doc, min_chars=250, avg_chars=500, max_chars=900)

    assert len(chunks_a) >= 4
    # Must never slice mid-sentence: every chunk ends with CJK period
    assert all(c.endswith("。") for c in chunks_a)
    # Tail chunks MUST re-synchronize identically despite prefix insertion!
    hashes_a = {compute_text_exact_hash(c) for c in chunks_a}
    hashes_b = {compute_text_exact_hash(c) for c in chunks_b}
    reused = len(hashes_a & hashes_b)
    assert reused >= len(chunks_a) - 2


@pytest.mark.asyncio
async def test_two_stage_evolution_dag_split_and_merge(tmp_path: Path):
    svc = DeltaRAGService(_make_cfg(tmp_path))
    await svc.start()
    try:
        # --- Test 1: SPLIT (1 long paragraph -> 2 child paragraphs) ---
        v1_split = (
            "# Policy\n\n"
            "## 1. Access Control\n"
            "All production API gateways must enforce OAuth2 Bearer tokens with 24-hour expiration "
            "and mutual TLS 1.3 transport encryption across internal microservices. "
            "Additionally, administrative endpoints require hardware FIDO2 MFA keys and strict IP allowlisting "
            "recorded in the immutable security audit ledger."
        )
        v2_split = (
            "# Policy\n\n"
            "## 1. Access Control\n"
            "All production API gateways must enforce OAuth2 Bearer tokens with 24-hour expiration "
            "and mutual TLS 1.3 transport encryption across internal microservices.\n\n"
            "Additionally, administrative endpoints require hardware FIDO2 MFA keys and strict IP allowlisting "
            "recorded in the immutable security audit ledger."
        )
        await svc.upsert_text(collection_name="default", external_id="sec/split.md", text_content=v1_split)
        r_split = await svc.upsert_text(collection_name="default", external_id="sec/split.md", text_content=v2_split)

        assert r_split.summary.splits >= 2
        split_edges = [e for e in r_split.lineage_edges if e.relation_type == "split"]
        assert len(split_edges) == 2
        assert split_edges[0].parent_chunk_id == split_edges[1].parent_chunk_id

        # --- Test 2: MERGE (2 paragraphs -> 1 combined paragraph) ---
        r_merge = await svc.upsert_text(collection_name="default", external_id="sec/split.md", text_content=v1_split)
        assert r_merge.summary.merges >= 1
        merge_edges = [e for e in r_merge.lineage_edges if e.relation_type == "merged"]
        assert len(merge_edges) == 2
        assert merge_edges[0].child_chunk_id == merge_edges[1].child_chunk_id
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_three_partition_bitemporal_staged_and_retroactive_audit(tmp_path: Path):
    svc = DeltaRAGService(_make_cfg(tmp_path))
    await svc.start()
    try:
        now = datetime.now(UTC)

        # 1. Current active policy (effective today)
        r_cur = await svc.upsert_text(
            collection_name="default",
            external_id="legal/pricing.md",
            title="Pricing Policy",
            text_content="# Pricing\n\n## Plan\nCurrent annual Starter fee is 999 CNY effective immediately.",
            valid_from=now - timedelta(days=10),
        )
        assert r_cur.staged is False

        # 2. Future-effective policy (uploaded today, effective in +30 days -> chunks_staged!)
        future_start = now + timedelta(days=30)
        r_staged = await svc.upsert_text(
            collection_name="default",
            external_id="legal/pricing.md",
            title="Pricing Policy (2027)",
            text_content="# Pricing\n\n## Plan\nFuture 2027 Starter fee will be 1888 CNY effective next quarter.",
            valid_from=future_start,
        )
        assert r_staged.staged is True

        # Latest search MUST return 999 CNY and NEVER leak future 1888 CNY!
        s_now = await svc.search(collection_name="default", query="Starter fee CNY", temporal_mode="latest", top_k=5)
        assert any("999 CNY" in h.chunk.text_content for h in s_now.hits)
        assert all("1888 CNY" not in h.chunk.text_content for h in s_now.hits)

        # Point-in-Time query at +45 days MUST find staged 1888 CNY!
        s_future = await svc.search(
            collection_name="default",
            query="Starter fee 1888 CNY",
            temporal_mode="point_in_time",
            at_time=now + timedelta(days=45),
            top_k=5,
        )
        assert any("1888 CNY" in h.chunk.text_content and h.chunk.status == "STAGED" for h in s_future.hits)

        # Activating due staged partition at future_start + 1 day promotes 1888 CNY into active!
        promoted = await svc.activate_due_staged(now=future_start + timedelta(days=1))
        assert promoted >= 1

        # 3. Retroactive correction & Bi-Temporal Audit (Valid Time x Tx Time)
        t_past = now - timedelta(days=60)
        r_orig = await svc.upsert_text(
            collection_name="default",
            external_id="tax/rule.md",
            title="Tax Rule",
            text_content="# Tax\n\n## Rate\nRegional tax rate is 5 percent.",
            valid_from=t_past,
        )
        await asyncio.sleep(0.05)
        tx_before_fix = datetime.now(UTC)
        await asyncio.sleep(0.05)

        # Retroactive fix for the SAME past valid_from!
        await svc.upsert_text(
            collection_name="default",
            external_id="tax/rule.md",
            title="Tax Rule",
            text_content="# Tax\n\n## Rate\nCorrected retroactive regional tax rate is 8 percent.",
            valid_from=t_past,
        )

        # Business valid-time query at (t_past + 10 days) sees corrected 8 percent
        s_biz = await svc.search(
            collection_name="default",
            query="regional tax rate percent",
            temporal_mode="point_in_time",
            at_time=t_past + timedelta(days=10),
            top_k=5,
        )
        assert any("8 percent" in h.chunk.text_content for h in s_biz.hits)

        # Audit query ("what did the system believe at tx_before_fix?") MUST return original 5 percent!
        s_audit = await svc.search(
            collection_name="default",
            query="regional tax rate percent",
            temporal_mode="point_in_time",
            at_time=t_past + timedelta(days=10),
            at_tx_time=tx_before_fix,
            top_k=5,
        )
        assert any("5 percent" in h.chunk.text_content for h in s_audit.hits)
        assert all("8 percent" not in h.chunk.text_content for h in s_audit.hits)
        _ = r_orig
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_async_lsm_pending_and_generation_cas_rejection(tmp_path: Path):
    svc = DeltaRAGService(_make_cfg(tmp_path))
    await svc.start()
    try:
        # 1. Upsert v1 in async LSM mode -> immediately searchable via BM25 while PENDING!
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="lsm/doc.md",
            text_content="# Live Doc\n\n## Spec\nUniqueKeywordAlpha99 is immediately visible via BM25.",
            async_embed=True,
        )
        assert r1.summary.embed_status == "PENDING"
        ch1_id = r1.events[0].chunk_id
        ch1_hash = r1.events[0].exact_hash

        s_pending = await svc.search(
            collection_name="default",
            query="UniqueKeywordAlpha99",
            temporal_mode="latest",
            latency_mode="fast",
            top_k=3,
        )
        assert any("UniqueKeywordAlpha99" in h.chunk.text_content for h in s_pending.hits)

        # Wait briefly for async backfill task to complete
        await asyncio.sleep(0.1)

        # 2. Now commit v2 (generation=2), then attempt a STALE generation=1 CAS write -> MUST be rejected!
        r2 = await svc.upsert_text(
            collection_name="default",
            external_id="lsm/doc.md",
            text_content="# Live Doc\n\n## Spec\nUniqueKeywordBeta88 replaced alpha.",
            async_embed=False,
        )
        assert r2.version == 2
        stale_ok = await svc.storage.cas_write_embedding(
            chunk_id=ch1_id,
            generation=1,
            exact_hash=ch1_hash,
            embedding=[0.0] * 1024,
        )
        assert stale_ok is False
    finally:
        await svc.stop()


def test_tall_box_xy_cut_cross_page_table_and_cross_refs():
    # 1. Two-column PDF reading order via Tall-Box Gated XY-Cut
    blocks = [
        {"type": 0, "bbox": (40, 40, 560, 80), "text": "Title Banner"},
        {"type": 0, "bbox": (40, 120, 270, 320), "text": "Left Col Top"},
        {"type": 0, "bbox": (320, 120, 560, 320), "text": "Right Col Top"},
        {"type": 0, "bbox": (40, 340, 270, 580), "text": "Left Col Bottom"},
        {"type": 0, "bbox": (320, 340, 560, 580), "text": "Right Col Bottom"},
    ]
    ordered = tall_box_gated_xy_cut(blocks, page_width=600, page_height=800)
    texts = [b["text"] for b in ordered]
    assert texts == [
        "Title Banner",
        "Left Col Top",
        "Left Col Bottom",
        "Right Col Top",
        "Right Col Bottom",
    ]

    # 2. Cross-Page Table Stitcher
    u1 = ParsedUnit(
        modality="text",
        section_path="Financials",
        page_num=1,
        text_content="| Quarter | Revenue |\n| --- | --- |\n| Q1 | 100 |\n| Q2 | 120 |",
    )
    u2 = ParsedUnit(
        modality="text",
        section_path="Financials",
        page_num=2,
        text_content="| Q3 | 150 |\n| Q4 | 190 |",
    )
    stitched = stitch_cross_page_tables([u1, u2])
    assert len(stitched) == 1
    assert stitched[0].stitched_from_pages == [1, 2]
    assert "| Q4 | 190 |" in stitched[0].text_content

    # 3. Zero-LLM Cross-References & Explicit Amendments
    xrefs = extract_zero_llm_cross_refs(
        "c1",
        "具体费率参见第 3.2 节与如表 4 所示，本补充条款正式修订《2025 主合同》结算周期。",
        ["定价 > 3.2 费率明细", "附录 > 表 4"],
    )
    types = {x.ref_type for x in xrefs}
    assert "internal_section" in types
    assert "table_fig" in types
    assert "amendment" in types


@pytest.mark.asyncio
async def test_potas_fusion_multi_prototype_toc_and_merkle_rename(tmp_path: Path):
    svc = DeltaRAGService(_make_cfg(tmp_path))
    await svc.start()
    try:
        await svc.seed_demo("default")

        # 1. Verify PoTAS Upper-Tail Calibration + Anti-Black-Hole Multi-Prototype TOC Soft Scoping
        res_potas = await svc.search(
            collection_name="default",
            query="Q3 50-page PDF latency DeltaRAG",
            temporal_mode="latest",
            fusion_mode="potas",
            tree_boost_enabled=True,
            top_k=5,
        )
        assert res_potas.fusion_mode == "potas"
        assert len(res_potas.hits) >= 1
        assert any(h.tree_prior_score is not None for h in res_potas.hits)
        # Visual chart MUST be surfaced via modality-stratified 3-way recall!
        assert any(h.chunk.modality == "visual_region" for h in res_potas.hits)

        # 2. Verify Merkle TOC Rename Detection + Zero Re-Embedding!
        md_v1 = "# Spec\n\n## 2. 订阅定价标准\n基础版年费为 1299 元，支持 300 req/min 并发配额与全功能多模态索引。"
        md_v2 = "# Spec\n\n## 2. 商业化订阅方案\n基础版年费为 1299 元，支持 300 req/min 并发配额与全功能多模态索引。"
        await svc.upsert_text(collection_name="default", external_id="rename/spec.md", text_content=md_v1)
        r_ren = await svc.upsert_text(collection_name="default", external_id="rename/spec.md", text_content=md_v2)

        # Body content unchanged -> 0 re-embedding (classified as shifted!)
        assert r_ren.summary.inserted == 0
        assert r_ren.summary.shifted == 1

        cmp = await svc.compare_versions(collection_name="default", external_id="rename/spec.md", version_a=1, version_b=2)
        renamed_nodes = [
            ch
            for root in cmp.toc_diff
            for ch in [root, *root.children]
            if ch.renamed_from is not None
        ]
        assert len(renamed_nodes) == 1
        assert "订阅定价标准" in renamed_nodes[0].renamed_from
    finally:
        await svc.stop()


def test_pdf_reflow_with_two_column_page_skip(tmp_path: Path):
    """Ensure PyMuPDF Tall-Box XY-Cut fingerprinter handles real 2-column PDF cleanly."""
    from deltarag.parsers.page_skip import compute_pdf_page_fingerprints

    pdf_path = tmp_path / "twocol.pdf"
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((40, 60), "Quarterly Financial Review", fontsize=18)
    page.insert_text((40, 140), "Left column revenue summary paragraph one.", fontsize=11)
    page.insert_text((40, 420), "Left column operating margin paragraph two.", fontsize=11)
    page.insert_text((330, 140), "Right column cash flow outlook paragraph three.", fontsize=11)
    page.insert_text((330, 420), "Right column capital expenditure paragraph four.", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()

    fps = compute_pdf_page_fingerprints(pdf_path)
    assert "1" in fps
    assert len(fps["1"]) > 20
