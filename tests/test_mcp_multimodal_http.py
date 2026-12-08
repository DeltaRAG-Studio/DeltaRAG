"""Exercise multimodal discovery and search over the real HTTP listener."""

import base64
import io
import json

import httpx
import httpx2
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from PIL import Image
from test_mcp_readonly_client import studio_url, tool_text
from test_usage_api_interop import _make_service, _register_admin


def fixture_png(color: str = "navy") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (80, 72), color).save(buffer, format="PNG")
    return buffer.getvalue()


async def test_real_http_mcp_discovers_and_searches_attachment_inputs(tmp_path):
    cfg = _make_service(tmp_path).cfg
    cfg.lab.async_ingest_pipeline = False
    async with studio_url(cfg) as url, httpx.AsyncClient(base_url=url, trust_env=False) as rest:
        await _register_admin(rest)
        created = await rest.post("/api/v1/workspaces/default/api-keys", json={
            "name": "Attachment queries", "scopes": ["search:read", "time_travel:read"],
        })
        assert created.is_success, created.text
        headers = {"Authorization": f"Bearer {created.json()['plaintext']}"}
        write = await rest.post("/api/v1/collections/default/documents/upsert-file", data={
            "external_id": "chart.png", "valid_from": "2020-01-01T00:00:00+00:00",
        }, files={"file": ("chart.png", fixture_png(), "image/png")})
        assert write.is_success, write.text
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
            assert current["retrieval_health"]["channels"]["dense_visual"] > 0
            assert any(hit["modality"] == "visual_region" and hit["external_id"] == "chart.png" for hit in current["results"])
            assert any(hit["external_id"] == "procedures.md" for hit in current["results"])
            historical = json.loads(tool_text(await mcp.call_tool("time_travel_search", {
                "query": "", "at_time": "2020-06-01T00:00:00+00:00", "attachments": [image],
            })))
            assert historical["results"][0]["modality"] == "visual_region"
            routed = json.loads(tool_text(await mcp.call_tool("routed_search", {"attachments": [image]})))
            assert any(hit["modality"] == "visual_region" for hit in routed["results"])
            bad = await mcp.call_tool("search_latest", {"attachments": [{**image, "data_base64": "!bad"}]})
            assert isinstance(bad, types.CallToolResult) and bad.is_error
            blocked_path = await mcp.call_tool("search_latest", {"query": "test", "image_path": "/etc/hosts"})
            assert isinstance(blocked_path, types.CallToolResult) and blocked_path.is_error
