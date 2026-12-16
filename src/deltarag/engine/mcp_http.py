"""Streamable HTTP MCP client for discovery and tool calls."""

from __future__ import annotations

import asyncio
import itertools
import json
from typing import Any

import httpx

from deltarag import __version__
from deltarag.engine.public_transport import public_http_options

_ids = itertools.count(1)
_max_message = 8 * 1024 * 1024


async def _read_reply(response: httpx.Response, request_id: int) -> dict[str, Any]:
    if "text/event-stream" not in response.headers.get("content-type", "").lower():
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > _max_message:
                raise ValueError("MCP response is too large.")
        reply = json.loads(data)
        return reply if isinstance(reply, dict) else {}

    parts: list[str] = []
    size = 0
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            data_line = line[5:].lstrip(" ")
            size += len(data_line.encode("utf-8"))
            if size > _max_message:
                raise ValueError("MCP event is too large.")
            parts.append(data_line)
        elif not line and parts:
            reply = json.loads("\n".join(parts))
            if isinstance(reply, dict) and reply.get("id") == request_id:
                return reply
            parts.clear()
            size = 0
    if parts:
        reply = json.loads("\n".join(parts))
        if isinstance(reply, dict) and reply.get("id") == request_id:
            return reply
    return {}


async def mcp_http_rpc(
    url: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    auth_token: str = "",
    session_id: str | None = None,
    protocol_version: str | None = None,
    timeout: float = 15.0,
    public_only: bool = False,
) -> tuple[dict[str, Any], str | None]:
    headers = {"Accept": "application/json, text/event-stream"}
    if auth_token:
        headers["Authorization"] = (
            auth_token if auth_token.lower().startswith("bearer ") else f"Bearer {auth_token}"
        )
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    if protocol_version:
        headers["MCP-Protocol-Version"] = protocol_version
    notification = method.startswith("notifications/")
    request_id = next(_ids)
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if not notification:
        body["id"] = request_id
    if params is not None:
        body["params"] = params

    async with asyncio.timeout(timeout), httpx.AsyncClient(
        timeout=timeout, **public_http_options(public_only),
    ) as client, client.stream("POST", url, headers=headers, json=body) as response:
        response.raise_for_status()
        new_sid = response.headers.get("mcp-session-id") or session_id
        return ({} if notification else await _read_reply(response, request_id)), new_sid


def mcp_result(message: dict[str, Any], method: str) -> dict[str, Any]:
    result = message.get("result")
    if "error" in message or not isinstance(result, dict):
        raise ValueError(f"MCP server did not return a valid {method} result.")
    return result


async def initialize_http(url: str, **options: Any) -> dict[str, Any]:
    message, session_id = await mcp_http_rpc(
        url, "initialize",
        {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "DeltaRAG", "version": __version__},
        },
        **options,
    )
    result = mcp_result(message, "initialize")
    session = {
        **options, "session_id": session_id,
        "protocol_version": result.get("protocolVersion") or "2025-03-26",
    }
    await mcp_http_rpc(url, "notifications/initialized", **session)
    return session


async def list_http_tools(url: str, **session: Any) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    visited: set[str] = set()
    for _ in range(50):
        params = {"cursor": cursor} if cursor else {}
        message, _ = await mcp_http_rpc(url, "tools/list", params, **session)
        result = mcp_result(message, "tools/list")
        page = result.get("tools")
        if not isinstance(page, list):
            raise TypeError("MCP tools/list did not include a tools array.")
        tools.extend(page)
        cursor = result.get("nextCursor")
        if not cursor:
            return tools
        if not isinstance(cursor, str) or cursor in visited:
            raise ValueError("MCP tools/list returned an invalid pagination cursor.")
        visited.add(cursor)
    raise ValueError("MCP tools/list exceeded 50 pages.")


