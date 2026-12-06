from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def service(request, tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "contract.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 384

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
    database = f"contract_{uuid4().hex}"
    cfg.storage.postgres_dsn = make_conninfo(dsn, dbname=database)
    schema = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            async with await psycopg.AsyncConnection.connect(
                cfg.storage.postgres_dsn, autocommit=True
            ) as conn:
                await conn.execute(schema.read_text(encoding="utf-8"))
            svc = DeltaRAGService(cfg)
            try:
                await svc.storage.init()
                yield svc
            finally:
                await svc.storage.close()
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


async def test_settings_and_collections(service):
    storage = service.storage
    assert await storage.get_setting("preferences") is None
    for value in ({"theme": "dark", "nested": [1, None]}, {"theme": "light"}):
        updated = await storage.put_setting("preferences", value)
        assert await storage.get_setting("preferences") == (value, updated)

    assert await storage.get_collection("policies") is None
    col = await storage.create_collection("policies", "mock", "initial", 384, "Policies")
    await storage.update_collection_tenant(col.name, "team_a")
    await storage.update_collection_embed_spec(
        col.collection_id, embed_provider="mock", embed_model="replacement", embedding_dim=384
    )
    stored = await storage.get_collection(col.name)
    assert stored is not None
    assert (stored.tenant_id, stored.embed_model, stored.description) == (
        "team_a",
        "replacement",
        "Policies",
    )
    assert stored in await storage.list_collections()
    assert not await storage.has_pending_embeddings(col.collection_id)
    assert await storage.delete_collection(col.name) == []
    assert await storage.get_collection(col.name) is None


async def test_chat_messages_and_blob_acl(service):
    storage = service.storage
    for conversation, tenant in (("a", "team_a"), ("b", "team_b")):
        await storage.create_conversation(
            conversation_id=conversation,
            collection_name="default",
            title="Draft",
            tenant_id=tenant,
            owner_user_id="alice",
        )
    visible = await storage.list_conversations(limit=1, tenant_id="team_a", owner_user_id="alice")
    assert [row["conversation_id"] for row in visible] == ["a"]
    await storage.update_conversation_ownership("a", tenant_id="team_c", owner_user_id="bob")
    assert await storage.list_conversations(tenant_id="team_a", owner_user_id="alice") == []
    moved = await storage.list_conversations(tenant_id="team_c", owner_user_id="alice")
    assert [row["conversation_id"] for row in moved] == ["a"]
    await storage.update_conversation("a", title="Published")
    assert (await storage.get_conversation("a"))["title"] == "Published"

    message = await storage.append_chat_message(
        message_id="msg", conversation_id="a", role="user", content="hello"
    )
    assert message["content"] == "hello"
    assert [row["message_id"] for row in await storage.list_chat_messages("a")] == ["msg"]
    assert not await storage.delete_chat_message("b", "msg")
    assert await storage.delete_chat_message("a", "msg")
    assert await storage.list_chat_messages("a") == []
    assert await storage.delete_conversation("a")
    assert await storage.get_conversation("a") is None

    for resource, tenant in (("left", "team_a"), ("right", "team_b")):
        await storage.add_blob_acl(
            blob_uri="blobs/shared.png",
            resource_kind="avatar",
            resource_id=resource,
            tenant_id=tenant,
        )
    assert {row["tenant_id"] for row in await storage.list_blob_acls("blobs/shared.png")} == {
        "team_a",
        "team_b",
    }
    await storage.delete_blob_acls_for_resource("avatar", "left")
    assert [row["resource_id"] for row in await storage.list_blob_acls("blobs/shared.png")] == [
        "right"
    ]


async def test_document_versions_and_temporal_visibility(service):
    storage = service.storage
    now = datetime.now(UTC)
    scheduled = now + timedelta(days=1)
    first = await service.upsert_text(
        collection_name="policies",
        external_id="rules",
        text_content="# Policy\n\ncedarlimit 30",
        valid_from=now - timedelta(days=1),
    )
    second = await service.upsert_text(
        collection_name="policies",
        external_id="rules",
        text_content="# Policy\n\npinelimit 45",
        valid_from=scheduled,
    )
    col = await storage.get_collection("policies")
    lineage = await storage.get_lineage(first.lineage_id)
    assert await storage.get_lineage_by_external_id(col.collection_id, "rules") == lineage
    assert await storage.list_lineages(col.collection_id) == [lineage]
    assert sorted(v.version for v in await storage.list_versions(first.lineage_id)) == [1, 2]
    assert (await storage.get_version(first.lineage_id, 2)).version == second.version
    assert await storage.get_active_version_for_lineage(first.lineage_id) == 1
    chunks = await storage.get_active_chunks_for_lineage(first.lineage_id)
    assert chunks and all(chunk.version == 1 for chunk in chunks)
    ids = {chunk.chunk_id for chunk in chunks}
    assert await storage.filter_active_chunk_ids(col.collection_id, list(ids)) == ids
    assert any(
        "pinelimit" in chunk.text_content
        for chunk in await storage.get_chunks_for_version(first.lineage_id, 2)
    )
    assert await storage.bm25_search_active(col.collection_id, "cedarlimit")
    assert not await storage.bm25_search_active(col.collection_id, "pinelimit")
    _, _, history = await storage.search_point_in_time(
        col.collection_id, [], "pinelimit", scheduled
    )
    assert history and all(chunk.version == 2 for chunk, _ in history)
    assert await storage.activate_due_staged(scheduled) > 0
    assert await storage.activate_due_staged(scheduled) == 0
    assert await storage.bm25_search_active(col.collection_id, "pinelimit", as_of_valid=scheduled)
    assert not await storage.bm25_search_active(
        col.collection_id, "cedarlimit", as_of_valid=scheduled
    )
    assert await storage.soft_delete_lineage(first.lineage_id, scheduled + timedelta(seconds=1)) > 0
    assert await storage.list_lineages(col.collection_id, include_deleted=False) == []
    assert await storage.get_version(first.lineage_id, 1) is not None
    await storage.hard_delete_lineage(first.lineage_id)
    assert await storage.get_lineage(first.lineage_id) is None


async def test_embedding_queue_and_search_readiness(service, monkeypatch):
    storage = service.storage
    engine = service.diff_engine
    process_jobs = engine.process_pending_embedding_jobs
    resume = asyncio.Event()

    async def paused_worker(**kwargs):
        await resume.wait()
        return await process_jobs(**kwargs)

    monkeypatch.setattr(engine, "process_pending_embedding_jobs", paused_worker)
    receipt = await service.upsert_text(
        collection_name="manuals",
        external_id="manual",
        text_content="# Repairs\n\nTorque values require calibration.",
        async_embed=True,
    )
    workers = tuple(engine._bg_tasks)
    try:
        col = await storage.get_collection("manuals")
        assert await storage.has_pending_embeddings(col.collection_id)
        assert await storage.count_open_chunk_jobs(receipt.lineage_id, receipt.version) > 0
        assert await storage.bm25_search_active(col.collection_id, "calibration")
        assert not await storage.vector_search_active(col.collection_id, [1.0] * 384)
    finally:
        resume.set()
        await asyncio.gather(*workers)
    await process_jobs()
    assert await storage.count_open_chunk_jobs(receipt.lineage_id, receipt.version) == 0
    assert not await storage.has_pending_embeddings(col.collection_id)
    chunks = await storage.get_version_chunks_with_embeddings(receipt.lineage_id, receipt.version)
    assert chunks and all(len(chunk.embedding or []) == 384 for chunk in chunks)
    hits = await storage.vector_search_active(col.collection_id, chunks[0].embedding)
    assert hits and all(chunk.lineage_id == receipt.lineage_id for chunk, _ in hits)
    toc_vectors = await storage.get_active_toc_vectors(col.collection_id)
    assert toc_vectors and any(len(node.anchor_embedding or []) == 384 for node in toc_vectors)

    entries = [("cache-key", "mock", 384, chunks[0].embedding)]
    await storage.put_cached_embeddings(entries)
    cached = await storage.get_cached_embeddings(["cache-key", "missing"])
    assert set(cached) == {"cache-key"}
    assert cached["cache-key"] == pytest.approx(chunks[0].embedding)


async def test_clear_collection_keeps_metadata_conversations_and_other_collections(service):
    storage = service.storage
    col = await service.ensure_collection("clear-target", description="Keep this collection")
    first = await service.upsert_text(
        collection_name=col.name, external_id="policy", text_content="# Policy\n\nActive term."
    )
    await service.upsert_text(
        collection_name=col.name,
        external_id="policy",
        text_content="# Policy\n\nFuture term.",
        valid_from=datetime.now(UTC) + timedelta(days=1),
    )
    await service.upsert_text(
        collection_name="unaffected", external_id="retained", text_content="Other content."
    )
    await storage.create_conversation(
        conversation_id="saved-chat", collection_name=col.name, title="Keep this chat"
    )
    await storage.add_blob_acl(
        blob_uri="blobs/shared.png",
        resource_kind="doc_chunk",
        resource_id=col.collection_id,
        tenant_id="default",
    )
    await storage.add_blob_acl(
        blob_uri="blobs/shared.png",
        resource_kind="chat_attachment",
        resource_id="saved-chat",
        tenant_id="default",
    )

    assert await service.clear_collection(col.collection_id) == 0

    kept = await storage.get_collection(col.name)
    assert kept is not None and kept.collection_id == col.collection_id
    assert kept.description == col.description
    assert await storage.list_lineages(col.collection_id, include_deleted=True) == []
    assert await storage.get_version(first.lineage_id, 1) is None
    assert await storage.get_version(first.lineage_id, 2) is None
    assert await storage.get_recent_commits(col.collection_id) == []
    assert await storage.get_conversation("saved-chat") is not None
    assert len(await service.list_documents("unaffected")) == 1
    assert [row["resource_kind"] for row in await storage.list_blob_acls("blobs/shared.png")] == [
        "chat_attachment"
    ]
    assert await service.clear_collection(col.collection_id) == 0


async def test_usage_events_preserve_counts_date_and_workspace(service):
    now = datetime.now(UTC) - timedelta(days=1)
    await service.storage.record_usage([
        {
            "event_id": uuid4().hex, "tenant_id": tenant, "user_id": user,
            "source": "search.embed", "provider": "mock", "model": "test",
            "prompt_tokens": tokens, "total_tokens": tokens, "estimated": estimated,
            "created_at": now.isoformat(),
        }
        for tenant, user, tokens, estimated in (
            ("team_a", "alice", 12, False),
            ("team_a", "alice", 8, True),
            ("team_a", "bob", 36, False),
            ("team_b", "alice", 73, False),
        )
    ])
    result = await service.usage_summary("team_a", days=7, user_id="alice")
    assert result["totals"] == {"prompt_tokens": 20, "output_tokens": 0, "total_tokens": 20, "events": 2}
    assert result["estimated_share"] == 0.5
    assert result["by_day"] == [{"day": now.date().isoformat(), "total_tokens": 20, "events": 2}]
