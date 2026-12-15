"""Same-document writes share a database lease across storage connections."""

from __future__ import annotations

import asyncio
from pathlib import Path

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.providers.base import BaseEmbedder, ModalInput
from deltarag.providers.mock import MockMultimodalEmbedder
from deltarag.storage.sqlite import SqliteStorage


def _service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "shared.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return DeltaRAGService(cfg)


class _GatedEmbedder(BaseEmbedder):
    def __init__(self) -> None:
        inner = MockMultimodalEmbedder(1024)
        self.inner = inner
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.dimensions = inner.dimensions
        self.supports_vision = inner.supports_vision
        self.armed = False
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if self.armed:
            self.started.set()
            await self.release.wait()
        return await self.inner.embed_items(items)

    async def embed_query(self, item: ModalInput) -> list[float]:
        return await self.inner.embed_query(item)


async def test_lease_excludes_other_connections_until_release_or_expiry(tmp_path: Path):
    database = tmp_path / "leases.db"
    first = SqliteStorage(database)
    second = SqliteStorage(database)
    await first.init()
    await second.init()
    try:
        collection = await first.create_collection("default", "mock", "mock", 8)
        document = "policy/retention.md"
        token = await first.claim_document_write(collection.collection_id, document, 60)
        assert token
        assert await second.claim_document_write(collection.collection_id, document, 60) is None
        assert (
            await second.renew_document_write(
                collection.collection_id,
                document,
                "not-the-holder",
                60,
            )
            is False
        )
        assert (
            await first.renew_document_write(collection.collection_id, document, token, 60) is True
        )
        await first.release_document_write(collection.collection_id, document, "someone-else")
        assert await second.claim_document_write(collection.collection_id, document, 60) is None
        await first.release_document_write(collection.collection_id, document, token)
        expired = await second.claim_document_write(collection.collection_id, document, -1)
        assert expired
        stolen = await first.claim_document_write(collection.collection_id, document, 60)
        assert stolen and stolen != expired
        await first.release_document_write(collection.collection_id, document, stolen)
    finally:
        await first.close()
        await second.close()


async def test_upsert_holds_the_lease_for_another_connection(tmp_path: Path):
    holder = _service(tmp_path)
    other = _service(tmp_path)
    await holder.start()
    await other.start()
    gate = _GatedEmbedder()
    holder.embedder = gate
    holder.diff_engine.embedder = gate
    try:
        await holder.upsert_text(
            collection_name="default",
            external_id="shared/doc.md",
            title="Shared",
            text_content="# Intro\nFirst edition.",
        )
        gate.armed = True
        writing = asyncio.create_task(
            holder.upsert_text(
                collection_name="default",
                external_id="shared/doc.md",
                title="Shared",
                text_content="# Intro\nSecond edition from the lease holder.",
            )
        )
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        collection = await holder.storage.get_collection("default")
        assert collection is not None
        assert (
            await other.storage.claim_document_write(collection.collection_id, "shared/doc.md", 60)
            is None
        )
        gate.release.set()
        receipt = await asyncio.wait_for(writing, timeout=5)
        assert receipt.version == 2
        token = await other.storage.claim_document_write(
            collection.collection_id, "shared/doc.md", 60
        )
        assert token
        await other.storage.release_document_write(collection.collection_id, "shared/doc.md", token)
    finally:
        gate.release.set()
        await holder.stop()
        await other.stop()


async def test_two_services_serialize_versions_of_one_document(tmp_path: Path):
    first = _service(tmp_path)
    second = _service(tmp_path)
    await first.start()
    await second.start()
    try:
        await first.upsert_text(
            collection_name="default",
            external_id="shared/doc.md",
            title="Shared",
            text_content="# Intro\nInitial version.",
        )
        left, right = await asyncio.wait_for(
            asyncio.gather(
                first.upsert_text(
                    collection_name="default",
                    external_id="shared/doc.md",
                    title="Shared",
                    text_content="# Intro\nWriter A.",
                ),
                second.upsert_text(
                    collection_name="default",
                    external_id="shared/doc.md",
                    title="Shared",
                    text_content="# Intro\nWriter B.",
                ),
            ),
            timeout=15,
        )
        assert {left.version, right.version} == {2, 3}
        lineage = await first.get_document_by_external_id("default", "shared/doc.md")
        assert lineage is not None and lineage.current_version == 3
        active = await first.storage.get_active_chunks_for_lineage(lineage.lineage_id)
        assert len(active) == 1 and active[0].version == 3
    finally:
        await first.stop()
        await second.stop()


async def test_failed_renewal_releases_the_lease_and_retries(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("deltarag.engine.diff_engine.DOCUMENT_LEASE_SECONDS", 0.15)
    holder = _service(tmp_path)
    other = _service(tmp_path)
    await holder.start()
    await other.start()
    gate = _GatedEmbedder()
    holder.embedder = gate
    holder.diff_engine.embedder = gate
    original = holder.storage.renew_document_write
    failed = False

    async def fail_once(collection_id, external_id, token, lease_seconds):
        nonlocal failed
        if gate.started.is_set() and not failed:
            failed = True
            raise RuntimeError("renewal connection dropped")
        return await original(collection_id, external_id, token, lease_seconds)

    monkeypatch.setattr(holder.storage, "renew_document_write", fail_once)
    try:
        await holder.upsert_text(
            collection_name="default",
            external_id="shared/doc.md",
            title="Shared",
            text_content="# Intro\nFirst edition.",
        )
        gate.armed = True
        writing = asyncio.create_task(
            holder.upsert_text(
                collection_name="default",
                external_id="shared/doc.md",
                title="Shared",
                text_content="# Intro\nRetried after the renewal failed.",
            )
        )
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        await asyncio.sleep(0.2)
        gate.release.set()
        receipt = await asyncio.wait_for(writing, timeout=5)
        assert receipt.version == 2
        assert failed
        collection = await holder.storage.get_collection("default")
        assert collection is not None
        token = await other.storage.claim_document_write(
            collection.collection_id, "shared/doc.md", 60
        )
        assert token
        await other.storage.release_document_write(collection.collection_id, "shared/doc.md", token)
    finally:
        gate.release.set()
        await holder.stop()
        await other.stop()
