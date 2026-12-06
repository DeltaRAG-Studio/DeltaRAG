"""Retrieval must separate "nothing matched" from "index or model unavailable"."""

from __future__ import annotations

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.retrieval import classify_result_status, summarize_embedding_readiness
from deltarag.engine.service import DeltaRAGService
from deltarag.models import SearchDegradation
from deltarag.providers.base import BaseEmbedder, BaseReranker, ModalInput, RankedItem


def _make_service(tmp_path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "degrade.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


DOC = """# Deployment handbook

The rollout checklist covers blue-green cutover and rollback drills.

## Rollback

Revert the release tag, drain the queue, then replay the migration.
"""


class FailingEmbedder(BaseEmbedder):
    provider_name = "mock"
    model_name = "broken-embed"
    dimensions = 1024
    supports_vision = False

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        raise RuntimeError("embedding backend unavailable")


class TextOnlyEmbedder(BaseEmbedder):
    provider_name = "mock"
    model_name = "text-only"
    dimensions = 1024
    supports_vision = False

    def __init__(self) -> None:
        self.seen: list[ModalInput] = []

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        self.seen.extend(items)
        return [[0.01] * self.dimensions for _ in items]


class NarrowEmbedder(BaseEmbedder):
    provider_name = "mock"
    model_name = "narrow"
    dimensions = 256
    supports_vision = False

    def __init__(self) -> None:
        self.seen: list[ModalInput] = []

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        self.seen.extend(items)
        return [[0.01] * self.dimensions for _ in items]


class BrokenReranker(BaseReranker):
    provider_name = "mock"
    model_name = "broken-rerank"
    supports_vision = True

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        raise RuntimeError("rerank backend unavailable")


def test_readiness_summary_flags_visual_pending() -> None:
    readiness, notes = summarize_embedding_readiness(
        {"ready_text": 8, "pending_visual_region": 3}
    )
    assert readiness == "partial_pending"
    codes = {note.code: note.severity for note in notes}
    assert codes["visual_vectors_pending"] == "warning"

    readiness, notes = summarize_embedding_readiness({"ready_text": 2, "failed_text": 1})
    assert readiness == "failed_chunks"
    assert {note.code for note in notes} == {"text_vectors_failed"}

    readiness, notes = summarize_embedding_readiness({})
    assert readiness == "unknown"
    assert notes[0].code == "index_empty"


def test_result_status_separates_empty_from_unavailable() -> None:
    assert classify_result_status(hit_count=2, ready_chunks=5, total_chunks=5, degradations=[]) == "ok"
    assert (
        classify_result_status(hit_count=0, ready_chunks=5, total_chunks=5, degradations=[]) == "empty"
    )
    assert (
        classify_result_status(hit_count=0, ready_chunks=0, total_chunks=9, degradations=[])
        == "not_ready"
    )
    assert (
        classify_result_status(
            hit_count=0,
            ready_chunks=4,
            total_chunks=4,
            degradations=[SearchDegradation(code="query_embedding_failed")],
        )
        == "degraded_empty"
    )
    assert (
        classify_result_status(hit_count=0, ready_chunks=0, total_chunks=0, degradations=[])
        == "empty"
    )


@pytest.mark.asyncio
async def test_embedding_failure_is_reported_and_lexical_recall_still_answers(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="ops.md", text_content=DOC)
        svc.retrieval.embedder = FailingEmbedder()

        res = await svc.search(collection_name="default", query="rollback drill", top_k=3)

        codes = {d.code for d in res.degradations}
        assert "query_embedding_failed" in codes
        assert "tree_boost_unavailable" in codes
        assert res.channels.dense_text == 0
        assert res.channels.lexical > 0
        assert res.hits, "lexical recall must still return the handbook"
        assert res.result_status == "ok"
        assert res.vector_readiness == "ready"
    finally:
        await svc.stop()


@pytest.mark.parametrize("embedder_factory", [TextOnlyEmbedder, NarrowEmbedder])
@pytest.mark.asyncio
async def test_dimension_mismatch_and_image_drop_are_explicit(tmp_path, embedder_factory) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="ops.md", text_content=DOC)
        embedder = embedder_factory()
        svc.retrieval.embedder = embedder

        res = await svc.search(
            collection_name="default",
            query="blue-green cutover",
            image_bytes=b"\x89PNG\r\n\x1a\nfake",
            top_k=3,
        )

        codes = {d.code for d in res.degradations}
        assert "query_image_unsupported" in codes
        assert embedder.seen and all(item.image_bytes is None for item in embedder.seen)
        if embedder_factory is NarrowEmbedder:
            assert "query_embedding_dimension_mismatch" in codes
            assert res.channels.dense_text == 0
        # Lexical recall keeps working after either degradation.
        assert res.channels.lexical > 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_pending_vectors_report_not_ready_instead_of_no_match(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="ops.md", text_content=DOC)
        await svc.storage.conn.execute("UPDATE chunks_active SET embed_status = 'PENDING'")
        await svc.storage.conn.commit()

        res = await svc.search(
            collection_name="default",
            query="zzzqqq unrelatedtoken",
            tree_boost_enabled=False,
            top_k=3,
        )

        assert res.hits == []
        assert res.result_status == "not_ready"
        assert res.index_freshness == "partial_pending"
        assert res.vector_readiness == "partial_pending"
        codes = {d.code for d in res.degradations}
        assert "text_vectors_pending" in codes
        assert res.chunk_counts.get("pending_text", 0) >= 1
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_rerank_failure_is_reported_without_losing_hits(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="ops.md", text_content=DOC)
        svc.retrieval.reranker = BrokenReranker()

        res = await svc.search(collection_name="default", query="rollback drill", top_k=3)

        assert res.hits
        assert all(hit.rerank_score is None for hit in res.hits)
        assert "rerank_failed" in {d.code for d in res.degradations}
        assert res.result_status == "ok"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_federated_search_aggregates_health(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.upsert_text(collection_name="default", external_id="ops.md", text_content=DOC)
        await svc.ensure_collection("handbook")
        await svc.upsert_text(
            collection_name="handbook",
            external_id="draft.md",
            text_content="# Draft\n\nBlue-green cutover notes for the quarterly release.",
        )
        await svc.storage.conn.execute(
            "UPDATE chunks_active SET embed_status = 'PENDING' WHERE collection_id = "
            "(SELECT collection_id FROM collections WHERE name = 'handbook')"
        )
        await svc.storage.conn.commit()
        svc.retrieval.embedder = FailingEmbedder()

        from deltarag.models import SearchHealth

        health = SearchHealth()
        merged, _elapsed, columns = await svc.search_multi(
            collection_names=["default", "handbook"],
            query="release cutover",
            top_k=3,
            health=health,
        )

        assert set(columns) == {"default", "handbook"}
        assert merged, "text search still answers from the default base"
        assert health.result_status == "ok"
        codes = {d.code for d in health.degradations}
        assert "query_embedding_failed" in codes
        assert "text_vectors_pending" in codes
        assert health.channels.lexical > 0
        assert health.counts.get("pending_text", 0) >= 1

        # The MCP payload adds an explicit hint when an empty answer is unreliable.
        from deltarag.engine.search_evidence import retrieval_health_payload

        degraded = SearchHealth(result_status="not_ready")
        payload = retrieval_health_payload(degraded)
        assert payload["result_status"] == "not_ready"
        assert "hint" in payload
        assert "hint" not in retrieval_health_payload(SearchHealth())
    finally:
        await svc.stop()
