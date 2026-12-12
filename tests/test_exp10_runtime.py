import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from deltarag.config import DeltaRAGConfig, LabConfig
from deltarag.engine.identifier_lookup import identifier
from deltarag.engine.search_memo import SearchMemo
from deltarag.engine.service import DeltaRAGService
from deltarag.models import SystemSettingsUpdateRequest

FLAGS = {
    "snapshot_citation_binding": True,
    "exact_identifier_retrieval": True,
    "adaptive_reranking": True,
    "structural_recall_rescue": True,
    "search_model_cache": True,
}


def test_identifier_preserves_punctuation_and_rejects_questions():
    assert identifier("Cycle 3+ Record") == "Cycle 3+"
    assert identifier("1.40") == "1.40"
    assert identifier("型号 AB-2") == "型号 AB-2"
    assert identifier("Compare Cycle 1.4 and 1.40") is None
    assert identifier("Is it supported?") is None


@pytest.mark.asyncio
async def test_memo_collapses_and_does_not_cache_failures():
    memo = SearchMemo(capacity=1)

    async def work():
        await asyncio.sleep(0.01)
        return [1]

    call = AsyncMock(side_effect=work)
    assert await asyncio.gather(*(memo.get(b"a", call) for _ in range(5))) == [[1]] * 5
    assert call.await_count == 1
    await memo.get(b"b", call)
    fail = AsyncMock(side_effect=ValueError)
    with pytest.raises(ValueError):
        await memo.get(b"a", fail)
    assert await memo.get(b"a", call) == [1]
    assert call.await_count == 3


@pytest.mark.asyncio
async def test_exact_snapshot_and_rescue(tmp_path, monkeypatch):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "runtime.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.models.reranker.provider = "mock"
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:

        async def write(updated):
            return await svc.upsert_text(
                collection_name="default",
                external_id="model.md",
                source_format="md",
                text_content="# Cycle 3+\n\nStable plus.\n\n# Cycle 3\n\n" + updated,
            )

        first = await write("Older data.")
        at = datetime.now(UTC)
        await write("New data.")
        await svc.update_settings(SystemSettingsUpdateRequest(lab=LabConfig(**FLAGS)))
        engine = svc.retrieval
        rr = AsyncMock(wraps=engine.reranker.rerank)
        monkeypatch.setattr(engine.reranker, "rerank", rr)

        async def search(**kw):
            return await svc.search(
                collection_name="default",
                lineage_ids=[first.lineage_id],
                query="Cycle 3+ Record",
                top_k=2,
                **kw,
            )

        now = await search()
        assert now.identifier_match == "exact" and now.rerank_skipped_exact
        assert now.hits[0].chunk.section_path == "Cycle 3+"
        assert now.hits[0].chunk.version == 2 and now.hits[0].chunk.origin_version == 1
        assert "Version: v2" in now.hits[0].context_envelope
        old = await search(temporal_mode="point_in_time", at_time=at, at_tx_time=at)
        assert old.hits[0].chunk.version == 1 and old.hits[0].chunk.origin_version is None
        assert "New data" not in str(old.hits)
        assert rr.await_count == 0
        monkeypatch.setattr(
            engine, "_recall_and_fuse_collection", AsyncMock(return_value=([], 0, 0))
        )
        rescued = await search()
        assert rescued.identifier_match == "rescued"
        assert rescued.hits[0].chunk.text_content == "Stable plus."
        await svc.update_settings(
            SystemSettingsUpdateRequest(lab=LabConfig(structural_recall_rescue=False))
        )
        assert not (await search()).hits
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_cache_scope_and_disable(tmp_path, monkeypatch):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "runtime.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.models.reranker.provider = "mock"
    cfg.lab = LabConfig(**FLAGS)
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        for col in ("one", "two"):
            await svc.upsert_text(
                collection_name=col, external_id="guide.md", text_content="# Intro\n\nTest info"
            )
        engine = svc.retrieval
        embed = AsyncMock(wraps=engine.embedder.embed_query)
        rr = AsyncMock(wraps=engine.reranker.rerank)
        monkeypatch.setattr(engine.embedder, "embed_query", embed)
        monkeypatch.setattr(engine.reranker, "rerank", rr)
        for col in ("one", "one", "two"):
            result = await svc.search(
                collection_name=col, query="Test info", lineage_ids=["guide.md"]
            )
            assert result.hits and not result.rerank_skipped_exact
        assert embed.await_count == rr.await_count == 2
        await svc.update_settings(
            SystemSettingsUpdateRequest(lab=LabConfig(search_model_cache=False))
        )
        await svc.search(collection_name="one", query="Test info", lineage_ids=["guide.md"])
        assert embed.await_count == rr.await_count == 3
    finally:
        await svc.stop()


def test_cache_key_isolation():
    from types import SimpleNamespace

    from deltarag.engine.search_memo import memo_key

    model = SimpleNamespace(provider_name="mock", model_name="model", dimensions=256)

    def key(tenant="t1", docs=("one", "two"), n=2):
        return memo_key((tenant, "same-id"), model, "rerank", list(docs), n)

    assert len({key(), key("t2"), key(docs=("two", "one")), key(n=1)}) == 4
    first = key()
    model.dimensions = 512
    assert first != key()


def test_duplicate_headings_do_not_short_circuit():
    from types import SimpleNamespace

    from deltarag.engine.identifier_lookup import unique_exact

    a = SimpleNamespace(section_path="USA > Cycle 3+")
    b = SimpleNamespace(section_path="UK > Cycle 3+")
    assert unique_exact("Cycle 3+", [a, b]) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("deferred", [False, True])
