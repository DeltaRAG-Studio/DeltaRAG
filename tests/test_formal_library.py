"""Formal admission precedes the interval diff, even for existing document IDs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import httpx
import pytest
import test_storage_contract
from test_usage_api_interop import _make_service, _register_admin

from deltarag.interfaces.api import create_app
from deltarag.models import ParsedUnit
from deltarag.parsers.base import ParseResult

service = test_storage_contract.service
CUTOVER = datetime.fromisoformat("2026-01-01T00:00:00+08:00")
OLD = datetime.fromisoformat("2017-05-01T00:00:00+08:00")


async def test_formal_timeline_survives_rejected_edits(service):
    col = await service.ensure_collection("standards", formal_only=True)
    assert (await service.get_collection(col.name)).formal_only
    assert col in await service.list_collections()
    doc = {"collection_name": col.name, "external_id": "hj212"}
    for date, edition in [(OLD, "2017"), (CUTOVER, "2025")]:
        receipt = await service.upsert_text(
            **doc, text_content=f"HJ 212-{edition} transmission protocol",
            valid_from=date, publication_status="published",
        )
    lineage = receipt.lineage_id
    storage = service.storage
    versions = await storage.list_versions(lineage)
    assert len(versions) == 2
    assert all(v.diff_summary.publication_status == "published" for v in versions)
    facts = await storage.get_live_facts_for_lineage(lineage)
    for status, date, title, reason in [
        (None, OLD, "HJ 212", "publication_status"),
        ("unconfirmed", OLD, "HJ 212", "publication_status"),
        ("draft", OLD, "HJ 212", "draft"),
        ("published", None, "HJ 212", "valid_from"),
        ("published", OLD, "HJ 212（征求意见稿）", "draft"),
        ("published", OLD, "HJ Draft Edition", "draft"),
    ]:
        with pytest.raises(ValueError, match=reason):
            await service.upsert_text(
                **doc, title=title, text_content="replacement",
                publication_status=status, valid_from=date,
            )
    with pytest.raises(ValueError, match="cover"):
        await service.upsert_parsed(
            **doc, title="HJ 212", publication_status="published", valid_from=OLD,
            parsed=ParseResult(units=[
                ParsedUnit(modality="text", page_num=1, text_content=part)
                for part in ["HJ 212", "征 求", "意 见 稿"]
            ]),
        )
    assert await storage.list_versions(lineage) == versions
    assert await storage.get_live_facts_for_lineage(lineage) == facts
    for delta, edition in [(-1, 1), (0, 2), (1, 2)]:
        result = await service.search(
            collection_name=col.name, query="transmission protocol", temporal_mode="point_in_time",
            at_time=CUTOVER + timedelta(seconds=delta), latency_mode="fast",
        )
        assert {hit.chunk.version for hit in result.hits} == {edition}


async def test_regular_collection_keeps_draft_and_commit_time_default(service):
    col = await service.ensure_collection("notes")
    receipt = await service.upsert_text(
        collection_name=col.name, external_id="draft", title="征求意见稿", text_content="草案",
    )
    assert receipt.valid_from == receipt.committed_at
    with pytest.raises(ValueError, match="regular collection"):
        await service.ensure_collection(col.name, formal_only=True)
    assert not (await service.get_collection(col.name)).formal_only


async def test_formal_http_and_queued_writes(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        transport = httpx.ASGITransport(app=create_app(svc))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)
            base = "/api/v1/collections"
            created = await client.post(base, json={"name": "formal", "formal_only": True})
            assert created.status_code == 200 and created.json()["formal_only"]
            docs = f"{base}/formal/documents"
            body = {"external_id": "hj212", "title": "HJ 212", "valid_from": CUTOVER.isoformat()}
            rejected = await client.post(f"{docs}/upsert-text", json={**body, "content": "unknown"})
            assert rejected.status_code == 400 and "publication_status" in rejected.text
            body["publication_status"] = "published"
            first = await client.post(f"{docs}/upsert-text", json={**body, "content": "HJ 212"})
            assert first.status_code == 200 and first.json()["version"] == 1
            for route in ("upsert-file", "upsert-file-async"):
                response = await client.post(
                    f"{docs}/{route}", data=body, files={"file": ("draft.txt", b"unreleased")},
                )
                assert response.status_code == 400 and "draft" in response.text
            assert not await svc.list_ingest_jobs("formal", 10)
            for content, expected in [("征求意见稿", "FAILED"), ("HJ 212 updated", "READY")]:
                accepted = await client.post(
                    f"{docs}/upsert-file-async", data={**body, "async_embed": "false"},
                    files={"file": ("policy.txt", content.encode())},
                )
                assert accepted.status_code == 202, accepted.text
                async with asyncio.timeout(12):
                    while True:
                        job = await svc.get_ingest_job("formal", accepted.json()["job_id"])
                        if job.status in {"FAILED", "READY"}:
                            break
                        await asyncio.sleep(0.02)
                assert job.publication_status == "published"
                assert job.status == expected, job.error_message
                if expected == "FAILED":
                    assert "cover" in job.error_message
                else:
                    assert job.version == 2
    finally:
        await svc.stop()
