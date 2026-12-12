"""Selected-image relay contract and opt-in verification with the real Codex CLI."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import test_mcp_readonly_client
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_mcp_multimodal_http import (
    HISTORICAL_TIME,
    fixture_png,
    reopen_citation,
    seed_visual_versions,
    visual_citation,
)
from test_mcp_readonly_client import studio_url, tool_text
from test_usage_api_interop import _register_admin

from deltarag.interfaces import mcp_server

query_config = test_mcp_readonly_client.query_config
RELAY = Path(__file__).resolve().parents[1] / "scripts" / "codex_mcp_image.py"
TOOLS = ("search_latest", "time_travel_search")


@dataclass
class ImageQuery:
    url: str
    image: Path
    digest: str
    lineage_id: str
    key: str = field(repr=False)
    rest: httpx.AsyncClient = field(repr=False)
    arrivals: list[list[str]]

    def relay_args(self):
        return [str(RELAY), "--url", f"{self.url}/mcp", "--collection", "default", "--image", str(self.image)]

    async def verify(self, latest, historical):
        assert len(self.arrivals) >= 2
        assert all(attachments == [self.digest] for attachments in self.arrivals)
        current_hit = visual_citation(latest, self.lineage_id, 2, 3)
        past_hit = visual_citation(historical, self.lineage_id, 1, 2)
        assert current_hit["blob_uri"] != past_hit["blob_uri"]
        await reopen_citation(self.rest, current_hit)
        await reopen_citation(self.rest, past_hit)


@pytest_asyncio.fixture
async def image_query(query_config, tmp_path, monkeypatch):
    image = tmp_path / "selected.png"
    image.write_bytes(fixture_png())
    arrivals = []
    decode = mcp_server.decode_query_media

    async def record_decode(parser, attachments):
        media = await decode(parser, attachments)
        # Keep only digests of attachments accepted by the actual HTTP tool.
        assert len(media.images) == len(attachments or [])
        arrivals.append([
            hashlib.sha256(base64.b64decode(attachment.data_base64, validate=True)).hexdigest()
            for attachment in (attachments or [])
        ])
        return media

    monkeypatch.setattr(mcp_server, "decode_query_media", record_decode)
    async with studio_url(query_config) as url, httpx.AsyncClient(base_url=url, trust_env=False) as rest:
        await _register_admin(rest)
        lineage_id = await seed_visual_versions(rest)
        key = await rest.post("/api/v1/workspaces/default/api-keys", json={
            "name": "Selected image relay", "scopes": ["search:read", "time_travel:read"],
        })
        assert key.is_success, key.status_code
        yield ImageQuery(
            url, image, hashlib.sha256(image.read_bytes()).hexdigest(),
            lineage_id, key.json()["plaintext"], rest, arrivals,
        )


async def test_selected_image_relay_over_stdio(image_query):
    params = StdioServerParameters(
        command=sys.executable, args=image_query.relay_args(),
        env={"DELTARAG_API_KEY": image_query.key},
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write, read_timeout_seconds=35) as client,
    ):
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == set(TOOLS)
        assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools)
        for tool in tools:
            assert set(tool.input_schema["properties"]) <= {"query", "at_time"}
        latest = json.loads(tool_text(await client.call_tool("search_latest", {})))
        historical = json.loads(tool_text(await client.call_tool("time_travel_search", {
            "at_time": HISTORICAL_TIME,
        })))
    await image_query.verify(latest, historical)


@pytest.mark.skipif(not os.getenv("DELTARAG_TEST_CODEX_BIN"), reason="Opt-in: authenticated Codex CLI")
async def test_real_codex_cli_returns_current_and_historical_image_citations(image_query, query_config, tmp_path):
    binary = os.environ["DELTARAG_TEST_CODEX_BIN"]
    prefix = "mcp_servers.deltarag_image"
    settings = [
        'approval_policy="never"',
        f"{prefix}.command={json.dumps(sys.executable)}",
        f"{prefix}.args={json.dumps(image_query.relay_args())}",
        f'{prefix}.env_vars=["DELTARAG_API_KEY"]',
        f"{prefix}.required=true",
        *[f'{prefix}.tools.{tool}.approval_mode="approve"' for tool in TOOLS],
    ]
    prompt = (
        "This is an isolated integration check. Use only the two deltarag_image MCP tools, no shell. "
        "First call search_latest with an empty query, then time_travel_search with an empty "
        f"query and at_time={HISTORICAL_TIME}. The operator selected the attached image. "
        "Report both versions and pages from the tool results."
    )
    proc = await asyncio.create_subprocess_exec(
        binary, "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules",
        "--skip-git-repo-check", "--sandbox", "read-only", "--json", "--cd", str(tmp_path),
        *(part for setting in settings for part in ("-c", setting)),
        "--image", str(image_query.image), "--", prompt,
        env=os.environ | {"DELTARAG_API_KEY": image_query.key},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=150)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        pytest.fail("The real Codex client timed out")
    assert proc.returncode == 0, stderr.decode(errors="replace")[-2000:].replace(image_query.key, "<redacted>")

    results = {}
    for line in stdout.splitlines():
        event = json.loads(line)
        item = event.get("item") or {}
        if (
            event.get("type") == "item.completed" and item.get("type") == "mcp_tool_call"
            and item.get("server") == "deltarag_image" and item.get("tool") in TOOLS
        ):
            assert item["status"] == "completed", str(item.get("error")).replace(image_query.key, "<redacted>")
            result = item["result"]
            assert not result.get("isError", result.get("is_error", False))
            (content,) = result["content"]
            assert content["type"] == "text"
            results[item["tool"]] = json.loads(content["text"])
    assert set(results) == set(TOOLS), f"Completed Codex MCP tool calls: {sorted(results)}"
    await image_query.verify(results["search_latest"], results["time_travel_search"])
    print(
        f"{query_config.storage.backend}: actual Codex tools completed; "
        f"MCP ingress SHA-256={image_query.digest}; calls={len(image_query.arrivals)}; "
        "reopened latest v2 p3 and historical v1 p2 (PNG HTTP 200)"
    )
