from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.storage.adapters import QdrantVectorAdapter, RedisEventBus, RustFSBlobStore

RUN_DOCKER = os.getenv("DELTARAG_RUN_DOCKER_TESTS", "").strip() == "1"
pytestmark = pytest.mark.skipif(
    not RUN_DOCKER,
    reason="Set DELTARAG_RUN_DOCKER_TESTS=1 to run live Docker stack integration tests.",
)


def _pg_dsn() -> str:
    return os.getenv(
        "DELTARAG_TEST_POSTGRES_DSN",
        "postgresql://deltarag:deltarag@127.0.0.1:15432/deltarag",
    )


def _redis_url() -> str:
    return os.getenv("DELTARAG_TEST_REDIS_URL", "redis://127.0.0.1:16379/0")


def _qdrant_url() -> str:
    return os.getenv("DELTARAG_TEST_QDRANT_URL", "http://127.0.0.1:16333")


def _s3_endpoint() -> str:
    return os.getenv("DELTARAG_TEST_S3_ENDPOINT", "http://127.0.0.1:19000")


@pytest.mark.asyncio
async def test_live_postgresql_paradedb_end_to_end(tmp_path: Path) -> None:
    suffix = uuid.uuid4().hex[:8]
    col_a = f"docker_pg_a_{suffix}"
    col_b = f"docker_pg_b_{suffix}"
    conv_a = f"conv_a_{suffix}"
    conv_b = f"conv_b_{suffix}"

    cfg = DeltaRAGConfig()
    cfg.storage.backend = "postgres"
    cfg.storage.postgres_dsn = _pg_dsn()
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.storage.vector_backend = "qdrant"
    cfg.storage.qdrant_url = _qdrant_url()
    cfg.storage.object_store_backend = "rustfs_s3"
    cfg.storage.s3_endpoint_url = _s3_endpoint()
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"

    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        # 1. Multi-tenant collections & physical tenant_id ownership
        ca = await svc.ensure_collection(col_a, description="PG A", tenant_id=f"tn_a_{suffix}")
        cb = await svc.ensure_collection(col_b, description="PG B", tenant_id=f"tn_b_{suffix}")
        assert ca.tenant_id == f"tn_a_{suffix}"
        assert cb.tenant_id == f"tn_b_{suffix}"

        # 2. Conversations with tenant_id + owner_user_id filtered before LIMIT
        await svc.storage.create_conversation(
            conversation_id=conv_a,
            collection_name=col_a,
            title="Tenant A Chat",
            tenant_id=f"tn_a_{suffix}",
            owner_user_id="usr_alice",
        )
        await svc.storage.create_conversation(
            conversation_id=conv_b,
            collection_name=col_b,
            title="Tenant B Chat",
            tenant_id=f"tn_b_{suffix}",
            owner_user_id="usr_bob",
        )
        list_a = await svc.storage.list_conversations(
            limit=20, tenant_id=f"tn_a_{suffix}", owner_user_id="usr_alice"
        )
        assert [c["conversation_id"] for c in list_a] == [conv_a]

        # 3. Delta v1 -> v2 incremental reuse & bi-temporal point-in-time audit
        t1 = datetime.now(UTC) - timedelta(hours=2)
        r1 = await svc.upsert_text(
            collection_name=col_a,
            external_id="policy.md",
            title="PG Policy",
            text_content=(
                "# Section 1\n\nUNCHANGED_CLAUSE_PG remains identical across versions.\n\n"
                "# Section 2\n\nLEGACY_LIMIT_30 applies in v1."
            ),
            valid_from=t1,
        )
        assert r1.version == 1

        t2 = datetime.now(UTC) - timedelta(hours=1)
        r2 = await svc.upsert_text(
            collection_name=col_a,
            external_id="policy.md",
            title="PG Policy",
            text_content=(
                "# Section 1\n\nUNCHANGED_CLAUSE_PG remains identical across versions.\n\n"
                "# Section 2\n\nAMENDED_LIMIT_90 applies in v2."
            ),
            valid_from=t2,
        )
        assert r2.version == 2
        assert r2.summary.reused >= 1

        latest_res = await svc.search(
            collection_name=col_a, query="AMENDED_LIMIT_90", latency_mode="fast"
        )
        assert any("AMENDED_LIMIT_90" in h.chunk.text_content for h in latest_res.hits)
        assert all("LEGACY_LIMIT_30" not in h.chunk.text_content for h in latest_res.hits)

        projection = svc.storage.qdrant
        assert projection is not None
        index = projection.name(ca.collection_id, ca.embedding_dim)
        assert index in projection.states
        points = await projection.adapter.scroll_ids(index)
        assert set(points) == set(projection.states[index].versions)
        uri, _, _ = await asyncio.to_thread(svc.cas.put_bytes, b"fixture-rustfs-roundtrip")
        assert await asyncio.to_thread(svc.cas.remote.read_bytes, uri) == b"fixture-rustfs-roundtrip"

        pit_res = await svc.search(
            collection_name=col_a,
            query="LEGACY_LIMIT_30",
            temporal_mode="point_in_time",
            at_time=t1 + timedelta(minutes=10),
            latency_mode="fast",
        )
        assert any("LEGACY_LIMIT_30" in h.chunk.text_content for h in pit_res.hits)

        # 4. Blob ACL round-trip
        test_blob = f"blobs/aa/bb/{suffix}.png"
        await svc.storage.add_blob_acl(
            blob_uri=test_blob,
            resource_kind="chat_attachment",
            resource_id=conv_a,
            tenant_id=f"tn_a_{suffix}",
            owner_user_id="usr_alice",
        )
        acls = await svc.storage.list_blob_acls(test_blob)
        assert any(a["resource_id"] == conv_a and a["tenant_id"] == f"tn_a_{suffix}" for a in acls)
        await svc.storage.delete_blob_acls_for_resource("chat_attachment", conv_a)
        assert await svc.storage.list_blob_acls(test_blob) == []

        # 5. Federated two-phase search_multi (1 embed + 1 rerank across 2 PG collections)
        await svc.upsert_text(
            collection_name=col_b,
            external_id="b.md",
            title="Doc B",
            text_content="# Federation\n\nPG_FEDERATED_SIGNAL in collection B.",
        )
        with (
            patch.object(svc.embedder, "embed_query", wraps=svc.embedder.embed_query) as spy_e,
            patch.object(svc.reranker, "rerank", wraps=svc.reranker.rerank) as spy_r,
        ):
            multi_hits, _, cols = await svc.search_multi(
                collection_names=[col_a, col_b],
                query="PG_FEDERATED_SIGNAL",
                latency_mode="accurate",
                top_k=5,
            )
            assert len(cols) == 2
            assert len(multi_hits) >= 1
            assert spy_e.await_count == 1
            assert spy_r.await_count == 1

        # 6. Persistent async embedding recovery across PostgreSQL restart (FOR UPDATE SKIP LOCKED)
        # Force a cache miss by patching the cache key so the recovery worker must call embed_items.
        with (
            patch(
                "deltarag.engine.diff_engine.compute_embed_cache_key",
                side_effect=lambda **kw: f"pg-miss-{suffix}-{kw['input_hash'][:12]}",
            ),
            patch.object(
                svc.embedder, "embed_items", side_effect=RuntimeError("pg docker outage")
            ) as fail,
        ):
            await svc.upsert_text(
                collection_name=col_a,
                external_id="pg_recover.md",
                title="PG Recover",
                text_content="# Recovery\n\nPG_ASYNC_RECOVERY_TOKEN survives restart.",
                async_embed=True,
            )
            await asyncio.gather(*svc.diff_engine._bg_tasks)
        assert fail.await_count == 1
    finally:
        await svc.stop()

    # Restart fresh service against same PostgreSQL -> must recover to READY automatically
    svc2 = DeltaRAGService(cfg)
    await svc2.start()
    try:
        deadline = time.monotonic() + 3.0
        recovered = False
        while time.monotonic() < deadline:
            ln = await svc2.get_document_by_external_id(col_a, "pg_recover.md")
            if ln:
                stored = await svc2.storage.get_active_chunks_for_lineage(ln.lineage_id)
                if any(
                    "PG_ASYNC_RECOVERY_TOKEN" in c.text_content
                    and c.embed_status == "READY"
                    and c.embedding is not None
                    for c in stored
                ):
                    recovered = True
                    break
            await asyncio.sleep(0.1)
        assert recovered, "PostgreSQL persistent async embedding job did not recover after restart"
    finally:
        await svc2.storage.delete_conversation(conv_a)
        await svc2.storage.delete_conversation(conv_b)
        await svc2.delete_collection(col_a)
        await svc2.delete_collection(col_b)
        await svc2.stop()


