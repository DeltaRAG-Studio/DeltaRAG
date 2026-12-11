"""Bind one operator-selected image to two read-only DeltaRAG MCP tools on stdio."""

from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer

from deltarag.engine.query_media import MAX_MEDIA_BYTES

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Trusted DeltaRAG Streamable HTTP endpoint")
    parser.add_argument("--collection", required=True, help="Knowledge base to query")
    parser.add_argument("--image", required=True, type=Path, help="One file selected by the operator")
    args = parser.parse_args()

    endpoint = urlsplit(args.url)
    if (not endpoint.hostname or endpoint.username is not None or endpoint.password is not None
            or endpoint.query or endpoint.fragment):
        parser.error("--url must identify an MCP endpoint without credentials, query, or fragment")
    if endpoint.scheme != "https" and not (
        endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        parser.error("--url must use HTTPS or loopback HTTP")
    api_key = os.getenv("DELTARAG_API_KEY", "").strip()
    if not api_key:
        parser.error("Set DELTARAG_API_KEY to a workspace read-only key")
    if args.image.suffix.lower() not in _IMAGE_SUFFIXES or not args.image.is_file():
        parser.error("--image must select a local image file")
    try:
        with args.image.open("rb") as file:
            image = file.read(MAX_MEDIA_BYTES + 1)
    except OSError as exc:
        parser.error(f"Could not read the selected image: {exc.strerror}")
    if not image or len(image) > MAX_MEDIA_BYTES:
        parser.error("--image must contain between 1 byte and 6 MiB")

    attachment = {"filename": args.image.name, "data_base64": base64.b64encode(image).decode("ascii")}
    mcp = MCPServer("DeltaRAG selected image")
    read_only = types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)

    async def search(name: str, query: str, **options: str) -> types.CallToolResult:
        async with (
            httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {api_key}"}, timeout=30, trust_env=False,
            ) as http,
            streamable_http_client(args.url, http_client=http) as (read, write),
            ClientSession(read, write, read_timeout_seconds=30) as session,
        ):
            await session.initialize()
            result = await session.call_tool(name, {
                "collection": args.collection, "query": query, "attachments": [attachment], **options,
            })
            if not isinstance(result, types.CallToolResult):
                raise TypeError("DeltaRAG did not return a completed query result")
            return result

    @mcp.tool(annotations=read_only)
    async def search_latest(query: str = "") -> types.CallToolResult:
        """Find current evidence for the selected image, optionally with text."""
        return await search("search_latest", query)

    @mcp.tool(annotations=read_only)
    async def time_travel_search(at_time: str, query: str = "") -> types.CallToolResult:
        """Find evidence for the selected image at an ISO-8601 business time."""
        return await search("time_travel_search", query, at_time=at_time)

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
