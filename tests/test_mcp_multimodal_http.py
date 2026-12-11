"""Exercise multimodal discovery and search over the real HTTP listener."""

import base64
import io
import json

import httpx
import httpx2
import pymupdf
import test_mcp_readonly_client
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from PIL import Image
from test_mcp_readonly_client import studio_url, tool_text
from test_usage_api_interop import _register_admin

query_config = test_mcp_readonly_client.query_config


def fixture_png(color: str = "navy") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (80, 72), color).save(buffer, format="PNG")
    return buffer.getvalue()


HISTORICAL_TIME = "2020-06-01T00:00:00+00:00"
EXTERNAL_ID = "visual-handbook.pdf"


def handbook_pdf(page_number, color):
    with pymupdf.open() as doc:
        for number in range(1, page_number + 1):
            page = doc.new_page()
            page.insert_text(
                (50, 70), f"Operations handbook, page {number}. Consult the figure for the approval flow.",
            )
            if number == page_number:
                page.insert_image(pymupdf.Rect(50, 140, 450, 340), stream=fixture_png(color))
        return doc.tobytes()


async def seed_visual_versions(rest):
    receipts = []
    for year, page, color in ((2020, 2, "navy"), (2021, 3, "maroon")):
        response = await rest.post("/api/v1/collections/default/documents/upsert-file", data={
            "external_id": EXTERNAL_ID, "title": "Operations handbook",
            "valid_from": f"{year}-01-01T00:00:00+00:00",
        }, files={"file": (EXTERNAL_ID, handbook_pdf(page, color), "application/pdf")})
        assert response.status_code == 200, response.text
        receipts.append(response.json())
    old, new = receipts
    assert old["lineage_id"] == new["lineage_id"] and (old["version"], new["version"]) == (1, 2)
    return new["lineage_id"]


def visual_citation(payload, lineage_id, version, page_num):
    assert payload["retrieval_health"]["channels"]["dense_visual"] > 0
    hits = [
        row for row in payload["results"]
        if row["modality"] == "visual_region" and row["lineage_id"] == lineage_id
    ]
    assert [(hit["collection"], hit["version"], hit["page_num"]) for hit in hits] == [
        ("default", version, page_num),
    ]
    return hits[0]


async def reopen_citation(rest, hit):
    # A member session browses the evidence; the query API key remains search-only.
    path = f"/api/v1/collections/{hit['collection']}/lineages/{hit['lineage_id']}/tree"
    response = await rest.get(path, params={"version": hit["version"]})
    assert response.status_code == 200, response.text
    tree = response.json()
    assert tree["version"] == hit["version"]
    assert any(
        chunk["page_num"] == hit["page_num"] and chunk["modality"] == "visual_region"
        and chunk["blob_uri"] == hit["blob_uri"]
        for chunk in tree["chunks"]
    )
    assert hit["blob_uri"].startswith("blobs/")
    blob = await rest.get(f"/{hit['blob_uri']}")
    assert blob.status_code == 200 and blob.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(blob.content)) as image:
        image.verify()


async def test_real_http_mcp_discovers_and_searches_attachment_inputs(query_config):
    async with studio_url(query_config) as url, httpx.AsyncClient(base_url=url, trust_env=False) as rest:
        await _register_admin(rest)
        created = await rest.post("/api/v1/workspaces/default/api-keys", json={
            "name": "Attachment queries", "scopes": ["search:read", "time_travel:read"],
        })
        assert created.is_success, created.status_code
        headers = {"Authorization": f"Bearer {created.json()['plaintext']}"}
        lineage_id = await seed_visual_versions(rest)
        text = await rest.post("/api/v1/collections/default/documents/upsert-text", json={
            "external_id": "procedures.md", "content": "# Procedures\n\nOrchid migration checkpoint requires operator approval.",
        })
        assert text.is_success, text.text
        unauthorized = await rest.post("/mcp/", headers={"Authorization": "Bearer invalid"})
        assert unauthorized.status_code == 401 and unauthorized.headers["WWW-Authenticate"].startswith("Bearer")
        oversized = await rest.post("/mcp", headers=headers, content=b"x" * (9 * 1024 * 1024))
        assert oversized.status_code == 413
        expected = ["search_latest", "routed_search", "time_travel_search"]
        image = {"filename": "query.png", "data_base64": base64.b64encode(fixture_png()).decode()}
        file = {"filename": "question.txt", "data_base64": base64.b64encode(b"Orchid migration checkpoint").decode()}
        async with (
            httpx2.AsyncClient(headers=headers, trust_env=False) as http,
            streamable_http_client(f"{url}/mcp/", http_client=http) as (read, write),
            ClientSession(read, write, read_timeout_seconds=10) as mcp,
        ):
            await mcp.initialize()
            tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
            for name in expected:
                assert "attachments" in tools[name].model_dump(by_alias=True)["inputSchema"]["properties"]
            second_image = {**image, "data_base64": base64.b64encode(fixture_png("maroon")).decode()}
            current = json.loads(tool_text(await mcp.call_tool("search_latest", {"attachments": [image, second_image, file]})))
            latest_hit = visual_citation(current, lineage_id, 2, 3)
            assert latest_hit["external_id"] == EXTERNAL_ID
            assert any(hit["external_id"] == "procedures.md" for hit in current["results"])
            historical = json.loads(tool_text(await mcp.call_tool("time_travel_search", {
                "query": "", "at_time": HISTORICAL_TIME, "attachments": [image],
            })))
            old_hit = visual_citation(historical, lineage_id, 1, 2)
            assert old_hit["blob_uri"] != latest_hit["blob_uri"]
            await reopen_citation(rest, latest_hit)
            await reopen_citation(rest, old_hit)
            routed = json.loads(tool_text(await mcp.call_tool("routed_search", {"attachments": [image]})))
            assert any(hit["modality"] == "visual_region" for hit in routed["results"])
            bad = await mcp.call_tool("search_latest", {"attachments": [{**image, "data_base64": "!bad"}]})
            assert isinstance(bad, types.CallToolResult) and bad.is_error
            blocked_path = await mcp.call_tool("search_latest", {"query": "test", "image_path": "/etc/hosts"})
            assert isinstance(blocked_path, types.CallToolResult) and blocked_path.is_error
