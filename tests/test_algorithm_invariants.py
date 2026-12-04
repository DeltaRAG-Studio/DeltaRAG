from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fitz
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.hasher import compute_text_exact_hash, fastcdc_split_cjk_safe
from deltarag.engine.retrieval import potas_upper_tail_calibrate
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.tree_diff import diff_toc_trees
from deltarag.models import ChunkRecord, ParsedUnit, TocNode
from deltarag.parsers.base import ParseResult
from deltarag.providers.base import BaseEmbedder, ModalInput
from deltarag.providers.mock import MockMultimodalEmbedder as MockEmbedder


def _make_service(tmp_path: Path, db_name: str = "inv.db") -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / db_name)
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return DeltaRAGService(cfg)


class CountingEmbedder(BaseEmbedder):
    """Wraps MockEmbedder to assert exact embedding call & item counts."""

    def __init__(self, inner: BaseEmbedder, *, delay_seconds: float = 0.0, fail_query: bool = False) -> None:
        self.inner = inner
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.dimensions = inner.dimensions
        self.supports_vision = inner.supports_vision
        self.delay_seconds = delay_seconds
        self.fail_query = fail_query
        self.embed_items_calls = 0
        self.embed_items_count = 0

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        self.embed_items_calls += 1
        self.embed_items_count += len(items)
        return await self.inner.embed_items(items)

    async def embed_query(self, item: ModalInput) -> list[float]:
        if self.fail_query:
            raise RuntimeError("Simulated embedder outage")
        return await self.inner.embed_query(item)


