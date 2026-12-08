from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine import chat_engine, ingest_jobs
from deltarag.interfaces import ingest_limit
from deltarag.interfaces.api import create_app
from deltarag.models import ConcurrencyConflictError


def _client(service) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(service)), base_url="http://studio.test")


def test_windows_upload_persists_without_opening_the_parent_directory(tmp_path, monkeypatch):
    def open_file(path, *args):
        assert path.is_file() or path.suffix == ".partial"
        return os.open(path, *args)

    windows = SimpleNamespace(
        name="nt", open=open_file, fdopen=os.fdopen, fsync=os.fsync,
        O_CREAT=os.O_CREAT, O_EXCL=os.O_EXCL, O_WRONLY=os.O_WRONLY,
    )
    monkeypatch.setattr(ingest_jobs, "os", windows)
    payload = tmp_path / "uploads" / "document.txt"
    ingest_jobs._persist_upload(payload, io.BytesIO(b"Kept until the ingest job is committed."))
    assert payload.read_bytes() == b"Kept until the ingest job is committed."
    assert list(payload.parent.iterdir()) == [payload]


@pytest.mark.asyncio
async def test_same_conversation_rejects_second_turn_until_the_first_finishes(tmp_path, monkeypatch):
    started = asyncio.Event()
    finish = asyncio.Event()

    async def held_turn(*args, **kwargs):
        started.set()
        await finish.wait()
        yield {"type": "done"}

    monkeypatch.setattr(chat_engine, "stream_chat_turn", held_turn)
    service = _make_service(tmp_path)
    await service.start()
    try:
        async with _client(service) as client:
            await _register_admin(client)
            path = "/api/v1/chat/conversations/concurrent/stream"
            first = asyncio.create_task(client.post(path, data={"message": "First"}))
            try:
                await asyncio.wait_for(started.wait(), 3)
                second = await client.post(path, data={"message": "Second"})
                assert second.status_code == 409, second.text
            finally:
                finish.set()
                assert (await first).status_code == 200
            assert (await client.post(path, data={"message": "After completion"})).status_code == 200
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_json_ingest_bounds_chunked_bodies_and_reports_write_conflicts(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_limit, "MAX_DOCUMENT_JSON_BYTES", 512)
    service = _make_service(tmp_path)
    await service.start()
    try:
        async with _client(service) as client:
            await _register_admin(client)
            path = "/api/v1/collections/default/documents/upsert-text"
            assert (await client.post(path, content=b"a" * 513)).status_code == 413

            async def chunked():
                yield b'{"content":"' + b"a" * 250
                yield b"b" * 250
                yield b"c" * 250 + b'"}'

            streamed = await client.post(path, content=chunked(), headers={"Content-Type": "application/json"})
            assert streamed.status_code == 413, streamed.text

            async def conflicted(**_kwargs):
                raise ConcurrencyConflictError("Concurrent revision")

            monkeypatch.setattr(service, "upsert_text", conflicted)
            rejected = await client.post(path, json={"content": "Valid document", "external_id": "guide"})
            assert rejected.status_code == 409, rejected.text
            assert rejected.headers["Retry-After"] == "1"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_parallel_revisions_leave_only_the_current_document_visible(tmp_path):
    service = _make_service(tmp_path)
    await service.start()
    try:
        async with _client(service) as client:
            await _register_admin(client)
            path = "/api/v1/collections/default/documents/upsert-text"
            documents = [f"# Maintenance bulletin\n\nRevision token {index}." for index in range(12)]
            requests = [client.post(path, json={"content": content, "external_id": "bulletin.md"}) for content in documents]
            responses = await asyncio.gather(*requests)
            assert all(response.is_success for response in responses)
            receipts = {response.json()["version"]: index for index, response in enumerate(responses)}
            assert set(receipts) == set(range(1, len(documents) + 1))
            doc = await service.get_document_by_external_id("default", "bulletin.md")
            assert doc is not None and doc.current_version == len(documents)
            active = await service.storage.get_active_chunks_for_lineage(doc.lineage_id)
            assert len(active) == 1 and active[0].version == doc.current_version
            assert f"Revision token {receipts[doc.current_version]}." in active[0].text_content
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_im_channels_verify_webhooks_and_reject_other_workspaces(tmp_path, monkeypatch):
    from deltarag.interfaces.routers import im

    sent = []

    async def send(_token, chat_id, reply):
        sent.append((chat_id, reply))

    monkeypatch.setattr(im, "telegram_send", send)
    service = _make_service(tmp_path)
    await service.start()
    try:
        async with _client(service) as owner, _client(service) as outsider, _client(service) as anon:
            await _register_admin(owner)
            signed_up = await outsider.post("/api/v1/auth/register", json={
                "email": "second@example.test", "username": "Second", "password": "password123",
            })
            assert signed_up.is_success, signed_up.text
            path = "/api/v1/im/channels"
            body = {
                "platform": "telegram", "name": "Knowledge base", "collection_name": "default",
                "credentials": {"bot_token": "test-bot", "secret_token": "test-callback"},
            }
            assert (await outsider.post(path, json=body)).status_code == 403
            registered = await owner.post(path, json=body)
            assert registered.is_success, registered.text
            callback = registered.json()["callback_url"]
            assert callback.startswith("http://studio.test/")
            listed = await owner.get(path)
            assert listed.is_success and listed.json()[0]["callback_url"] == callback
            update = {"message": {"chat": {"id": 42}, "text": "A knowledge base question"}}
            assert (await anon.post(callback, json=update)).status_code == 403
            assert not sent
            verified = await anon.post(callback, json=update, headers={
                "X-Telegram-Bot-Api-Secret-Token": "test-callback",
            })
            assert verified.is_success and sent[0][0] == 42

            feishu = await owner.post(path, json={
                "platform": "feishu", "credentials": {"verification_token": "verify-feishu"},
            })
            endpoint = feishu.json()["callback_url"]
            challenge = {"type": "url_verification", "challenge": "nonce"}
            assert (await anon.post(endpoint, json=challenge)).status_code == 403
            signed = await anon.post(endpoint, json={**challenge, "token": "verify-feishu"})
            assert signed.json() == {"challenge": "nonce"}
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_platform_admin_can_reclaim_sqlite_space(tmp_path):
    service = _make_service(tmp_path)
    await service.start()
    try:
        async with _client(service) as admin, _client(service) as member:
            await _register_admin(admin)
            created = await member.post("/api/v1/auth/register", json={
                "email": "member@example.test", "username": "Member", "password": "password123",
            })
            assert created.is_success, created.text
            collection = (await member.get("/api/v1/collections")).json()[0]["name"]
            denied = await member.post(f"/api/v1/collections/{collection}/compact?reclaim_space=true")
            assert denied.status_code == 403, denied.text

            conn = service.storage.conn
            await conn.execute("CREATE TABLE temp_payload (payload BLOB)")
            await conn.execute("INSERT INTO temp_payload VALUES (zeroblob(1048576))")
            await conn.commit()
            async with conn.execute("PRAGMA wal_checkpoint(TRUNCATE)") as checkpoint:
                await checkpoint.fetchone()
            file = Path(service.cfg.storage.sqlite_path)
            before = file.stat().st_size
            await conn.execute("DROP TABLE temp_payload")
            await conn.commit()
            compacted = await admin.post("/api/v1/collections/default/compact?reclaim_space=true")
            assert compacted.is_success, compacted.text
            assert "VACUUM" in compacted.json()["action"]
            assert file.stat().st_size < before
    finally:
        await service.stop()
