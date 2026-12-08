"""Exercise a saved GitHub connector through browsing, ingestion and polling."""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime

import httpx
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
