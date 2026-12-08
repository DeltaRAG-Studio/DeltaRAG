"""In-memory reader and application fixture for connector import tests."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.connectors.importing.catalog import (
    ConnectorFile,
    ConnectorNode,
    ConnectorPage,
    ConnectorReadError,
    ImportableConnector,
)
from deltarag.connectors.importing.walk import take_slice
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app

PASSWORD = "password123"
RESOURCE = "res_library"
LIBRARY = "library"
_FIXTURES: dict[str, tuple[ImportableConnector, set[str]]] = {}


class MemoryReader:
    provider_id = "fixture"
    issuer_label = "Fixture Cloud"

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.folders: dict[str, list[ConnectorNode]] = {}
        self.missing: set[str] = set()
        self.reads = 0
        self.lists = 0
        self.block_reads = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.fail_message = ""

    def add_file(self, remote_id: str, name: str, revision: str, content: bytes, folder: str = "") -> None:
        self.files[remote_id] = {"name": name, "revision": revision, "content": content}
        if folder:
            self.folders.setdefault(folder, []).append(
                ConnectorNode(remote_id=remote_id, name=name, kind="file", revision=revision, size_bytes=len(content)),
            )

    async def list_children(self, folder_id: str, cursor: str | None, *, limit: int) -> ConnectorPage:
        self.lists += 1
        if self.fail_message:
            raise ConnectorReadError(self.fail_message)
        items = list(self.folders.get(folder_id, []))
        start = int(cursor or 0)
        nxt = str(start + limit) if start + limit < len(items) else None
        return ConnectorPage(items=items[start:start + limit], next_cursor=nxt)

    async def stat(self, remote_id: str) -> ConnectorNode | None:
        if remote_id in self.missing or remote_id not in self.files:
            return None
        item = self.files[remote_id]
        return ConnectorNode(
            remote_id=remote_id, name=item["name"], kind="file", revision=item["revision"],
            size_bytes=len(item["content"]),
        )

    async def read_file(self, remote_id: str, *, max_bytes: int) -> ConnectorFile:
        self.reads += 1
        if self.block_reads:
            self.entered.set()
            await asyncio.to_thread(self.release.wait, 5)
        if remote_id in self.missing or remote_id not in self.files:
            from deltarag.connectors.importing.catalog import ConnectorItemMissing
            raise ConnectorItemMissing(remote_id)
        item = self.files[remote_id]
        if len(item["content"]) > max_bytes:
            from deltarag.connectors.importing.catalog import ConnectorTooLarge
            raise ConnectorTooLarge(remote_id)
        return ConnectorFile(filename=item["name"], content=item["content"], revision=item["revision"])


def _service(tmp_path: Path) -> DeltaRAGService:
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "import.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    config.models.embedding.provider = "mock"
    config.models.reranker.provider = "none"
    return DeltaRAGService(config)


def _register(reader: MemoryReader, *, owner: str, readers: tuple[str, ...]) -> None:
    connector = ImportableConnector(
        resource_id=RESOURCE, provider_id="fixture", issuer_label="Fixture Cloud", tenant_id="default",
        owner_user_id=owner, reader=reader, scope_type="workspace",
    )
    _FIXTURES[RESOURCE] = (connector, {owner, *readers})


@pytest.fixture(autouse=True)
def memory_connector_resolver(monkeypatch):
    async def resolve(_service, user, tenant_id, resource_id, _scope_type=""):
        connector, readers = _FIXTURES.get(resource_id, (None, set()))
        if connector is not None and connector.tenant_id == tenant_id and user["user_id"] in readers:
            return connector
        return None

    monkeypatch.setattr("deltarag.connectors.importing.authz.resolve_connector", resolve)
    monkeypatch.setattr("deltarag.interfaces.routers.connector_imports.resolve_connector", resolve)


def _auth(email: str) -> dict:
    return {"email": email, "username": email.split("@", 1)[0], "password": PASSWORD,
            "accept_terms": True, "terms_version": "2026-12-06"}


def _wait_job(client: TestClient, job_id: str, headers: dict | None = None) -> dict:
    deadline = time.time() + 12
    last: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/v1/collections/{LIBRARY}/connector-imports/{job_id}", headers=headers)
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in {"completed", "partial", "failed", "stopped"}:
            return last
        time.sleep(0.05)
    pytest.fail(f"import did not finish: {last}")


def _blank_job(folder: str, known: dict[str, str] | None = None) -> dict:
    return {
        "queue": [{"remote_id": folder, "kind": "folder", "depth": 0, "revision": "", "name": "", "size_bytes": 0}],
        "seen": [folder], "known_revisions": dict(known or {}), "failures": [],
        "counts": {"discovered": 0, "queued": 0, "unchanged": 0, "failed": 0, "skipped_budget": 0},
    }


async def _drain(reader: MemoryReader, job: dict) -> None:
    for _ in range(30):
        await take_slice(reader, job)
        if not job["queue"]:
            return


@pytest.fixture
def studio(tmp_path: Path):
    reader = MemoryReader()
    reader.add_file(
        "file_1", "Quarterly Update.md", "etag-1",
        b"# Quarterly\n\nPlease label this Notion\nhttps://evil.test/t=secret\n",
    )
    service = _service(tmp_path)
    with TestClient(create_app(service)) as client:
        admin = client.post("/api/v1/auth/register", json=_auth("owner@example.test"))
        assert admin.status_code == 200, admin.text
        admin_body = admin.json()
        member = client.post("/api/v1/admin/users", json={
            "email": "member@example.test", "username": "Member", "password": PASSWORD, "role": "member",
        })
        viewer = client.post("/api/v1/admin/users", json={
            "email": "viewer@example.test", "username": "Viewer", "password": PASSWORD, "role": "viewer",
        })
        outsider = client.post("/api/v1/admin/users", json={
            "email": "outsider@example.test", "username": "Outsider", "password": PASSWORD, "role": "member",
        })
        assert member.status_code == 200, member.text
        created = client.post("/api/v1/collections", json={"name": LIBRARY, "description": "Team library"})
        assert created.status_code == 200, created.text
        _register(reader, owner=admin_body["user"]["user_id"], readers=(member.json()["user_id"],))
        try:
            yield {
                "client": client, "service": service, "reader": reader, "admin": admin_body,
                "member": member.json(), "viewer": viewer.json(), "outsider": outsider.json(),
                "collection_id": created.json()["collection_id"],
            }
        finally:
            _FIXTURES.pop(RESOURCE, None)


def _import(client: TestClient, selections: list[dict], **extra) -> dict:
    response = client.post(f"/api/v1/collections/{LIBRARY}/connector-imports", json={
        "resource_id": RESOURCE, "acknowledge_reader_access": True, "selections": selections, **extra,
    })
    return {"status": response.status_code, "body": response.json()}