@pytest.mark.asyncio
async def test_bitemporal_finite_retroactive_window_preserves_belief_and_right_tail(tmp_path: Path):
    svc = _make_service(tmp_path, "bt_retro.db")
    await svc.start()
    try:
        now = datetime.now(UTC)
        t0 = now - timedelta(days=90)

        # v1: Policy ALPHA valid [T0, INF)
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="policy/retention.md",
            title="Retention Policy",
            text_content="# Retention\nData retention period is ALPHA_30_DAYS across all tiers.",
            valid_from=t0,
        )
        tx_after_v1 = r1.committed_at + timedelta(milliseconds=5)
        await asyncio.sleep(0.02)

        # v2: Finite retroactive correction [T0 + 30d, T0 + 60d)
        r2 = await svc.upsert_text(
            collection_name="default",
            external_id="policy/retention.md",
            title="Retention Policy",
            text_content="# Retention\nData retention period is BETA_RETRO_90_DAYS during audit window.",
            valid_from=t0 + timedelta(days=30),
            valid_to=t0 + timedelta(days=60),
        )
        assert r2.version == 2

        # 1. Pre-tx audit: What did the system believe at tx_after_v1 for day 45? MUST still be ALPHA!
        res_pre_tx = await svc.search(
            collection_name="default",
            query="retention period",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=45),
            at_tx_time=tx_after_v1,
            latency_mode="fast",
        )
        assert res_pre_tx.hits
        assert "ALPHA_30_DAYS" in res_pre_tx.hits[0].chunk.text_content
        assert all("BETA_RETRO_90_DAYS" not in h.chunk.text_content for h in res_pre_tx.hits)

        # 2. Current truth at day 15 (left residual [T0, T0+30d)) -> ALPHA
        res_day15 = await svc.search(
            collection_name="default",
            query="retention period",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=15),
            latency_mode="fast",
        )
        assert res_day15.hits and "ALPHA_30_DAYS" in res_day15.hits[0].chunk.text_content

        # 3. Current truth at day 45 (retroactive window [T0+30d, T0+60d)) -> BETA_RETRO
        res_day45 = await svc.search(
            collection_name="default",
            query="retention period",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=45),
            latency_mode="fast",
        )
        assert res_day45.hits and "BETA_RETRO_90_DAYS" in res_day45.hits[0].chunk.text_content
        assert all("ALPHA_30_DAYS" not in h.chunk.text_content for h in res_day45.hits)

        # 4. Current truth at day 75 (right residual [T0+60d, INF)) -> returns to ALPHA!
        res_day75 = await svc.search(
            collection_name="default",
            query="retention period",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=75),
            latency_mode="fast",
        )
        assert res_day75.hits and "ALPHA_30_DAYS" in res_day75.hits[0].chunk.text_content

        # 5. Latest search -> ALPHA (finite retroactive edit never hijacks present!)
        res_latest = await svc.search(
            collection_name="default",
            query="retention period",
            temporal_mode="latest",
            latency_mode="fast",
        )
        assert res_latest.hits and "ALPHA_30_DAYS" in res_latest.hits[0].chunk.text_content
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_bitemporal_disjoint_intervals_and_late_staged_activation(tmp_path: Path):
    svc = _make_service(tmp_path, "bt_staged.db")
    await svc.start()
    try:
        now = datetime.now(UTC)

        # Disjoint intervals test: [T0, T0+10d) and [T0+20d, T0+30d)
        t0 = now - timedelta(days=60)
        await svc.upsert_text(
            collection_name="default",
            external_id="promo/disjoint.md",
            title="Disjoint Windows",
            text_content="# Window\nWindow ONE_TOKEN active in days 0 to 10.",
            valid_from=t0,
            valid_to=t0 + timedelta(days=10),
        )
        await svc.upsert_text(
            collection_name="default",
            external_id="promo/disjoint.md",
            title="Disjoint Windows",
            text_content="# Window\nWindow TWO_TOKEN active in days 20 to 30.",
            valid_from=t0 + timedelta(days=20),
            valid_to=t0 + timedelta(days=30),
        )
        r_d5 = await svc.search(
            collection_name="default",
            query="Window active",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=5),
            latency_mode="fast",
        )
        assert r_d5.hits and "ONE_TOKEN" in r_d5.hits[0].chunk.text_content
        r_d25 = await svc.search(
            collection_name="default",
            query="Window active",
            temporal_mode="point_in_time",
            at_time=t0 + timedelta(days=25),
            latency_mode="fast",
        )
        assert r_d25.hits and "TWO_TOKEN" in r_d25.hits[0].chunk.text_content

        # Scheduled finite future promo + LATE activation (day +25 > promo end day +20)
        await svc.upsert_text(
            collection_name="default",
            external_id="pricing/plan.md",
            title="Pricing Plan",
            text_content="# Pricing\nStandard subscription fee is BASE_PRICE_100 USD per month.",
            valid_from=now - timedelta(days=10),
        )
        r_staged = await svc.upsert_text(
            collection_name="default",
            external_id="pricing/plan.md",
            title="Pricing Plan",
            text_content="# Pricing\nHoliday discount fee is PROMO_PRICE_80 USD per month.",
            valid_from=now + timedelta(days=10),
            valid_to=now + timedelta(days=20),
        )
        assert r_staged.staged is True

        # Before promo starts, latest is still BASE_PRICE_100
        pre = await svc.search(
            collection_name="default", query="subscription fee", latency_mode="fast"
        )
        assert pre.hits and "BASE_PRICE_100" in pre.hits[0].chunk.text_content

        # Run activation LATE at now + 25d (after finite promo ended at +20d!)
        promoted = await svc.activate_due_staged(now=now + timedelta(days=25))
        assert promoted >= 1

        # Active chunks at now + 25d MUST be right-tail BASE_PRICE_100 (NOT expired PROMO_PRICE_80!)
        lin = await svc.get_document_by_external_id("default", "pricing/plan.md")
        assert lin is not None
        active = await svc.storage.get_active_chunks_for_lineage(lin.lineage_id)
        assert len(active) == 1
        assert "BASE_PRICE_100" in active[0].text_content

        # PIT at day +15 STILL accurately finds PROMO_PRICE_80!
        pit_promo = await svc.search(
            collection_name="default",
            query="discount fee",
            temporal_mode="point_in_time",
            at_time=now + timedelta(days=15),
            latency_mode="fast",
        )
        assert pit_promo.hits and "PROMO_PRICE_80" in pit_promo.hits[0].chunk.text_content
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_shifted_chunk_preserves_historical_pit_location_and_immutable_snapshots(tmp_path: Path):
    svc = _make_service(tmp_path, "shifted_pit.db")
    await svc.start()
    try:
        t1 = datetime.now(UTC) - timedelta(days=10)
        t2 = datetime.now(UTC) - timedelta(days=1)
        body = "Quarterly compliance audit requires immutable cryptographic logs."
        h = compute_text_exact_hash(body)

        p1 = ParseResult(
            units=[
                ParsedUnit(
                    modality="text",
                    section_path="Section A",
                    text_content=body,
                    page_num=1,
                    exact_hash=h,
                )
            ],
            toc_tree=[TocNode(node_id="n1", title="Section A", level=1, section_path="Section A", page_num=1, node_hash=h)],
            pages_total=1,
        )
        r1 = await svc.upsert_parsed(
            collection_name="default",
            external_id="audit/spec.pdf",
            title="Audit Spec",
            parsed=p1,
            valid_from=t1,
        )

        p2 = ParseResult(
            units=[
                ParsedUnit(
                    modality="text",
                    section_path="Section B",
                    text_content=body,
                    page_num=4,
                    exact_hash=h,
                )
            ],
            toc_tree=[TocNode(node_id="n2", title="Section B", level=1, section_path="Section B", page_num=4, node_hash=h)],
            pages_total=4,
        )
        r2 = await svc.upsert_parsed(
            collection_name="default",
            external_id="audit/spec.pdf",
            title="Audit Spec",
            parsed=p2,
            valid_from=t2,
        )
        assert r2.summary.shifted == 1
        assert r2.summary.inserted == 0

        # Immutable per-version snapshots
        v1_chunks = await svc.storage.get_chunks_for_version(r1.lineage_id, 1)
        v2_chunks = await svc.storage.get_chunks_for_version(r1.lineage_id, 2)
        assert v1_chunks[0].section_path == "Section A" and v1_chunks[0].page_num == 1
        assert v2_chunks[0].section_path == "Section B" and v2_chunks[0].page_num == 4

        # Historical PIT at t1 + 1d preserves old location (Section A, page 1)!
        pit_v1 = await svc.search(
            collection_name="default",
            query="immutable cryptographic logs",
            temporal_mode="point_in_time",
            at_time=t1 + timedelta(days=1),
            latency_mode="fast",
        )
        assert pit_v1.hits
        assert pit_v1.hits[0].chunk.section_path == "Section A"
        assert pit_v1.hits[0].chunk.page_num == 1

        # Latest returns new location (Section B, page 4)!
        latest = await svc.search(
            collection_name="default",
            query="immutable cryptographic logs",
            temporal_mode="latest",
            latency_mode="fast",
        )
        assert latest.hits
        assert latest.hits[0].chunk.section_path == "Section B"
        assert latest.hits[0].chunk.page_num == 4
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_concurrent_upserts_serialize_without_duplicate_active_versions(tmp_path: Path):
    svc = _make_service(tmp_path, "concurrency.db")
    await svc.start()
    try:
        # Inject tiny embed delay to maximize overlap between two concurrent writers
        counting = CountingEmbedder(MockEmbedder(1024), delay_seconds=0.05)
        svc.embedder = counting
        svc.diff_engine.embedder = counting

        await svc.upsert_text(
            collection_name="default",
            external_id="shared/doc.md",
            title="Shared Doc",
            text_content="# Intro\nInitial version V1_CONTENT.",
        )

        r_a, r_b = await asyncio.gather(
            svc.upsert_text(
                collection_name="default",
                external_id="shared/doc.md",
                title="Shared Doc",
                text_content="# Intro\nConcurrent writer A produces V_A_CONTENT.",
            ),
            svc.upsert_text(
                collection_name="default",
                external_id="shared/doc.md",
                title="Shared Doc",
                text_content="# Intro\nConcurrent writer B produces V_B_CONTENT.",
            ),
        )
        assert {r_a.version, r_b.version} == {2, 3}

        lin = await svc.get_document_by_external_id("default", "shared/doc.md")
        assert lin is not None and lin.current_version == 3
        active = await svc.storage.get_active_chunks_for_lineage(lin.lineage_id)
        # Exactly 1 active chunk belonging ONLY to v3 (no duplicate active versions!)
        assert len(active) == 1
        assert active[0].version == 3
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_async_staged_promotion_cross_partition_cas_and_toc_backfill(tmp_path: Path):
    svc = _make_service(tmp_path, "async_staged.db")
    await svc.start()
    try:
        slow_emb = CountingEmbedder(MockEmbedder(1024), delay_seconds=0.15)
        svc.embedder = slow_emb
        svc.diff_engine.embedder = slow_emb

        future = datetime.now(UTC) + timedelta(days=5)
        receipt = await svc.upsert_text(
            collection_name="default",
            external_id="future/release.md",
            title="Future Release",
            text_content="# Release Notes\nAsync staged feature X launches with cross-partition CAS.",
            valid_from=future,
            async_embed=True,
        )
        assert receipt.staged is True
        assert receipt.summary.embed_status == "PENDING"

        # Promote BEFORE async embedding finishes!
        promoted = await svc.activate_due_staged(now=future + timedelta(hours=1))
        assert promoted == 1

        # Wait for background task to complete
        if svc.diff_engine._bg_tasks:
            await asyncio.gather(*list(svc.diff_engine._bg_tasks))

        active = await svc.storage.get_active_chunks_for_lineage(receipt.lineage_id)
        assert len(active) == 1
        assert active[0].embed_status == "READY"
        assert active[0].embedding is not None and len(active[0].embedding) == 1024

        # Verify TOC vectors were also backfilled for the async commit!
        col = await svc.get_collection("default")
        assert col is not None
        toc_vecs = await svc.storage.get_active_toc_vectors(col.collection_id)
        assert any(tv.lineage_id == receipt.lineage_id for tv in toc_vecs)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_page_skip_soundness_vector_drawings_margin_numbers_and_reflow_heading(tmp_path: Path):
    svc = _make_service(tmp_path, "page_skip_sound.db")
    await svc.start()
    try:
        # (a) Vector drawing edit MUST NOT be skipped
        p_vec_1 = tmp_path / "vec_v1.pdf"
        p_vec_2 = tmp_path / "vec_v2.pdf"
        for path, rect_w in [(p_vec_1, 120), (p_vec_2, 260)]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 80), "Revenue Chart Overview", fontsize=12)
            pg.draw_rect(fitz.Rect(72, 120, 72 + rect_w, 220), color=(0, 0, 1), width=2)
            doc.save(str(path))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="charts/vec.pdf", file_path=p_vec_1, title="Charts")
        r_vec2 = await svc.upsert_file(collection_name="default", external_id="charts/vec.pdf", file_path=p_vec_2, title="Charts")
        assert r_vec2.summary.pages_skipped == 0

        # (b) Bare number at bottom margin (999 -> 1299) MUST NOT be stripped as a page number!
        p_num_1 = tmp_path / "num_v1.pdf"
        p_num_2 = tmp_path / "num_v2.pdf"
        for path, val in [(p_num_1, "999"), (p_num_2, "1299")]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 100), "Annual Fee Summary", fontsize=12)
            pg.insert_text((72, 805), val, fontsize=11)  # in bottom 10% margin!
            doc.save(str(path))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="finance/fee.pdf", file_path=p_num_1, title="Fee")
        r_num2 = await svc.upsert_file(collection_name="default", external_id="finance/fee.pdf", file_path=p_num_2, title="Fee")
        assert r_num2.summary.pages_skipped == 0
        assert r_num2.summary.inserted >= 1

        # (c) Page-insert reflow + upstream heading propagation onto skipped page
        p_ref_1 = tmp_path / "reflow_v1.pdf"
        p_ref_2 = tmp_path / "reflow_v2.pdf"

        doc1 = fitz.open()
        pg1 = doc1.new_page(width=595, height=842)
        pg1.insert_text((72, 80), "Chapter 1 Old Heading", fontsize=20)
        pg1.insert_text((72, 130), "Introduction paragraph on page one.", fontsize=11)
        pg2 = doc1.new_page(width=595, height=842)
        pg2.insert_text((72, 100), "Detailed body paragraph without its own heading.", fontsize=11)
        doc1.save(str(p_ref_1))
        doc1.close()

        doc2 = fitz.open()
        pg1 = doc2.new_page(width=595, height=842)
        pg1.insert_text((72, 80), "Chapter 1 New Heading", fontsize=20)
        pg1.insert_text((72, 130), "Introduction paragraph on page one.", fontsize=11)
        pg_ins = doc2.new_page(width=595, height=842)
        pg_ins.insert_text((72, 100), "Brand new inserted second page content.", fontsize=11)
        pg3 = doc2.new_page(width=595, height=842)
        pg3.insert_text((72, 100), "Detailed body paragraph without its own heading.", fontsize=11)
        doc2.save(str(p_ref_2))
        doc2.close()

        await svc.upsert_file(collection_name="default", external_id="books/reflow.pdf", file_path=p_ref_1, title="Reflow Book")
        r_ref2 = await svc.upsert_file(collection_name="default", external_id="books/reflow.pdf", file_path=p_ref_2, title="Reflow Book")
        # Old page 2 shifted to page 3 MUST be skipped across page numbers!
        assert r_ref2.summary.pages_skipped == 1
        v2_chunks = await svc.storage.get_chunks_for_version(r_ref2.lineage_id, 2)
        p3_chunks = [c for c in v2_chunks if "Detailed body paragraph" in c.text_content]
        assert p3_chunks
        assert p3_chunks[0].page_num == 3
        assert p3_chunks[0].section_path == "Chapter 1 New Heading"
    finally:
        await svc.stop()


