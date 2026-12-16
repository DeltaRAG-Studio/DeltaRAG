from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.metadata_filter import normalize_attributes, parse_filter


def test_attribute_and_filter_validation():
    rows = {key: (value, kind) for key, value, kind in normalize_attributes({
        "department": " A ",
        "published_on": "2024-06-01",
        "note": "2024-02-31",
    })}
    assert rows["department"] == ("A", "keyword")
    assert rows["published_on"] == ("2024-06-01", "date")
    assert rows["note"] == ("2024-02-31", "keyword")
    assert parse_filter(None) is None
    assert parse_filter({}) is None
    parsed = parse_filter({
        "department": {"eq": "A", "in": ["A", "B"]},
        "published_on": {"gte": "2024-06-01", "lt": "2024-12-31"},
    })
    assert parsed is not None and len(parsed.fields) == 2
    for raw in (
        {"department": {"contains": "A"}},
        {"department": {"eq": "A", "gte": "2024-06-01"}},
        {"published_on": {"gte": "2024-12-31", "lt": "2024-06-01"}},
        {"published_on": {"gte": "2024-02-31"}},
        {"department": {"in": []}},
        {"1bad": {"eq": "A"}},
        ["department"],
    ):
        with pytest.raises(ValueError):
            parse_filter(raw)
    for raw in ({"department": ""}, {"department": "x" * 201}, {"": "A"}, "A"):
        with pytest.raises(ValueError):
            normalize_attributes(raw)


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def service(request, tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "metadata.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 384
    cfg.models.reranker.provider = "none"
    if request.param == "sqlite":
        svc = DeltaRAGService(cfg)
        await svc.storage.init()
        try:
            yield svc
        finally:
            await svc.storage.close()
        return
    if os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1":
        pytest.skip("Enable the PostgreSQL contract with DELTARAG_RUN_DOCKER_TESTS=1")
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    cfg.storage.backend = "postgres"
    dsn = os.environ["DELTARAG_TEST_POSTGRES_DSN"]
    database = f"metadata_{uuid4().hex}"
    cfg.storage.postgres_dsn = make_conninfo(dsn, dbname=database)
    schema = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            async with await psycopg.AsyncConnection.connect(cfg.storage.postgres_dsn, autocommit=True) as conn:
                await conn.execute(schema.read_text(encoding="utf-8"))
            svc = DeltaRAGService(cfg)
            try:
                await svc.storage.init()
                yield svc
            finally:
                await svc.storage.close()
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


def _search(service, collection, query, **kwargs):
    return service.search(
        collection_name=collection,
        query=query,
        top_k=kwargs.pop("top_k", 5),
        tree_boost_enabled=False,
        historical_tree_boost=False,
        latency_mode="fast",
        fusion_mode="rrf",
        **kwargs,
    )


async def test_metadata_filter_narrows_recall_before_top_k(service):
    collection = "policies"
    target = "背景说明 ORCHID_META 补充"
    written = await service.upsert_text(
        collection_name=collection, external_id="target.md", text_content=target,
        metadata={"department": "A"},
    )
    for index in range(101):
        await service.upsert_text(
            collection_name=collection, external_id=f"noise-{index}.md", text_content="ORCHID_META",
            metadata={"department": "B"},
        )
    open_match = await _search(service, collection, "ORCHID_META", top_k=1)
    assert open_match.hits[0].chunk.external_id != "target.md"
    narrowed = await _search(
        service, collection, "ORCHID_META", top_k=1,
        metadata_filter={"department": {"eq": "A"}},
    )
    assert [hit.chunk.external_id for hit in narrowed.hits] == ["target.md"]
    assert narrowed.hits[0].chunk.text_content == target
    assert narrowed.hits[0].chunk.version == written.version
    included = await _search(
        service, collection, "ORCHID_META", top_k=5,
        metadata_filter={"department": {"in": ["A", "Z"]}},
    )
    assert {hit.chunk.external_id for hit in included.hits} == {"target.md"}
    for filt in ({"department": {"eq": "Z"}}, {"owner": {"eq": "A"}}):
        missed = await _search(service, collection, "ORCHID_META", metadata_filter=filt)
        assert missed.hits == []
    await service.upsert_text(
        collection_name=collection, external_id="plain.md", text_content="ORCHID_META plain",
    )
    still = await _search(
        service, collection, "ORCHID_META", metadata_filter={"department": {"eq": "A"}},
    )
    assert {hit.chunk.external_id for hit in still.hits} == {"target.md"}

    await service.upsert_text(
        collection_name="other", external_id="foreign.md", text_content="ORCHID_META foreign",
        metadata={"department": "A"},
    )
    local = await _search(
        service, collection, "ORCHID_META", metadata_filter={"department": {"eq": "A"}},
    )
    assert {hit.chunk.external_id for hit in local.hits} == {"target.md"}
    foreign = await _search(
        service, "other", "ORCHID_META", metadata_filter={"department": {"eq": "A"}},
    )
    assert [hit.chunk.external_id for hit in foreign.hits] == ["foreign.md"]

    markdown = await service.storage.get_version_markdown(written.lineage_id, written.version)
    assert markdown == target
    assert await service.storage.version_attributes(written.lineage_id, written.version) == [
        ("department", "A", "keyword"),
    ]


async def test_metadata_follows_the_visible_version(service):
    valid = datetime(2024, 6, 1, tzinfo=UTC)
    first = await service.upsert_text(
        collection_name="transfers", external_id="memo.md", text_content="部门调动 ORCHID_MOVE",
        valid_from=valid, metadata={"department": "A"},
    )
    second = await service.upsert_text(
        collection_name="transfers", external_id="memo.md", text_content="部门调动 ORCHID_MOVE",
        valid_from=valid, metadata={"department": "B"},
    )
    assert second.version == 2
    assert second.summary.inserted == 0
    assert second.summary.reused > 0
    observed = datetime(2024, 6, 30, tzinfo=UTC)

    async def visible(tx):
        result = await _search(
            service, "transfers", "ORCHID_MOVE", temporal_mode="point_in_time",
            at_time=observed, at_tx_time=tx, top_k=5,
        )
        return [(hit.chunk.version, hit.chunk.external_id) for hit in result.hits]

    assert await visible(first.committed_at) == [(1, "memo.md")]
    assert await visible(second.committed_at) == [(2, "memo.md")]
    before = await _search(
        service, "transfers", "ORCHID_MOVE", temporal_mode="point_in_time",
        at_time=observed, at_tx_time=first.committed_at,
        metadata_filter={"department": {"eq": "A"}},
    )
    after = await _search(
        service, "transfers", "ORCHID_MOVE", temporal_mode="point_in_time",
        at_time=observed, at_tx_time=second.committed_at,
        metadata_filter={"department": {"eq": "A"}},
    )
    assert [hit.chunk.version for hit in before.hits] == [1]
    assert after.hits == []
    current = await _search(
        service, "transfers", "ORCHID_MOVE", metadata_filter={"department": {"eq": "B"}},
    )
    assert [hit.chunk.version for hit in current.hits] == [2]


async def test_omitted_metadata_is_inherited_and_empty_object_clears_it(service):
    first = await service.upsert_text(
        collection_name="inherit", external_id="note.md", text_content="ORCHID_KEEP one",
        metadata={"department": "A", "published_on": "2024-06-01"},
    )
    kept = await service.upsert_text(
        collection_name="inherit", external_id="note.md", text_content="ORCHID_KEEP two",
    )
    assert await service.storage.version_attributes(kept.lineage_id, kept.version) == (
        await service.storage.version_attributes(first.lineage_id, first.version)
    )
    cleared = await service.upsert_text(
        collection_name="inherit", external_id="note.md", text_content="ORCHID_KEEP three",
        metadata={},
    )
    assert await service.storage.version_attributes(cleared.lineage_id, cleared.version) == []
    assert (await _search(
        service, "inherit", "ORCHID_KEEP", metadata_filter={"department": {"eq": "A"}},
    )).hits == []
    dated = await _search(service, "inherit", "ORCHID_KEEP", metadata_filter={"published_on": {"gte": "2024-01-01"}})
    assert dated.hits == []


async def test_date_filter_is_inclusive_at_the_start_and_exclusive_at_the_end(service):
    for name, day, text in (
        ("early", "2024-01-01", "ORCHID_DATE early"),
        ("middle", "2024-06-01", "ORCHID_DATE middle"),
        ("late", "2024-12-31", "ORCHID_DATE late"),
    ):
        await service.upsert_text(
            collection_name="dates", external_id=f"{name}.md", text_content=text,
            metadata={"published_on": day},
        )
    window = await _search(
        service, "dates", "ORCHID_DATE",
        metadata_filter={"published_on": {"gte": "2024-06-01", "lt": "2024-12-31"}},
    )
    assert [hit.chunk.external_id for hit in window.hits] == ["middle.md"]
    opened = await _search(
        service, "dates", "ORCHID_DATE",
        metadata_filter={"published_on": {"gte": "2024-12-31"}},
    )
    assert [hit.chunk.external_id for hit in opened.hits] == ["late.md"]


async def test_metadata_filter_rejects_unsupported_search_paths(service):
    await service.upsert_text(
        collection_name="limits", external_id="one.md", text_content="ORCHID_LIMIT",
        metadata={"department": "A"},
    )
    for kwargs in (
        {"temporal_mode": "timeline_diff"},
        {"structural_hop": True},
        {"image_bytes": b"png"},
    ):
        with pytest.raises(ValueError, match="single-collection text search"):
            await _search(service, "limits", "ORCHID_LIMIT", metadata_filter={"department": {"eq": "A"}}, **kwargs)
    with pytest.raises(ValueError):
        await service.upsert_text(
            collection_name="limits", external_id="two.md", text_content="ORCHID_LIMIT two",
            metadata=None,
        )

    user, token = await service.rbac.register(
        email="owner@example.test", username="owner", password="testpassword",
    )
    app = create_app(service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        created = await client.post("/api/v1/collections", json={"name": "api-meta"})
        assert created.status_code == 200, created.text
        name = created.json()["name"]
        rejected = await client.post(
            f"/api/v1/collections/{name}/documents/upsert-text",
            json={"external_id": "a.md", "content": "ORCHID_API", "metadata": None},
        )
        assert rejected.status_code == 400
        saved = await client.post(
            f"/api/v1/collections/{name}/documents/upsert-text",
            json={"external_id": "a.md", "content": "ORCHID_API", "metadata": {"department": "A"}},
        )
        assert saved.status_code == 200, saved.text
        bad = await client.post(
            f"/api/v1/collections/{name}/search",
            json={"query": "ORCHID_API", "metadata_filter": {"department": {"contains": "A"}}},
        )
        assert bad.status_code == 422
        found = await client.post(
            f"/api/v1/collections/{name}/search",
            json={"query": "ORCHID_API", "metadata_filter": {"department": {"eq": "A"}}, "tree_boost_enabled": False},
        )
        assert found.status_code == 200
        assert found.json()["hits"][0]["chunk"]["external_id"] == "a.md"
    assert user["user_id"]

    previous = getattr(service.storage, "qdrant", None)
    service.storage.qdrant = object()
    try:
        degraded = await _search(
            service, "limits", "ORCHID_LIMIT", metadata_filter={"department": {"eq": "A"}},
        )
    finally:
        service.storage.qdrant = previous
    assert "external_vector_index_skipped" in {item.code for item in degraded.degradations}
    assert degraded.hits
