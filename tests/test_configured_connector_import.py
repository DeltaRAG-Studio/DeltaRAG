"""Exercise a saved GitHub connector through browsing, ingestion and polling."""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from test_connector_api import _config, _github, _register

from deltarag.connectors.http import open_client
from deltarag.connectors.importing.store import update_watch
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def test_configured_connector_commits_and_polls(tmp_path, monkeypatch):
    revision = "b" * 40
    content = b"# Runbook\n\nBlue-green deployments preserve in-flight requests."
    root = "/repos/acme/handbook/contents/docs"
    remote = "docs/operations/Run Book.md"
    downloads = 0

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal downloads
        file = {"type": "file", "name": "Run Book.md", "path": remote, "sha": revision}
        paths = {
            root: [{"type": "dir", "name": "Operations", "path": "docs/operations"}],
            root + "/operations": [file],
        }
        if request.url.path == "/repos/acme/handbook/contents/" + remote:
            downloads += 1
            return httpx.Response(200, json={**file, "encoding": "base64", "content": base64.b64encode(content).decode()})
        return httpx.Response(200, json=paths[request.url.path])

    monkeypatch.setattr(open_client, "transport", httpx.MockTransport(upstream), raising=False)
    service = DeltaRAGService(_config(tmp_path))
    endpoint = "/api/v1/collections/default/connector-imports"
    docs_endpoint = "/api/v1/collections/default/documents"
    with TestClient(create_app(service)) as client:
        admin = _register(client, "owner")
        url = "/api/v1/workspaces/default/connectors"
        response = client.post(url, headers=admin, json=_github(None))
        assert response.status_code == 200, response.text
        source = response.json()["id"]
        browse = client.post(f"{url}/{source}/browse", headers=admin, json={"parent_id": "docs/operations"})
        assert [item["item_id"] for item in browse.json()["items"]] == [remote]
        outside = client.post(f"{url}/{source}/download", headers=admin, json={"item_id": "private/secret.md"})
        assert outside.status_code == 404
        job = client.post(endpoint, headers=admin, json={
            "resource_id": source,
            "scope_type": "workspace",
            "acknowledge_reader_access": True,
            "watch": True,
            "selections": [{"remote_id": "docs/operations", "kind": "folder"}],
        })
        assert job.status_code == 202, job.text
        details = job.json()
        assert _wait_for(client, f"{endpoint}/{details['job_id']}", admin)["summary"]["queued"] == 1
        first = client.get(docs_endpoint, headers=admin).json()
        assert len(first) == 1 and first[0]["title"] == "Run Book"
        assert first[0]["source"]["provider_id"] == "github"

        revision = "c" * 40
        content += b"\n\nThe updated rollout uses regional traffic weights."

        async def poll_now() -> None:
            await update_watch(service.storage, details["watch_id"], lambda watch: {
                **watch, "next_poll_at": datetime.now(UTC).isoformat(),
            })
            client.app.state.connector_import_runner.notify()

        client.portal.call(poll_now)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            jobs = client.get(endpoint, headers=admin).json()["jobs"]
            watched = next((row for row in jobs if row["trigger"] == "watch"), None)
            if watched:
                break
            time.sleep(0.05)
        assert watched is not None
        assert _wait_for(client, f"{endpoint}/{watched['job_id']}", admin)["summary"]["queued"] == 1
        updated = client.get(docs_endpoint, headers=admin).json()
        assert len(updated) == 1 and updated[0]["lineage_id"] == first[0]["lineage_id"]
        assert updated[0]["current_version"] == first[0]["current_version"] + 1
        assert downloads == 2


def _wait_for(client: TestClient, url: str, headers: dict) -> dict:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        job = response.json()
        if job["status"] == "completed":
            return job
        assert job["status"] in {"queued", "running"}, job
        time.sleep(0.05)
    raise AssertionError("Connector import did not finish")


@pytest.mark.parametrize(
    ("selection", "deny_at_download", "poll_requests"),
    [("folder", False, 1), ("file", False, 1), ("file", True, 5)],
)
def test_revoked_upstream_access_stops_watcher(tmp_path, monkeypatch, selection, deny_at_download, poll_requests):
    remote = "docs/runbooks/policy.md"
    response = {"type": "file", "name": "policy.md", "path": remote, "sha": "b" * 40,
                "content": "IyBQb2xpY3kK", "encoding": "base64"}
    revoked = False
    calls = 0

    def upstream(request):
        nonlocal calls
        calls += 1
        is_file = request.url.path.endswith("/" + remote)
        if revoked and (not deny_at_download or is_file):
            return httpx.Response(401, json={"message": "Bad credentials"})
        if request.url.path.endswith("/contents/docs"):
            payload = [{"type": "dir", "name": "runbooks", "path": "docs/runbooks"}]
        else:
            found = {**response, "sha": "c" * 40} if revoked else response
            payload = found if is_file else [found]
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(open_client, "transport", httpx.MockTransport(upstream), raising=False)
    service = DeltaRAGService(_config(tmp_path))
    endpoint = "/api/v1/collections/default/connector-imports"
    with TestClient(create_app(service)) as client:
        admin = _register(client, "owner")
        saved = client.post("/api/v1/workspaces/default/connectors", headers=admin, json=_github(None))
        assert saved.is_success, saved.text
        created = client.post(endpoint, headers=admin, json={
            "resource_id": saved.json()["id"], "scope_type": "workspace",
            "acknowledge_reader_access": True, "watch": True,
            "selections": [{"remote_id": "docs/runbooks" if selection == "folder" else remote, "kind": selection}],
        })
        assert created.status_code == 202, created.text
        initial = created.json()
        _wait_for(client, f"{endpoint}/{initial['job_id']}", admin)
        revoked = True
        before = calls
        watch_url = f"{endpoint}/watchers/{initial['watch_id']}"
        assert client.post(watch_url, headers=admin, json={"action": "resume"}).is_success
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            watcher = client.get(f"{endpoint}/watchers", headers=admin).json()["watchers"][0]
            if watcher["status"] == "stopped":
                break
            time.sleep(0.05)
        assert watcher["status"] == "stopped"
        assert calls == before + poll_requests
        docs = client.get("/api/v1/collections/default/documents", headers=admin).json()
        assert len(docs) == 1 and docs[0]["current_version"] == 1