def test_punctuationless_cjk_fastcdc_high_reuse():
    # 8,000-char continuous CJK text with ZERO punctuation (no 。！？；.!?\n)
    alphabet = "云原生分布式增量知识库检索引擎多模态向量时序版本控制算法核心测试数据流"
    base_text = "".join(alphabet[(i * 7 + (i // 13)) % len(alphabet)] for i in range(8000))
    edited_text = "新" + base_text

    c1 = fastcdc_split_cjk_safe(base_text, min_chars=300, avg_chars=600, max_chars=1200)
    c2 = fastcdc_split_cjk_safe(edited_text, min_chars=300, avg_chars=600, max_chars=1200)
    assert len(c1) >= 6
    assert len(c2) >= 6

    h1 = {compute_text_exact_hash(s) for s in c1}
    h2 = {compute_text_exact_hash(s) for s in c2}
    reuse_ratio = len(h1 & h2) / len(h2)
    assert reuse_ratio >= 0.60, f"Expected >=60% CJK FastCDC reuse, got {reuse_ratio:.2%}"


@pytest.mark.asyncio
async def test_dummy_slack_hungarian_strict_split_merge_and_multihop_compare(tmp_path: Path):
    svc = _make_service(tmp_path, "dag_invariants.db")
    await svc.start()
    try:
        # 1. Exact Round-1 counterexample for Hungarian:
        #    score_mat = [[0.80, 0.71], [0.71, 0.0]] -> raw Hungarian chose (0,1)+(1,0)=1.42 then dropped BOTH!
        #    Dummy-slack Hungarian MUST choose (0,0)=0.80!
        # Construct 4D vectors where 0.82 * cos + 0.0 (diff sections) yields exact target scores:
        # cos00 = 0.80 / 0.82 = 0.9756, cos01 = 0.71 / 0.82 = 0.8659, cos10 = 0.8659, cos11 = 0.0
        now = datetime.now(UTC)
        v_old0 = [1.0, 0.0, 0.0, 0.0]
        v_old1 = [0.0, 1.0, 0.0, 0.0]
        # new0 has high cosine to old0 (~0.976 -> score 0.80) and ~0.866? Wait: orthogonal old0, old1 can have
        # cos(new0, old0)^2 + cos(new0, old1)^2 <= 1, so let old0 & old1 be correlated:
        # old0 = [1, 0, 0], old1 = [0.75, 0.6614, 0]
        # new0 = [0.98, 0.199, 0] -> cos(new0, old0)=0.98 (score=0.8036), cos(new0, old1)=0.8666 (score=0.7106)
        # new1 = [0.866, -0.5, 0] -> cos(new1, old0)=0.866 (score=0.7101), cos(new1, old1)=0.3188 (score=0.2614)
        v_old0 = [1.0, 0.0, 0.0]
        v_old1 = [0.75, 0.6614378, 0.0]
        v_new0 = [0.98, 0.1989975, 0.0]
        v_new1 = [0.866, -0.5, 0.0]

        expired = [
            ChunkRecord(
                chunk_id="old-0", collection_id="c", lineage_id="l", anchor_id="a0",
                version=1, modality="text", exact_hash="h0", section_path="S0",
                text_content="alpha topic zero", valid_from=now, embedding=v_old0,
            ),
            ChunkRecord(
                chunk_id="old-1", collection_id="c", lineage_id="l", anchor_id="a1",
                version=1, modality="text", exact_hash="h1", section_path="S1",
                text_content="beta topic one", valid_from=now, embedding=v_old1,
            ),
        ]
        inserted = [
            ParsedUnit(modality="text", section_path="T0", text_content="gamma topic zero", exact_hash="n0"),
            ParsedUnit(modality="text", section_path="T1", text_content="delta topic one", exact_hash="n1"),
        ]
        matched_1to1, _ = svc.diff_engine._two_stage_evolution_align(
            inserted, [v_new0, v_new1], expired
        )
        assert 0 in matched_1to1
        assert matched_1to1[0][0].chunk_id == "old-0"

        # 2. Strict 1-to-1 Merkle TOC rename matching (two new identical hashes cannot claim 1 old node)
        toc_a = [TocNode(node_id="a1", title="Empty Old", level=1, section_path="Empty Old", page_num=1, node_hash="same")]
        toc_b = [
            TocNode(node_id="b1", title="Empty New 1", level=1, section_path="Empty New 1", page_num=1, node_hash="same"),
            TocNode(node_id="b2", title="Empty New 2", level=1, section_path="Empty New 2", page_num=2, node_hash="same"),
        ]
        diff_nodes = diff_toc_trees(toc_a, toc_b)
        renamed_nodes = [n for n in diff_nodes if n.renamed_from is not None]
        added_nodes = [n for n in diff_nodes if n.status == "added"]
        assert len(renamed_nodes) == 1
        assert len(added_nodes) == 1

        # 3. Multi-hop compare_versions(v1, v3): v1 --split--> v2 --modified--> v3
        part_a = "Distributed storage cluster uses write ahead logging with checksum verification across replicas."
        part_b = "Bi-temporal query planner isolates active staged and history partitions with zero lock contention."
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="arch/multihop.md",
            title="Architecture",
            text_content=f"# Design\n{part_a} {part_b}",
        )
        r2 = await svc.upsert_text(
            collection_name="default",
            external_id="arch/multihop.md",
            title="Architecture",
            text_content=f"# Design\n{part_a}\n\n{part_b}",
        )
        assert r2.summary.splits >= 2

        # v3 slightly edits part_a while keeping part_b
        part_a_v3 = "Distributed storage cluster uses write ahead logging with BLAKE3 checksum verification across replicas."
        r3 = await svc.upsert_text(
            collection_name="default",
            external_id="arch/multihop.md",
            title="Architecture",
            text_content=f"# Design\n{part_a_v3}\n\n{part_b}",
        )
        assert r3.version == 3

        cmp_1_3 = await svc.compare_versions(
            collection_name="default",
            lineage_id=r1.lineage_id,
            version_a=1,
            version_b=3,
        )
        assert cmp_1_3.summary["split"] >= 2
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_zero_embed_calls_on_identical_sync_upsert_and_heading_rename(tmp_path: Path):
    svc = _make_service(tmp_path, "embed_cache.db")
    await svc.start()
    try:
        counting = CountingEmbedder(svc.embedder)
        svc.embedder = counting
        svc.diff_engine.embedder = counting

        doc_v1 = (
            "# Overview\nDeltaRAG computes BLAKE3 exact hashes for every chunk.\n\n"
            "# Security\nAPI keys are encrypted at rest using Fernet symmetric encryption."
        )
        await svc.upsert_text(
            collection_name="default",
            external_id="docs/cache.md",
            title="Cache Test",
            text_content=doc_v1,
        )
        calls_after_v1 = counting.embed_items_calls
        assert calls_after_v1 >= 1

        # Identical sync upsert -> ZERO chunk embed calls AND ZERO TOC anchor embed calls!
        await svc.upsert_text(
            collection_name="default",
            external_id="docs/cache.md",
            title="Cache Test",
            text_content=doc_v1,
        )
        assert counting.embed_items_calls == calls_after_v1

        # Rename heading ONLY (chunk bodies unchanged) -> shifted chunks reuse embeddings (0 chunk embeds!)
        doc_v3 = (
            "# Executive Overview\nDeltaRAG computes BLAKE3 exact hashes for every chunk.\n\n"
            "# Security\nAPI keys are encrypted at rest using Fernet symmetric encryption."
        )
        r3 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/cache.md",
            title="Cache Test",
            text_content=doc_v3,
        )
        assert r3.summary.shifted == 1
        assert r3.summary.inserted == 0
        # Only the 1 renamed TOC anchor is embedded (chunks had 0 embeds!)
        assert counting.embed_items_count - (2 + 2) <= 1
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_potas_negative_cosine_floor_and_embedder_outage_bm25_fallback(tmp_path: Path):
    now = datetime.now(UTC)
    dummy = ChunkRecord(
        chunk_id="vis-1", collection_id="c", lineage_id="l", anchor_id="a",
        version=1, modality="visual_region", exact_hash="h", text_content="irrelevant chart",
        valid_from=now,
    )
    # Single negative cosine hit MUST calibrate to 0.0, NEVER 1.0!
    cal_single = potas_upper_tail_calibrate([(dummy, -0.9)], channel_kind="cosine")
    assert cal_single["vis-1"] == 0.0

    # Multiple negative cosine hits MUST all calibrate to 0.0!
    dummies = [dummy.model_copy(update={"chunk_id": f"v-{i}"}) for i in range(4)]
    cal_neg = potas_upper_tail_calibrate(
        [(dummies[0], -0.2), (dummies[1], -0.5), (dummies[2], -0.8), (dummies[3], -0.95)],
        channel_kind="cosine",
    )
    assert all(v == 0.0 for v in cal_neg.values())

    # Graceful BM25 degradation if embedder fails at query time
    svc = _make_service(tmp_path, "fallback.db")
    await svc.start()
    try:
        await svc.upsert_text(
            collection_name="default",
            external_id="ops/runbook.md",
            title="Ops Runbook",
            text_content="# Recovery\nRunbook command ZEBRA_FAILOVER_99 restores primary database.",
        )
        broken = CountingEmbedder(MockEmbedder(1024), fail_query=True)
        svc.embedder = broken
        svc.retrieval.embedder = broken

        res = await svc.search(
            collection_name="default",
            query="ZEBRA_FAILOVER_99",
            latency_mode="fast",
        )
        assert res.hits
        assert "ZEBRA_FAILOVER_99" in res.hits[0].chunk.text_content
        assert res.hits[0].bm25_score is not None and res.hits[0].bm25_score > 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_slow_upsert_cannot_backdate_tx_or_bypass_concurrent_delete(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_tx_delete.db")
    await svc.start()
    try:
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="audit/policy.md",
            title="Policy",
            text_content="# Rule\nPolicy ALPHA_ONLY is in effect.",
        )

        # Slow embedder for concurrent upsert B
        slow = CountingEmbedder(MockEmbedder(1024), delay_seconds=0.12)
        svc.embedder = slow
        svc.diff_engine.embedder = slow

        b_task = asyncio.create_task(
            svc.upsert_text(
                collection_name="default",
                external_id="audit/policy.md",
                title="Policy",
                text_content="# Rule\nPolicy BETA_NEW replaces everything.",
            )
        )
        await asyncio.sleep(0.03)
        tx_mid = datetime.now(UTC)
        mid_pit = await svc.search(
            collection_name="default",
            query="Policy",
            temporal_mode="point_in_time",
            at_time=tx_mid,
            at_tx_time=tx_mid,
            latency_mode="fast",
        )
        assert len(mid_pit.hits) == 1
        assert "ALPHA_ONLY" in mid_pit.hits[0].chunk.text_content

        # Delete A while B is still embedding
        await svc.delete_document(collection_name="default", external_id="audit/policy.md")
        r_b = await b_task
        assert r_b.version == 3  # v1=A, v2=soft-delete, v3=B retried cleanly!
        assert r_b.committed_at > tx_mid

        # Historical audit at tx_mid MUST STILL return ONLY ALPHA_ONLY (never A+B!)
        after_pit = await svc.search(
            collection_name="default",
            query="Policy",
            temporal_mode="point_in_time",
            at_time=tx_mid,
            at_tx_time=tx_mid,
            latency_mode="fast",
        )
        assert len(after_pit.hits) == 1
        assert "ALPHA_ONLY" in after_pit.hits[0].chunk.text_content
        assert r1.lineage_id == r_b.lineage_id
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_staged_activation_syncs_page_fingerprints_and_auto_activates_on_search(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_staged_pdf.db")
    await svc.start()
    try:
        pdf_a = tmp_path / "doc_a.pdf"
        pdf_b = tmp_path / "doc_b.pdf"
        for p, txt in [(pdf_a, "Document ALPHA_PDF_BODY version one."), (pdf_b, "Document BETA_PDF_BODY version two.")]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 100), txt, fontsize=12)
            doc.save(str(p))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="pdf/switch.pdf", file_path=pdf_a, title="SwitchDoc")
        due_at = datetime.now(UTC) + timedelta(milliseconds=120)
        await svc.upsert_file(
            collection_name="default",
            external_id="pdf/switch.pdf",
            file_path=pdf_b,
            title="SwitchDoc",
            valid_from=due_at,
        )

        # Wait until due_at passes; call search WITHOUT explicit activate_due_staged -> auto-activates!
        await asyncio.sleep(0.16)
        res_due = await svc.search(collection_name="default", query="Document version", latency_mode="fast")
        assert res_due.hits and "BETA_PDF_BODY" in res_due.hits[0].chunk.text_content

        # Now re-upload PDF A -> MUST NOT falsely skip and keep BETA_PDF_BODY!
        r_re = await svc.upsert_file(collection_name="default", external_id="pdf/switch.pdf", file_path=pdf_a, title="SwitchDoc")
        assert r_re.summary.pages_skipped == 0
        lin = await svc.get_document_by_external_id("default", "pdf/switch.pdf")
        assert lin is not None
        active = await svc.storage.get_active_chunks_for_lineage(lin.lineage_id)
        assert len(active) == 1
        assert "ALPHA_PDF_BODY" in active[0].text_content
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_page_skip_70_segment_drawing_and_font_threshold(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_pageskip.db")
    await svc.start()
    try:
        # 1. 70-segment path mutating ONLY vertex 67 within fixed bbox MUST NOT skip!
        p1 = tmp_path / "poly1.pdf"
        p2 = tmp_path / "poly2.pdf"
        for path, shift_v67 in [(p1, 0.0), (p2, 25.0)]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 60), "Complex Vector Path Chart", fontsize=12)
            shape = pg.new_shape()
            pts = [fitz.Point(80 + (i % 10) * 30, 120 + (i // 10) * 30) for i in range(72)]
            pts[67] = fitz.Point(pts[67].x, pts[67].y + shift_v67)
            shape.draw_polyline(pts)
            shape.finish(color=(0, 0, 1), width=1.5)
            shape.commit()
            doc.save(str(path))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="charts/poly.pdf", file_path=p1, title="Poly")
        r2 = await svc.upsert_file(collection_name="default", external_id="charts/poly.pdf", file_path=p2, title="Poly")
        assert r2.summary.pages_skipped == 0

        # 2. Font size 14.99 -> 15.01 crosses heading threshold -> MUST NOT skip!
        f1 = tmp_path / "font1.pdf"
        f2 = tmp_path / "font2.pdf"
        for path, sz in [(f1, 14.99), (f2, 15.01)]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 100), "Threshold Heading Line", fontsize=sz)
            pg.insert_text((72, 140), "Body content below.", fontsize=11)
            doc.save(str(path))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="docs/font.pdf", file_path=f1, title="FontDoc")
        rf2 = await svc.upsert_file(collection_name="default", external_id="docs/font.pdf", file_path=f2, title="FontDoc")
        assert rf2.summary.pages_skipped == 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_empty_version_snapshot_and_split_to_shifted_multihop(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_snap_dag.db")
    await svc.start()
    try:
        # 1. Empty v2 after non-empty v1 MUST return [] (never fall back to v1!)
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/empty_v2.md",
            title="Empty Test",
            text_content="# Intro\nNon-empty body content in version one.",
        )
        r2 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/empty_v2.md",
            title="Empty Test",
            text_content="",
        )
        assert r2.version == 2
        v2_chunks = await svc.storage.get_chunks_for_version(r1.lineage_id, 2)
        assert v2_chunks == []

        # 2. v1 (1 chunk) --split--> v2 (2 chunks) --pure heading rename (shifted)--> v3
        part_a = "Storage engine writes atomic delta commits with BLAKE3 cryptographic verification."
        part_b = "Bi-temporal query planner routes active staged and history partitions deterministically."
        s1 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/split_shift.md",
            title="Split Shift",
            text_content=f"# Design\n{part_a} {part_b}",
        )
        s2 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/split_shift.md",
            title="Split Shift",
            text_content=f"# Design\n{part_a}\n\n{part_b}",
        )
        assert s2.summary.splits >= 2

        # v3 renames heading ONLY (pure shifted!)
        s3 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/split_shift.md",
            title="Split Shift",
            text_content=f"# Architecture Design\n{part_a}\n\n{part_b}",
        )
        assert s3.summary.shifted == 2

        cmp_1_3 = await svc.compare_versions(
            collection_name="default",
            lineage_id=s1.lineage_id,
            version_a=1,
            version_b=3,
        )
        assert cmp_1_3.summary["split"] >= 2
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_async_backfill_survives_concurrent_finite_split(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_async_split.db")
    await svc.start()
    try:
        slow = CountingEmbedder(MockEmbedder(1024), delay_seconds=0.15)
        svc.embedder = slow
        svc.diff_engine.embedder = slow

        now = datetime.now(UTC)
        t0 = now - timedelta(days=90)
        # Async upsert A covering [T0, INF)
        r_a = await svc.upsert_text(
            collection_name="default",
            external_id="async/split.md",
            title="Async Split",
            text_content="# Rule\nOriginal PENDING rule text that will be split.",
            valid_from=t0,
            async_embed=True,
        )
        assert r_a.summary.embed_status == "PENDING"

        # Immediately commit finite window B [T0+30d, T0+60d) BEFORE A's async worker finishes!
        # This splits A into left residual [T0, T0+30d) and right residual [T0+60d, INF) with NEW chunk_ids!
        await svc.upsert_text(
            collection_name="default",
            external_id="async/split.md",
            title="Async Split",
            text_content="# Rule\nRetroactive override rule during audit window.",
            valid_from=t0 + timedelta(days=30),
            valid_to=t0 + timedelta(days=60),
            async_embed=False,
        )

        # Wait for A's async backfill worker to finish
        if svc.diff_engine._bg_tasks:
            await asyncio.gather(*list(svc.diff_engine._bg_tasks))

        # BOTH left & right residuals of A MUST be READY with non-null embeddings!
        live = await svc.storage.get_live_facts_for_lineage(r_a.lineage_id)
        a_residuals = [c for c in live if "Original PENDING rule" in c.text_content]
        assert len(a_residuals) == 2
        assert all(c.embed_status == "READY" and c.embedding is not None for c in a_residuals)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_default_browse_reads_active_version_not_unactivated_staged(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_browse.db")
    await svc.start()
    try:
        await svc.upsert_text(
            collection_name="default",
            external_id="docs/browse.md",
            title="Browse Doc",
            text_content="# Current\nActive version one content.",
        )
        await svc.upsert_text(
            collection_name="default",
            external_id="docs/browse.md",
            title="Browse Doc",
            text_content="# Future\nUnactivated staged version two content.",
            valid_from=datetime.now(UTC) + timedelta(days=10),
        )
        tree_res = await svc.browse_doc_tree(
            collection_name="default", external_id="docs/browse.md"
        )
        assert tree_res["version"] == 1
        assert all("Active version one" in c["text_content"] for c in tree_res["chunks"])
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r3_model_switch_same_dim_reembeds_instead_of_reusing_old_model_vector(tmp_path: Path):
    svc = _make_service(tmp_path, "r3_model_switch.db")
    await svc.start()
    try:
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/model_iso.md",
            title="Model Iso",
            text_content="# Policy\nIdentical content embedded under model A.",
        )
        assert r1.version == 1

        # Switch to a DIFFERENT model name with the SAME 1024 dimensions
        new_emb = CountingEmbedder(MockEmbedder(1024))
        new_emb.model_name = "different-model-v2-1024d"
        svc.embedder = new_emb
        svc.diff_engine.embedder = new_emb

        r2 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/model_iso.md",
            title="Model Iso",
            text_content="# Policy\nIdentical content embedded under model A.",
        )
        # Must NOT reuse old model A's vector!
        assert r2.summary.inserted == 1
        assert new_emb.embed_items_calls >= 1
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r4_staged_delete_only_version_syncs_page_fingerprints_on_activation(tmp_path: Path):
    svc = _make_service(tmp_path, "r4_del_only.db")
    await svc.start()
    try:
        pdf_2p = tmp_path / "two_pages.pdf"
        pdf_1p = tmp_path / "one_page.pdf"

        d2 = fitz.open()
        p1 = d2.new_page(width=595, height=842)
        p1.insert_text((72, 100), "Page One Stable Content", fontsize=12)
        p2 = d2.new_page(width=595, height=842)
        p2.insert_text((72, 100), "Page Two Removable Appendix", fontsize=12)
        d2.save(str(pdf_2p))
        d2.close()

        d1 = fitz.open()
        p1b = d1.new_page(width=595, height=842)
        p1b.insert_text((72, 100), "Page One Stable Content", fontsize=12)
        d1.save(str(pdf_1p))
        d1.close()

        r1 = await svc.upsert_file(collection_name="default", external_id="pdf/del.pdf", file_path=pdf_2p, title="DelDoc")
        assert r1.version == 1

        # Schedule delete-only v2 removing page 2 while keeping page 1 identical
        due = datetime.now(UTC) + timedelta(milliseconds=80)
        r2 = await svc.upsert_file(
            collection_name="default",
            external_id="pdf/del.pdf",
            file_path=pdf_1p,
            title="DelDoc",
            valid_from=due,
        )
        assert r2.staged is True
        await asyncio.sleep(0.12)
        await svc.activate_due_staged(datetime.now(UTC))

        # Active version MUST now be 2 (even though remaining chunk has version=1)
        active_ver = await svc.storage.get_active_version_for_lineage(r1.lineage_id)
        assert active_ver == 2

        # Re-upload 2-page PDF A -> Page 2 MUST be restored!
        r3 = await svc.upsert_file(collection_name="default", external_id="pdf/del.pdf", file_path=pdf_2p, title="DelDoc")
        assert r3.version == 3
        active = await svc.storage.get_active_chunks_for_lineage(r1.lineage_id)
        assert len(active) == 2
        assert any("Removable Appendix" in c.text_content for c in active)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r4_subpoint_bbox_move_and_shifted_pending_backfill(tmp_path: Path):
    svc = _make_service(tmp_path, "r4_subpt.db")
    await svc.start()
    try:
        # (a) 0.2pt horizontal shift MUST invalidate page-skip!
        p1 = tmp_path / "sub1.pdf"
        p2 = tmp_path / "sub2.pdf"
        for path, dx in [(p1, 0.0), (p2, 0.2)]:
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72.0 + dx, 100.0), "Subpoint Geometry Paragraph", fontsize=12)
            doc.save(str(path))
            doc.close()

        await svc.upsert_file(collection_name="default", external_id="pdf/sub.pdf", file_path=p1, title="Sub")
        r2 = await svc.upsert_file(collection_name="default", external_id="pdf/sub.pdf", file_path=p2, title="Sub")
        assert r2.summary.pages_skipped == 0

        # (b) Async v1 (PENDING) -> heading rename shifted v2 -> backfill completes READY!
        slow = CountingEmbedder(svc.embedder, delay_seconds=0.12)
        svc.embedder = slow
        svc.diff_engine.embedder = slow

        a1 = await svc.upsert_text(
            collection_name="default",
            external_id="async/shift.md",
            title="Async Shift",
            text_content="# Old Section\nBody text waiting for async backfill.",
            async_embed=True,
        )
        assert a1.summary.embed_status == "PENDING"

        a2 = await svc.upsert_text(
            collection_name="default",
            external_id="async/shift.md",
            title="Async Shift",
            text_content="# New Section\nBody text waiting for async backfill.",
            async_embed=False,
        )
        assert a2.summary.shifted == 1
        assert a2.summary.embed_status == "PENDING"

        if svc.diff_engine._bg_tasks:
            await asyncio.gather(*list(svc.diff_engine._bg_tasks))

        active = await svc.storage.get_active_chunks_for_lineage(a1.lineage_id)
        assert len(active) == 1
        assert active[0].embed_status == "READY"
        assert active[0].embedding is not None
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_r4_sqlite_cancelled_commit_rolls_back_before_next_put_setting(tmp_path: Path):
    svc = _make_service(tmp_path, "r4_cancel.db")
    await svc.start()
    try:
        r1 = await svc.upsert_text(
            collection_name="default",
            external_id="docs/cancel.md",
            title="Cancel Test",
            text_content="# V1\nOriginal atomic content.",
        )
        orig_apply = svc.storage._apply_interval_subtraction

        async def _cancel_mid_commit(*args, **kwargs):
            await orig_apply(*args, **kwargs)
            raise asyncio.CancelledError()

        svc.storage._apply_interval_subtraction = _cancel_mid_commit  # type: ignore[method-assign]
        with pytest.raises(asyncio.CancelledError):
            await svc.upsert_text(
                collection_name="default",
                external_id="docs/cancel.md",
                title="Cancel Test",
                text_content="# V2\nAborted replacement content.",
            )

        # Next unrelated write (put_setting) MUST NOT commit any partial state from cancelled upsert!
        await svc.storage.put_setting("probe", {"ok": True})

        lin = await svc.get_document_by_external_id("default", "docs/cancel.md")
        assert lin is not None
        assert lin.current_version == 1
        active = await svc.storage.get_active_chunks_for_lineage(r1.lineage_id)
        assert len(active) == 1
        assert "Original atomic content" in active[0].text_content
    finally:
        await svc.stop()