async def test_leaf_reuse_and_exact_query_bypass(tmp_path, monkeypatch, deferred):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "runtime.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "mock"
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.update_settings(
            SystemSettingsUpdateRequest(
                lab=LabConfig(
                    **FLAGS,
                    reuse_leaf_vectors=True,
                    exact_query_bypass=True,
                    adaptive_tree_weight=True,
                )
            )
        )
        receipt = await svc.upsert_text(
            collection_name="default",
            external_id="parts.md",
            source_format="md",
            text_content="# Model AB-2\n\nTitanium housing.\n\n# Notes\n\nOther information.",
            async_embed=deferred,
        )
        if deferred:
            await asyncio.gather(*svc.diff_engine._bg_tasks)
            await svc.diff_engine.process_pending_embedding_jobs()
        col = await svc.storage.get_collection("default")
        nodes = {n.title: n for n in await svc.storage.get_active_toc_vectors(col.collection_id)}
        assert nodes["Model AB-2"].anchor_embedding is None
        assert nodes["Model AB-2"].text_medoids
        assert nodes["Notes"].anchor_embedding
        embed = AsyncMock(wraps=svc.retrieval._embed_query_safe)
        monkeypatch.setattr(svc.retrieval, "_embed_query_safe", embed)
        args = {"collection_name": "default", "lineage_ids": [receipt.lineage_id]}
        result = await svc.search(**args, query="Model AB-2", top_k=1)
        assert result.embedding_skipped_exact and result.rerank_skipped_exact
        assert result.hits[0].chunk.text_content == "Titanium housing."
        embed.assert_not_awaited()
        for query, count in [("Model AB-2", 2), ("Model AB-3", 1), ("Titanium housing", 1)]:
            fallback = await svc.search(**args, query=query, top_k=count)
            assert not fallback.embedding_skipped_exact
        assert embed.await_count == 3
        await svc.update_settings(
            SystemSettingsUpdateRequest(
                lab=LabConfig(
                    exact_query_bypass=False,
                    reuse_leaf_vectors=False,
                )
            )
        )
        assert not svc.diff_engine.reuse_leaf_vectors
        assert not (await svc.search(**args, query="Model AB-2", top_k=1)).embedding_skipped_exact
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_tree_agreement_reduces_prior(tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "runtime.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.models.embedding.provider = "mock"
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.upsert_text(
            collection_name="default",
            external_id="note.md",
            text_content="# Housing\n\nTitanium housing",
            source_format="md",
        )
        for mode in ["latest", "point_in_time"]:

            async def lookup(active, temporal_mode=mode):
                svc.retrieval.configure_lab(LabConfig(adaptive_tree_weight=active))
                res = await svc.search(
                    collection_name="default",
                    query="Titanium housing",
                    temporal_mode=temporal_mode,
                    historical_tree_boost=True,
                    latency_mode="fast",
                    top_k=1,
                )
                return res.hits[0].tree_prior_score

            baseline = await lookup(False)
            assert baseline and baseline > 0
            assert await lookup(True) == pytest.approx(baseline / 2)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_oversized_scope_falls_back_without_claiming_uniqueness(tmp_path, monkeypatch):
    from deltarag.engine import identifier_lookup

    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "runtime.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    cfg.models.embedding.provider = "mock"
    cfg.lab = LabConfig(**FLAGS, exact_query_bypass=True)
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        doc = await svc.upsert_text(
            collection_name="default",
            external_id="many.md",
            source_format="md",
            text_content="# AB-2\n\nOne.\n\n# AB-3\n\nTwo.\n\n# AB-4\n\nThree.",
        )
        monkeypatch.setattr(identifier_lookup, "MAX_FACTS", 1)
        result = await svc.search(
            collection_name="default", query="AB-2", lineage_ids=[doc.lineage_id], top_k=1
        )
        assert result.identifier_match == "none"
        assert not result.embedding_skipped_exact
        assert not result.rerank_skipped_exact
        assert result.hits
    finally:
        await svc.stop()


def test_runtime_evidence_integrity():
    import hashlib
    import json
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "benchmarks/evidence/exp10-runtime"
    for provider in ("dashscope", "jina"):
        ids = None
        for prefix in ("", "expanded-", "compact-"):
            paths = list(folder.glob(f"{prefix}{provider}-*.json"))
            assert paths
            for path in paths:
                raw = path.read_bytes()
                assert path.stem.endswith(hashlib.sha256(raw).hexdigest()[:10])
                report = json.loads(raw)
                rows = report["items"]
                current = {row["id"] for row in rows}
                assert len(current) == len(rows) == 162
                if ids is None:
                    ids = current
                assert ids == current
                if prefix == "compact-":
                    assert report["top_k"] == 1
                    assert all(r["hit_count"] <= 1 for r in rows)
                    assert {q for q, arm in report["bypass"] if arm == "pit"} == {
                        r["id"] for r in rows if r["matches"]
                    }


@pytest.mark.asyncio
async def test_memo_cancelled_owner_does_not_cancel_waiters():
    started = asyncio.Event()
    memo = SearchMemo()

    async def slow():
        started.set()
        await asyncio.Event().wait()

    owner = asyncio.create_task(memo.get(b"same", slow))
    await started.wait()
    retry = AsyncMock(return_value=[42])
    waiter = asyncio.create_task(memo.get(b"same", retry))
    await asyncio.sleep(0)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    assert await asyncio.wait_for(waiter, timeout=2) == [42]
    assert await memo.get(b"same", retry) == [42]
    retry.assert_awaited_once()
