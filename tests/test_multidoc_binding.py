from datetime import UTC, datetime, timedelta

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


@pytest.mark.asyncio
@pytest.mark.parametrize("bind", [False, True])
async def test_reused_document_at_both_clocks(tmp_path, bind):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.lab.snapshot_citation_binding = bind
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        start = datetime(2020, 1, 1, tzinfo=UTC)
        change = start + timedelta(days=30)

        async def write(doc, date):
            return await svc.upsert_text(
                collection_name="default",
                external_id=doc,
                text_content=f"Eligibility for travel under the terms of document {doc}.",
                valid_from=date,
            )

        first = await write("alpha.md", start)
        other = await write("beta.md", start)
        latest = await write("alpha.md", change)
        assert latest.version == 2
        for valid, known, version in [
            (start, latest.committed_at, 1),
            (change, other.committed_at, 1),
            (change, latest.committed_at, 2 if bind else 1),
        ]:
            result = await svc.search(
                collection_name="default",
                query="Eligibility for travel",
                temporal_mode="point_in_time",
                at_time=valid,
                at_tx_time=known,
                top_k=4,
                latency_mode="fast",
                tree_boost_enabled=False,
                historical_tree_boost=False,
            )
            chunks = {h.chunk.lineage_id: h.chunk for h in result.hits}
            assert chunks[other.lineage_id].version == 1
            assert chunks[first.lineage_id].version == version
            tree = await svc.browse_doc_tree(
                collection_name="default", external_id="alpha.md", at_time=valid, at_tx_time=known,
            )
            assert tree["version"] == version
            assert {c["version"] for c in tree["chunks"]} == {version}
            if version == 2:
                assert tree["chunks"][0]["origin_version"] == 1
                assert chunks[first.lineage_id].origin_version == 1
    finally:
        await svc.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing", "moved", "overflow"])
async def test_unverified_revision_keeps_source_version(tmp_path, monkeypatch, failure):
    from unittest.mock import AsyncMock

    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.lab.snapshot_citation_binding = True
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        start = datetime(2020, 1, 1, tzinfo=UTC)
        for day in (0, 1):
            revision = await svc.upsert_text(
                collection_name="default", external_id="policy.md",
                text_content="Terms of eligibility.", valid_from=start + timedelta(days=day),
            )
        rows = await svc.storage.get_chunks_for_version(revision.lineage_id, 2)
        assert len(rows) == 1
        if failure == "overflow":
            monkeypatch.setattr("deltarag.engine.identifier_lookup.MAX_FACTS", 0)
        elif failure == "moved":
            rows[0].page_num = 99
        else:
            rows.clear()
        read = AsyncMock(return_value=rows)
        monkeypatch.setattr(svc.storage, "get_chunks_for_version", read)
        tree = await svc.browse_doc_tree(
            collection_name="default", external_id="policy.md",
            at_time=start + timedelta(days=1), at_tx_time=revision.committed_at,
        )
        assert tree["version"] == tree["chunks"][0]["version"] == 1
        assert tree["chunks"][0]["origin_version"] is None
        assert read.await_count == (0 if failure == "overflow" else 1)
    finally:
        await svc.stop()
