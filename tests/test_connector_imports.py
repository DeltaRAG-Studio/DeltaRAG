"""Connector import boundaries, revision dedupe, replay, and missing files."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import connector_import_test_support
import pytest
from connector_import_test_support import (
    _FIXTURES,
    LIBRARY,
    PASSWORD,
    RESOURCE,
    MemoryReader,
    _blank_job,
    _drain,
    _import,
    _register,
    _service,
    _wait_job,
)

from deltarag.connectors.importing.catalog import ConnectorNode, ConnectorPage
from deltarag.connectors.importing.ids import connector_external_id
from deltarag.connectors.importing.jobs import create_import
from deltarag.connectors.importing.runner import ConnectorImportRunner
from deltarag.connectors.importing.store import get_record, job_key, put_job
from deltarag.connectors.importing.walk import take_slice
from deltarag.storage.tenant_context import tenant_scope

memory_connector_resolver = connector_import_test_support.memory_connector_resolver
studio = connector_import_test_support.studio


def test_external_id_is_scoped_to_collection_resource_and_remote() -> None:
    first = connector_external_id("col-a", "res_library", "file_1")
    assert first == connector_external_id("col-a", "res_library", "file_1")
    assert first.startswith("cx.")
    assert first != connector_external_id("col-b", "res_library", "file_1")
    assert first != connector_external_id("col-a", "res_other", "file_1")
    assert "file_1" not in first


@pytest.mark.asyncio
async def test_walk_bounds_pagination_dedupe_and_unchanged() -> None:
    reader = MemoryReader()
    for index in range(201):
        reader.add_file(f"n{index}", f"n{index}.txt", "r", b"x", folder="wide")
    reader.add_file("n0", "duplicate.txt", "r", b"x", folder="wide")
    wide = _blank_job("wide")
    await _drain(reader, wide)
    assert wide["counts"]["discovered"] == 200
    assert wide["counts"]["skipped_budget"] == 1
    assert reader.lists > 1

    chain = MemoryReader()
    cursor = "f0"
    chain.folders[cursor] = []
    for depth in range(1, 7):
        child = f"f{depth}"
        chain.folders[cursor] = [ConnectorNode(remote_id=child, name=child, kind="folder", revision="")]
        chain.folders[child] = []
        cursor = child
    chain.add_file("kept", "kept.txt", "r", b"kept", folder="f5")
    chain.add_file("too-deep", "deep.txt", "r", b"deep", folder="f6")
    nested = _blank_job("f0")
    found: list[str] = []
    for _ in range(40):
        found.extend(item["remote_id"] for item in await take_slice(chain, nested))
        if not nested["queue"]:
            break
    assert "kept" in found
    assert "too-deep" not in found
    assert nested["counts"]["skipped_budget"] >= 1

    same = MemoryReader()
    same.add_file("stable", "stable.txt", "etag-1", b"same", folder="box")
    unchanged = _blank_job("box", {"stable": "etag-1"})
    await _drain(same, unchanged)
    assert unchanged["counts"]["unchanged"] == 1
    assert unchanged["counts"]["discovered"] == 0


def test_team_private_and_workspace_boundaries(studio) -> None:
    client = studio["client"]
    denied = client.post(f"/api/v1/collections/{LIBRARY}/connector-imports", json={
        "resource_id": RESOURCE, "acknowledge_reader_access": False,
        "selections": [{"remote_id": "file_1", "kind": "file"}],
    })
    assert denied.status_code == 400
    assert "acknowledge_reader_access" in denied.text

    client.post("/api/v1/auth/login", json={"email": "viewer@example.test", "password": PASSWORD})
    assert _import(client, [{"remote_id": "file_1", "kind": "file"}])["status"] == 403
    client.post("/api/v1/auth/login", json={"email": "outsider@example.test", "password": PASSWORD})
    scoped = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert scoped["status"] == 404
    assert scoped["body"]["detail"] == "Connector resource not found."

    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    accepted = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert accepted["status"] == 202, accepted["body"]
    assert accepted["body"]["issuer_label"] == "Fixture Cloud"
    assert "evil.test" not in accepted["body"].__repr__() and "t=secret" not in str(accepted["body"])
    finished = _wait_job(client, accepted["body"]["job_id"])
    assert finished["status"] == "completed", finished
    assert finished["summary"]["queued"] == 1
    deadline = time.time() + 12
    documents = []
    while time.time() < deadline:
        documents = client.get(f"/api/v1/collections/{LIBRARY}/documents").json()
        if documents:
            break
        time.sleep(0.05)
    assert documents[0]["external_id"] == connector_external_id(studio["collection_id"], RESOURCE, "file_1")
    assert documents[0]["source"] == {"kind": "connector", "provider_id": "fixture", "issuer_label": "Fixture Cloud"}
    assert documents[0]["title"] == "Quarterly Update"
    assert "evil.test" not in str(documents[0])

    admin_headers = {"Authorization": f"Bearer {studio['admin']['token']}"}
    locked = client.put(
        f"/api/v1/collections/{LIBRARY}/access",
        headers=admin_headers,
        json={"mode": "custom", "grants": {studio["admin"]["user"]["user_id"]: "write"}},
    )
    assert locked.status_code == 200, locked.text
    assert _import(client, [{"remote_id": "file_1", "kind": "file"}])["status"] == 403
    other = client.post("/api/v1/tenants", headers=admin_headers, json={"name": "Other Workspace"})
    assert other.status_code == 200, other.text
    moved = client.patch(
        f"/api/v1/admin/users/{studio['member']['user_id']}",
        headers=admin_headers,
        json={"tenant_ids": ["default", other.json()["tenant_id"]]},
    )
    assert moved.status_code == 200, moved.text
    switched = client.post("/api/v1/auth/switch-tenant", json={"tenant_id": other.json()["tenant_id"]})
    assert switched.status_code == 200, switched.text
    assert _import(client, [{"remote_id": "file_1", "kind": "file"}])["status"] == 403


def test_revision_dedupe_pause_and_secret_errors(studio) -> None:
    client, reader = studio["client"], studio["reader"]
    reader.folders["folder_1"] = []
    reader.add_file("a", "a.txt", "v1", b"alpha", folder="folder_1")
    reader.add_file("b", "b.txt", "v1", b"beta", folder="folder_1")
    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    accepted = _import(client, [{"remote_id": "folder_1", "kind": "folder"}], watch=True, poll_interval_seconds=30)
    assert accepted["status"] == 202, accepted["body"]
    finished = _wait_job(client, accepted["body"]["job_id"])
    assert finished["summary"]["queued"] == 2, finished
    assert reader.reads == 2
    watch_id = accepted["body"]["watch_id"]
    paused = client.post(
        f"/api/v1/collections/{LIBRARY}/connector-imports/watchers/{watch_id}",
        json={"action": "pause"},
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    client.post("/api/v1/auth/login", json={"email": "outsider@example.test", "password": PASSWORD})
    assert client.post(
        f"/api/v1/collections/{LIBRARY}/connector-imports/watchers/{watch_id}",
        json={"action": "resume"},
    ).status_code == 403
    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    time.sleep(0.3)
    assert reader.reads == 2
    reader.files["b"]["revision"] = "v2"
    reader.folders["folder_1"] = [
        ConnectorNode(remote_id="a", name="a.txt", kind="file", revision="v1", size_bytes=5),
        ConnectorNode(remote_id="b", name="b.txt", kind="file", revision="v2", size_bytes=4),
        ConnectorNode(remote_id="c", name="c.txt", kind="file", revision="v1", size_bytes=3),
    ]
    reader.files["c"] = {"name": "c.txt", "revision": "v1", "content": b"gamma"}
    resumed = client.post(
        f"/api/v1/collections/{LIBRARY}/connector-imports/watchers/{watch_id}",
        json={"action": "resume"},
    )
    assert resumed.status_code == 200, resumed.text
    deadline = time.time() + 8
    snapshot = None
    while time.time() < deadline:
        jobs = client.get(f"/api/v1/collections/{LIBRARY}/connector-imports").json()["jobs"]
        snapshot = next((job for job in jobs if job["trigger"] == "watch" and job["status"] == "completed"), None)
        if snapshot and reader.reads >= 4:
            break
        time.sleep(0.05)
    assert snapshot is not None, "watcher did not snapshot"
    assert snapshot["summary"]["unchanged"] >= 1
    assert snapshot["summary"]["queued"] >= 1
    assert reader.reads == 4
    removed = client.delete(f"/api/v1/collections/{LIBRARY}/connector-imports/watchers/{watch_id}")
    assert removed.status_code == 200, removed.text
    assert client.get(f"/api/v1/collections/{LIBRARY}/connector-imports/watchers").json()["watchers"] == []

    reader.fail_message = "https://files.example/token=abc"
    failed = _import(client, [{"remote_id": "folder_1", "kind": "folder"}])
    body = _wait_job(client, failed["body"]["job_id"])
    assert body["status"] == "failed"
    assert "token=abc" not in str(body)
    assert body["failures"][0]["error"] == "The connector could not be read. Retry later."


def test_missing_file_does_not_delete_the_local_document(studio) -> None:
    client, reader = studio["client"], studio["reader"]
    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    accepted = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert _wait_job(client, accepted["body"]["job_id"])["status"] == "completed"
    deadline = time.time() + 12
    while time.time() < deadline and not client.get(f"/api/v1/collections/{LIBRARY}/documents").json():
        time.sleep(0.05)
    reader.missing.add("file_1")
    again = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    body = _wait_job(client, again["body"]["job_id"])
    assert body["status"] == "failed"
    assert body["failures"][0]["code"] == "missing"
    assert body["failures"][0]["error"] == "The remote item is no longer available."
    assert len(client.get(f"/api/v1/collections/{LIBRARY}/documents").json()) == 1


def test_ban_and_workspace_closure_stop_before_ingest(studio) -> None:
    client, reader = studio["client"], studio["reader"]
    reader.block_reads = True
    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    accepted = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert accepted["status"] == 202, accepted["body"]
    assert reader.entered.wait(3)
    banned = client.post(
        f"/api/v1/auth/moderation/users/{studio['member']['user_id']}",
        headers={"Authorization": f"Bearer {studio['admin']['token']}"},
        json={"status": "banned", "reason": "policy"},
    )
    assert banned.status_code == 200, banned.text
    reader.release.set()
    admin_headers = {"Authorization": f"Bearer {studio['admin']['token']}"}
    body = _wait_job(client, accepted["body"]["job_id"], admin_headers)
    assert body["status"] == "stopped"
    assert body["summary"]["queued"] == 0
    documents = client.get(f"/api/v1/collections/{LIBRARY}/documents", headers=admin_headers)
    assert documents.status_code == 200, documents.text
    assert documents.json() == []

    client.post(
        f"/api/v1/auth/moderation/users/{studio['member']['user_id']}",
        headers={"Authorization": f"Bearer {studio['admin']['token']}"},
        json={"status": "active"},
    )
    reader.block_reads = False
    reader.release.set()
    restored = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert _wait_job(client, restored["body"]["job_id"])["status"] == "completed"
    deadline = time.time() + 12
    while time.time() < deadline and not client.get(f"/api/v1/collections/{LIBRARY}/documents").json():
        time.sleep(0.05)
    assert len(client.get(f"/api/v1/collections/{LIBRARY}/documents").json()) == 1
    reader.block_reads = True
    reader.entered.clear()
    reader.release = threading.Event()
    held = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    assert reader.entered.wait(3)
    closed = client.post(
        "/api/v1/auth/moderation/workspaces/default",
        headers={"Authorization": f"Bearer {studio['admin']['token']}"},
        json={"status": "banned", "reason": "closure"},
    )
    assert closed.status_code == 200, closed.text
    reader.release.set()

    async def stopped_state() -> tuple[str, int]:
        job = await get_record(studio["service"].storage, job_key(held["body"]["job_id"]))
        assert job is not None
        with tenant_scope("default"):
            documents = await studio["service"].list_documents(LIBRARY, include_deleted=False)
        return job["status"], len(documents)

    deadline = time.monotonic() + 3
    status, remaining = client.portal.call(stopped_state)
    while status == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        status, remaining = client.portal.call(stopped_state)
    assert status == "stopped"
    assert remaining == 1


def test_scheduled_replay_adopts_the_inflight_ingest(studio) -> None:
    client, reader = studio["client"], studio["reader"]
    client.post("/api/v1/auth/login", json={"email": "member@example.test", "password": PASSWORD})
    accepted = _import(client, [{"remote_id": "file_1", "kind": "file"}])
    finished = _wait_job(client, accepted["body"]["job_id"])
    assert finished["summary"]["queued"] == 1
    reads = reader.reads
    job_id = accepted["body"]["job_id"]

    async def crash_after_enqueue() -> None:
        job = await get_record(studio["service"].storage, job_key(job_id))
        assert job is not None
        external_id, revision = next(iter(job["staged"].items()))
        remote_id = next(iter(job["known_revisions"]))
        job["status"] = "running"
        job["queue"] = []
        job["staged"] = {}
        job["inflight"] = {external_id: {"revision": revision, "remote_id": remote_id, "name": "Quarterly Update.md"}}
        await put_job(studio["service"].storage, job)
        job["inflight"][external_id]["started_at"] = job["created_at"]
        runner = client.app.state.connector_import_runner
        if runner is not None:
            runner.notify()

    client.portal.call(crash_after_enqueue)
    replayed = _wait_job(client, job_id)
    assert replayed["status"] == "completed"
    assert reader.reads == reads
    assert replayed["ingest_job_ids"] == finished["ingest_job_ids"]


@pytest.mark.asyncio
async def test_concurrent_workers_share_one_claim(tmp_path: Path) -> None:
    service = _service(tmp_path)
    await service.start()
    started = asyncio.Event()
    release = asyncio.Event()

    class Blocking(MemoryReader):
        async def list_children(self, folder_id: str, cursor: str | None, *, limit: int) -> ConnectorPage:
            started.set()
            await release.wait()
            return ConnectorPage(items=[], next_cursor=None)

    try:
        user, _token = await service.rbac.register(
            email="owner@example.test", username="Owner", password=PASSWORD, terms_version="2026-12-06",
        )
        reader = Blocking()
        _register(reader, owner=user["user_id"], readers=())
        with tenant_scope("default"):
            collection = await service.storage.get_collection("default")
        assert collection is not None
        caller = {"tenant_id": "default", "user_id": user["user_id"], "api_key_id": "", "user": user}
        connector, _readers = _FIXTURES[RESOURCE]
        await create_import(
            service, caller, collection, connector,
            [{"remote_id": "folder_1", "kind": "folder"}], watch=False, interval=30,
        )
        first = ConnectorImportRunner(service)
        second = ConnectorImportRunner(service)
        task = asyncio.create_task(first.drain())
        await asyncio.wait_for(started.wait(), 2)
        assert await second.drain() == 0
        release.set()
        assert await task >= 1
    finally:
        _FIXTURES.pop(RESOURCE, None)
        await service.stop()
