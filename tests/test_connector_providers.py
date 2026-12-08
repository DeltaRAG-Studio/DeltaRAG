"""Provider list, pagination, redirect, and response-shape tests with mocked HTTP."""

from __future__ import annotations

import httpx
import pytest

from deltarag.connectors import github, google_drive, graph
from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import MAX_BYTES, send_bytes
from deltarag.connectors.registry import fetch_items

SHA = "a" * 40


def _record(provider: str, config: dict[str, object]) -> dict[str, object]:
    return {
        "id": "cn_test",
        "provider": provider,
        "enabled": True,
        "config": config,
        "scope_type": "workspace",
        "scope_id": "default",
    }


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False, trust_env=False
    )


@pytest.mark.asyncio
async def test_github_lists_docs_only_and_rejects_traversal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json=[
                {"type": "file", "name": "guide.md", "path": "docs/guide.md", "sha": "b" * 40},
                {"type": "file", "name": "app.py", "path": "docs/app.py", "sha": "c" * 40},
                {"type": "symlink", "name": "alias.md", "path": "docs/alias.md", "sha": "d" * 40},
                {"type": "dir", "name": "images", "path": "docs/images", "sha": "e" * 40},
            ],
        )

    record = _record(
        "github",
        {
            "owner": "acme",
            "repo": "handbook",
            "ref": SHA,
            "docs_path": "docs",
            "allow_repo_root": False,
        },
    )
    async with _client(handler) as client:
        page = await github.browse(record, {"token": "gh-token"}, "", client)
        with pytest.raises(ProviderFailure) as bad:
            await github.browse(record, {}, "https://evil.example", client)
        with pytest.raises(ProviderFailure):
            await github.download(record, {}, "../secret.md", client)
    assert bad.value.kind == "validation"
    assert [row["name"] for row in page["items"]] == ["guide.md", "images"]
    assert page["items"][0]["source_identity"] == f"github:acme/handbook@{SHA}:docs/guide.md"
    assert calls == [f"https://api.github.com/repos/acme/handbook/contents/docs?ref={SHA}"]
    assert "gh-token" not in calls[0]
    monkeypatch.setattr(github, "PAGE_SIZE", 1)
    async with _client(handler) as client:
        rows = [item async for item in fetch_items(object(), record, client=client, max_pages=5)]
    assert [row["name"] for row in rows] == ["guide.md", "images"]


@pytest.mark.asyncio
async def test_google_pages_refreshes_oauth_and_exports(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url).split("?", 1)[0], request.headers.get("authorization")))
        if request.url.host == "oauth2.googleapis.com":
            assert "refresh-secret" in request.content.decode()
            return httpx.Response(200, json={"access_token": "ya29-access"})
        if request.url.path.endswith("/export"):
            assert request.url.params.get("mimeType") == "text/plain"
            return httpx.Response(200, content=b"Exported", headers={"content-type": "text/plain"})
        if request.url.path.endswith("/folderfile1"):
            return httpx.Response(
                200,
                json={
                    "id": "folderfile1",
                    "name": "Notes",
                    "mimeType": "application/vnd.google-apps.document",
                    "modifiedTime": "2026-01-01T00:00:00Z",
                },
            )
        if request.url.params.get("pageToken") == "tok_2":
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "folderfile1",
                            "name": "Notes",
                            "mimeType": "application/vnd.google-apps.document",
                            "modifiedTime": "2026-01-01T00:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "nextPageToken": "tok_2",
                "files": [
                    {
                        "id": "binaryfile1",
                        "name": "pic.png",
                        "mimeType": "image/png",
                        "md5Checksum": "abc",
                        "shortcutDetails": {"targetId": "zzz"},
                    },
                    {
                        "id": "plainfile01",
                        "name": "a.txt",
                        "mimeType": "text/plain",
                        "md5Checksum": "fff",
                    },
                ],
            },
        )

    record = _record("google_drive", {"folder_id": "folder123456"})
    secrets = {
        "refresh_token": "refresh-secret",
        "client_id": "client",
        "client_secret": "client-secret",
    }
    async with _client(handler) as client:
        first = await google_drive.browse(record, secrets, "", client)
        second = await google_drive.browse(record, secrets, "tok_2", client)
        exported = await google_drive.download(record, secrets, "folderfile1", client)
    assert [row["name"] for row in first["items"]] == ["a.txt"]
    assert first["next_cursor"] == "tok_2"
    assert second["items"][0]["kind"] == "file" and second["items"][0]["downloadable"] is True
    assert exported["text"] == "Exported" and "content_base64" not in exported
    assert seen[0][0] == "https://oauth2.googleapis.com/token"
    assert seen[1][1] == "Bearer ya29-access"
    assert "refresh-secret" not in exported["source_identity"]
    monkeypatch.setattr("deltarag.connectors.http.MAX_BYTES", 4)
    async with _client(lambda _request: httpx.Response(200, content=b"12345")) as client:
        with pytest.raises(ProviderFailure) as limited:
            await send_bytes(
                client, "https://www.googleapis.com/x", headers={}, hosts={"www.googleapis.com"}
            )
    assert limited.value.kind == "too_large" and MAX_BYTES > 4


@pytest.mark.asyncio
async def test_graph_pagination_and_redirects_drop_credentials() -> None:
    calls: list[tuple[str, str | None]] = []
    location = {"value": "https://evil.example/steal?tempauth=sekret"}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("authorization")))
        if request.url.path.endswith("/children"):
            link = "https://graph.microsoft.com/v1.0/drives/drive-1/items/root/children?$skiptoken=tok_2"
            if request.url.params.get("$skiptoken") == "tok_2":
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": "item-2",
                                "name": "b.txt",
                                "eTag": '"2"',
                                "file": {"mimeType": "text/plain"},
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "value": [{"id": "item-1", "name": "a", "folder": {"childCount": 1}}],
                    "@odata.nextLink": link,
                },
            )
        if request.url.path.endswith("/content"):
            return httpx.Response(302, headers={"location": location["value"]})
        assert request.headers.get("authorization") is None
        return httpx.Response(200, content=b"body", headers={"content-type": "text/plain"})

    record = _record(
        "microsoft_graph",
        {
            "drive_id": "drive-1",
            "folder_id": "root",
            "account_host": "contoso.sharepoint.com",
            "directory_id": "",
        },
    )
    async with _client(handler) as client:
        page = await graph.browse(record, {"token": "graph-token"}, "", client)
        await graph.browse(record, {"token": "graph-token"}, page["next_cursor"], client)
        with pytest.raises(ProviderFailure) as denied:
            await graph.download(record, {"token": "graph-token"}, "item-1", client)
        location["value"] = "https://other.sharepoint.com/file"
        with pytest.raises(ProviderFailure):
            await graph.download(record, {"token": "graph-token"}, "item-1", client)
        location["value"] = "https://contoso.sharepoint.com/personal/a?tempauth=sekret"
        saved = await graph.download(record, {"token": "graph-token"}, "item-1", client)
    assert page["items"][0]["kind"] == "folder" and page["next_cursor"] == "tok_2"
    assert denied.value.kind == "redirect"
    assert saved["text"] == "body" and "tempauth" not in str(saved) and "sekret" not in str(saved)
    assert all(
        "evil.example" not in url and "other.sharepoint.com" not in url for url, _auth in calls
    )
    content_calls = [item for item in calls if item[0].endswith("/content")]
    assert content_calls[0][1] == "Bearer graph-token"
    assert calls[-1][1] is None and "contoso.sharepoint.com" in calls[-1][0]