@pytest.mark.asyncio
async def test_live_redis_event_bus() -> None:
    bus = RedisEventBus(_redis_url(), prefix=f"deltarag_test:{uuid.uuid4().hex[:6]}:")
    try:
        ok, detail = await bus.ping()
        assert ok is True, f"Redis ping failed: {detail}"

        sid = f"stream_{uuid.uuid4().hex[:8]}"
        bus.begin_stream(sid)
        await bus.publish_event(sid, {"type": "thinking", "delta": "step 1"})
        await bus.publish_event(sid, {"type": "content", "delta": "hello redis"})
        await bus.finish_stream(sid)

        replayed = [ev async for ev in bus.subscribe(sid)]
        assert len(replayed) == 2
        assert replayed[1]["delta"] == "hello redis"

        persisted = await bus.read_redis_events(sid)
        assert len(persisted) == 2
        assert persisted[0]["delta"] == "step 1"
        assert persisted[1]["delta"] == "hello redis"

        # Clean up test key
        client = await bus._client()
        await client.delete(f"{bus.prefix}stream:{sid}")
    finally:
        await bus.close()


@pytest.mark.asyncio
async def test_live_qdrant_vector_adapter() -> None:
    suffix = uuid.uuid4().hex[:8]
    qdrant = QdrantVectorAdapter(
        url=_qdrant_url(),
        collection_prefix=f"deltarag_test_{suffix}_",
    )
    ok, detail = await qdrant.ping()
    assert ok is True, f"Qdrant ping failed: {detail}"

    col_name = "kb"
    await qdrant.ensure_collection(col_name, dimensions=4)
    p1 = str(uuid.uuid4())
    p2 = str(uuid.uuid4())
    await qdrant.upsert_points(
        col_name,
        [
            {
                "id": p1,
                "vector": [1.0, 0.0, 0.0, 0.0],
                "payload": {"tenant_id": "tenant_a", "modality": "text", "version": 2},
            },
            {
                "id": p2,
                "vector": [0.95, 0.05, 0.0, 0.0],
                "payload": {"tenant_id": "tenant_b", "modality": "text", "version": 1},
            },
        ],
    )

    # Tenant-filtered search MUST only return tenant_a's point
    hits = await qdrant.search_points(
        col_name,
        [1.0, 0.0, 0.0, 0.0],
        top_k=5,
        filters={"tenant_id": "tenant_a", "version": {"gte": 2}},
    )
    assert len(hits) == 1
    assert hits[0][0] == p1
    assert hits[0][1] > 0.99

    await qdrant.delete_points(col_name, [p1, p2])
    # Drop temporary test collection via HTTP DELETE
    import httpx

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(f"{qdrant.url}/collections/{qdrant._col(col_name)}")
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_live_rustfs_s3_blob_store() -> None:
    bucket = f"deltarag-test-{uuid.uuid4().hex[:8]}"
    store = RustFSBlobStore(
        endpoint_url=_s3_endpoint(),
        bucket=bucket,
        access_key=os.getenv("RUSTFS_ACCESS_KEY", "deltarag"),
        secret_key=os.getenv("RUSTFS_SECRET_KEY", "deltaragsecret"),
    )
    ok, detail = await store.ping()
    assert ok is True, f"RustFS ping failed: {detail}"

    store.ensure_bucket()
    payload = b"\x89PNG\r\n\x1a\nrustfs-live-docker-check-bytes"
    uri, sha, size = store.put_bytes(payload, ext=".png")
    assert size == len(payload)
    assert sha in uri

    fetched = store.read_bytes(uri)
    assert fetched == payload

    deleted = store.delete_blob(uri)
    assert deleted is True
    assert store.read_bytes(uri) is None
