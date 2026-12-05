from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import httpx
import pytest

from deltarag.config import DeltaRAGConfig, StorageConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.storage.adapters import QdrantVectorAdapter


@pytest.mark.asyncio
async def test_unicode_collection_crud_and_validation(tmp_path: Path):
    cfg = DeltaRAGConfig(
        storage=StorageConfig(
            backend="sqlite",
            sqlite_path=str(tmp_path / "unicode_cols.db"),
            cas_dir=str(tmp_path / "blobs"),
        )
    )
    svc = DeltaRAGService(cfg)
    await svc.start()
    app = create_app(service=svc)

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for valid_name in ("Python教材", "2026 Q1 财报"):
                res = await client.post(
                    "/api/v1/collections",
                    json={"name": f"  {valid_name}  ", "description": "Unicode KB"},
                )
                assert res.status_code == 200, res.text
                body = res.json()
                assert body["name"] == valid_name

                encoded = quote(valid_name, safe="")
                upsert = await client.post(
                    f"/api/v1/collections/{encoded}/documents/upsert-text",
                    json={
                        "external_id": "chapter1.md",
                        "title": "第一章 Python 基础",
                        "content": "# 第一章\nPython 列表与字典教程。",
                        "source_format": "md",
                    },
                )
                assert upsert.status_code == 200, upsert.text

                docs = await client.get(f"/api/v1/collections/{encoded}/documents")
                assert docs.status_code == 200
                assert len(docs.json()) == 1

                deleted = await client.delete(f"/api/v1/collections/{encoded}")
                assert deleted.status_code == 200

            for bad_name in (123, "", "   ", ".", "..", "a/b", "a\\b", "foo?bar", "foo#bar", "foo%20bar"):
                res = await client.post("/api/v1/collections", json={"name": bad_name})
                assert res.status_code == 422, f"Expected 422 for {bad_name!r}, got {res.status_code}"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_update_collection_renames_profile_and_conversations(tmp_path: Path):
    cfg = DeltaRAGConfig(
        storage=StorageConfig(
            backend="sqlite",
            sqlite_path=str(tmp_path / "rename.db"),
            cas_dir=str(tmp_path / "blobs"),
        )
    )
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.ensure_collection("notes", description="old notes")
        await svc.storage.create_conversation(
            conversation_id="conv-1",
            collection_name="notes",
            title="First chat",
        )
        updated = await svc.update_collection("notes", new_name="notes-v2", description="rewritten")
        assert updated.name == "notes-v2"
        assert updated.description == "rewritten"
        assert await svc.get_collection("notes") is None
        conversations = await svc.storage.list_conversations()
        assert conversations[0]["collection_name"] == "notes-v2"

        app = create_app(service=svc)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            blocked = await client.patch(
                "/api/v1/collections/default",
                json={"name": "renamed-default"},
            )
            assert blocked.status_code == 400
            kept = await client.patch(
                "/api/v1/collections/notes-v2",
                json={"description": "only the blurb"},
            )
            assert kept.status_code == 200, kept.text
            assert kept.json()["name"] == "notes-v2"
            assert kept.json()["description"] == "only the blurb"
    finally:
        await svc.stop()


def test_qdrant_collection_name_sanitization():
    adapter = QdrantVectorAdapter(url="http://127.0.0.1:6333", collection_prefix="deltarag_")
    assert adapter._col("default") == "deltarag_default"
    assert adapter._col("api-docs_v2.1") == "deltarag_api-docs_v2.1"

    zh_col = adapter._col("Python教材")
    assert zh_col.startswith("deltarag_Python_")
    assert zh_col.isascii()
    assert zh_col != adapter._col("Python参考")
