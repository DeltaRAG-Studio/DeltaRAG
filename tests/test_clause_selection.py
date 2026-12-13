from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.clause_selection import clause_inputs, rank_clauses, select_four
from deltarag.engine.search_memo import SearchMemo
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord


def candidates():
    return [
        ChunkRecord(
            chunk_id=str(i),
            lineage_id=doc,
            anchor_id=str(i),
            collection_id="test",
            version=1,
            modality="text",
            text_content=body,
            exact_hash=str(i),
            valid_from=datetime(2023, 1, 1, tzinfo=UTC),
        )
        for i, (doc, body) in enumerate(
            [
                ("a", "15 General rules"),
                ("a", "(a) See paragraphs 20(b) and (c)."),
                ("a", "(b) Another condition"),
                ("b", "20 Exceptions"),
                ("b", "(b) Extension"),
                ("b", "(c) Renewal"),
                ("c", "22 Definitions"),
            ]
        )
    ]


def test_explicit_links_and_section_diversity():
    contexts, sections, edges = clause_inputs(candidates())
    assert contexts[4] == "20 Exceptions (b) Extension"
    assert contexts[3] == "20 Exceptions"
    assert edges == {(1, 4), (1, 5)}
    assert select_four([8, 9, 7, 6, 4, 5, 1], sections, edges) == [1, 0, 5, 6]
    assert select_four([8, 7, 6, 5, 9, 4, 1], sections, edges) == [4, 0, 1, 6]


def test_incomplete_or_ambiguous_documents():
    rows = candidates()
    assert clause_inputs(rows[1:]) is None
    rows[-1].text_content = "20 Duplicate"
    assert clause_inputs(rows) is None
    rows = candidates()
    rows[1].text_content = "(a) See section 200."
    assert clause_inputs(rows) is None
    rows = candidates()
    rows[4].needs_visual_verification = True
    assert clause_inputs(rows) is None


@pytest.mark.asyncio
async def test_context_cache_reuses_vectors_not_rankings():
    model = AsyncMock()
    model.provider_name = "mock"
    model.model_name = "test"
    model.dimensions = 2
    model.embed_items.return_value = [[i, 1] for i in range(7)]
    memo = SearchMemo()
    a = await rank_clauses(candidates(), [1, 0], model, memo, ("a",))
    b = await rank_clauses(candidates(), [0, 1], model, memo, ("a",))
    assert a != b
    model.embed_items.assert_awaited_once()
    model.embed_items.return_value = [[float("nan"), 1]] * 7
    with pytest.raises(ValueError):
        await rank_clauses(candidates(), [1, 0], model, memo, ("b",))


@pytest.mark.asyncio
async def test_service_failure_preserves_fused_order(tmp_path, monkeypatch):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        for i in range(6):
            await svc.upsert_text(
                collection_name="default",
                external_id=f"{i}.md",
                text_content=f"{i} Eligibility for travel under rule {i}.",
            )
        options = {
            "collection_name": "default",
            "query": "Eligibility for travel",
            "top_k": 4,
            "temporal_mode": "point_in_time",
            "latency_mode": "fast",
            "at_time": datetime.now(UTC),
        }
        mock = AsyncMock(side_effect=RuntimeError("unavailable"))
        monkeypatch.setattr("deltarag.engine.clause_selection.rank_clauses", mock)
        before = await svc.search(**options)
        mock.assert_not_awaited()
        cfg.lab.clause_evidence_selection = True
        after = await svc.search(**options)
        mock.assert_awaited_once()
        assert len(after.hits) == 4
        assert after.hits == before.hits
        assert any(d.code == "rerank_failed" for d in after.degradations)
    finally:
        await svc.stop()
