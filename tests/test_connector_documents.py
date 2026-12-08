"""Notion, Feishu, and Confluence provider shapes."""

from __future__ import annotations

import base64

import httpx
import pytest

from deltarag.connectors import confluence, feishu, notion
from deltarag.connectors.access import admit_import
from deltarag.connectors.textutil import html_to_markdown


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
async def test_notion_feishu_and_confluence_shapes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/children") and "blocks" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "12345678-1234-1234-1234-123456789abc",
                            "type": "child_page",
                            "child_page": {"title": "Sub"},
                            "last_edited_time": "2026-01-01T00:00:00.000Z",
                        },
                        {"id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "type": "paragraph"},
                    ],
                    "has_more": False,
                    "next_cursor": None,
                },
            )
        if path.endswith("/markdown"):
            return httpx.Response(200, json={"markdown": "# Sub\n\nHello", "truncated": False})
        if path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "tenant-token"})
        if path.endswith("/files"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "files": [
                            {"token": "foldertoken", "name": "Folder", "type": "folder"},
                            {
                                "token": "docxfiletoken",
                                "name": "Spec",
                                "type": "docx",
                                "url": "https://evil.example/doc",
                            },
                            {"token": "binfiletoken1", "name": "a.pdf", "type": "file"},
                            {"token": "shortcuttok", "name": "link", "type": "shortcut"},
                        ],
                        "has_more": False,
                    },
                },
            )
        if path.endswith("/raw_content"):
            return httpx.Response(200, json={"code": 0, "data": {"content": "native docx text"}})
        if path.endswith("/download"):
            return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})
        if path.endswith("/pages/10/direct-children"):
            return httpx.Response(
                200,
                json={
                    "results": [{"id": "11", "title": "Child", "type": "page", "version": {"number": 3}}],
                    "_links": {"next": "/wiki/api/v2/pages/10/direct-children?cursor=abc_1"},
                },
            )
        if path == "/wiki/api/v2/pages/11":
            return httpx.Response(
                200,
                json={
                    "id": "11",
                    "title": "Child",
                    "version": {"number": 4},
                    "body": {
                        "view": {
                            "representation": "view",
                            "value": "<h1>Title</h1><script>alert(1)</script><p>Hello</p>",
                        }
                    },
                },
            )
        return httpx.Response(404)

    async with _client(handler) as client:
        notion_record = _record("notion", {"root_page_id": "12345678123412341234123456789abc"})
        listed = await notion.browse(notion_record, {"token": "notion-token"}, "", client)
        fetched = await notion.download(
            notion_record,
            {"token": "notion-token"},
            "12345678-1234-1234-1234-123456789abc",
            client,
        )
        feishu_record = _record("feishu", {"region": "feishu", "folder_token": "rootfolder1"})
        files = await feishu.browse(
            feishu_record, {"app_id": "app", "app_secret": "secret"}, "", client
        )
        docx = await feishu.download(
            feishu_record, {"app_id": "app", "app_secret": "secret"}, "docx:docxfiletoken", client
        )
        binary = await feishu.download(
            feishu_record, {"app_id": "app", "app_secret": "secret"}, "file:binfiletoken1", client
        )
        wiki = _record(
            "confluence", {"site": "acme", "root_page_id": "10", "email": "owner@example.test"}
        )
        children = await confluence.browse(wiki, {"api_token": "atl-token"}, "", client)
        page = await confluence.download(wiki, {"api_token": "atl-token"}, "11", client)
    assert [row["name"] for row in listed["items"]] == ["Sub"]
    assert fetched["text"] == "# Sub\n\nHello" and fetched["source_identity"].startswith("notion:")
    assert [row["kind"] for row in files["items"]] == ["folder", "file", "file"]
    assert docx["text"] == "native docx text"
    assert binary["text"] is None and base64.b64decode(binary["content_base64"]) == b"%PDF"
    assert "evil.example" not in str(files)
    assert children["next_cursor"] == "abc_1" and children["items"][0]["fingerprint"].startswith(
        "sha256:"
    )
    assert "alert" not in page["text"] and "Title" in page["text"] and "Hello" in page["text"]
    assert html_to_markdown("<p>Hello</p><script>no</script>") == "Hello"
    with pytest.raises(PermissionError):
        admit_import(scope_type="personal", shared_collection=True, admin_ack=False)
    admit_import(scope_type="personal", shared_collection=True, admin_ack=True)
