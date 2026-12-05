from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx
import yaml

from deltarag.config import WEB_SEARCH_URLS, WebSearchConfig
from deltarag.security import validate_provider_base_url


async def execute_web_search(
    cfg: WebSearchConfig,
    query: str,
    *,
    max_results: int | None = None,
    allow_local: bool = True,
) -> dict[str, Any]:
    """Execute a live web search via Tavily or Exa."""
    t0 = time.perf_counter()
    provider = cfg.provider
    api_key = cfg.resolved_api_key().strip()
    limit = max(1, min(15, max_results or cfg.max_results or 5))

    if provider == "none":
        return {"ok": False, "error": "Web search provider is not configured."}
    if not cfg.configured():
        return {"ok": False, "error": f"{provider.capitalize()} API key is missing."}

    try:
        if provider == "exa_free":
            content = await call_anonymous_exa(
                "web_search_exa",
                {"query": query, "objective": f"Find relevant sources for: {query}"[:4096], "numResults": limit},
                timeout=cfg.timeout_seconds,
            )
            results = _exa_search_results(content, limit)
            return {
                "ok": True,
                "provider": provider,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "summary": f"{len(results)} web results via Exa (no API key)",
                "results": results,
            }

        if provider == "tavily":
            base = validate_provider_base_url(
                cfg.resolved_base_url(), allow_local=allow_local
            )
            url = base if base.endswith("/search") else f"{base}/search"
            async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    headers={"Content-Type": "application/json"},
                    json={
                        "api_key": api_key,
                        "query": query,
                        "max_results": limit,
                        "search_depth": cfg.search_depth or "basic",
                        "include_answer": False,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
            results = []
            for item in (data.get("results") or [])[:limit]:
                results.append(
                    {
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("url") or ""),
                        "snippet": str(item.get("content") or "")[:650],
                        "score": round(float(item.get("score") or 0.0), 4),
                    }
                )
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "ok": True,
                "provider": "tavily",
                "latency_ms": ms,
                "summary": f"{len(results)} web results via Tavily ({ms:.0f}ms)",
                "results": results,
            }

        if provider == "deepseek":
            base = validate_provider_base_url(
                cfg.resolved_base_url(), allow_local=allow_local
            ).rstrip("/")
            if base.endswith("/v1/tools/search"):
                url = base
            elif base.endswith("/v1"):
                url = f"{base}/tools/search"
            else:
                url = f"{base}/v1/tools/search"
            query_text = query.strip()[:128]
            if not query_text:
                return {"ok": False, "error": "DeepSeek search query is empty."}
            async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    json={"query": query_text, "count": limit, "need_content": False},
                )
                resp.raise_for_status()
                data = resp.json()
            results = []
            for item in (data.get("results") or [])[:limit]:
                snippet = str(item.get("snippet") or item.get("summary") or "")
                results.append(
                    {
                        "title": str(item.get("title") or item.get("url") or ""),
                        "url": str(item.get("url") or ""),
                        "snippet": snippet[:650],
                        "score": round(float(item.get("rerank_score") or 0.0), 4),
                    }
                )
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "ok": True,
                "provider": "deepseek",
                "latency_ms": ms,
                "summary": f"{len(results)} web results via DeepSeek ({ms:.0f}ms)",
                "results": results,
            }

        # Exa search
        base = validate_provider_base_url(
            cfg.resolved_base_url(), allow_local=allow_local
        )
        url = base if base.endswith("/search") else f"{base}/search"
        async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
            resp = await client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": api_key,
                },
                json={
                    "query": query,
                    "numResults": limit,
                    "type": "auto",
                    "contents": {"text": {"maxCharacters": 800}},
                },
            )
            resp.raise_for_status()
            data = resp.json()
        results = []
        for item in (data.get("results") or [])[:limit]:
            snippet = str(item.get("text") or item.get("summary") or "")
            results.append(
                {
                    "title": str(item.get("title") or item.get("url") or ""),
                    "url": str(item.get("url") or ""),
                    "snippet": snippet[:650],
                    "score": round(float(item.get("score") or 0.0), 4),
                }
            )
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "ok": True,
            "provider": "exa",
            "latency_ms": ms,
            "summary": f"{len(results)} web results via Exa ({ms:.0f}ms)",
            "results": results,
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "error": (
                "Exa anonymous rate limit reached. Try again later or use Exa with an API key."
                if provider == "exa_free" and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code == 429 else str(exc)[:300]
            ),
        }


def _exa_search_results(content: str, limit: int) -> list[dict[str, str]]:
    blocks = re.finditer(
        r"^Title: (?P<title>[^\n]*)\nURL: (?P<url>https?://[^\s]+)\s*\n"
        r"(?P<body>.*?)(?=^Title: [^\n]*\nURL: https?://|\Z)",
        content,
        re.MULTILINE | re.DOTALL,
    )
    results = []
    for block in blocks:
        body = block["body"]
        snippet = re.sub(r"^(Published|Author): [^\n]*\n", "", body, flags=re.MULTILINE)
        snippet = re.sub(r"^(Highlights|Text):\s*", "", snippet.strip())
        results.append({"title": block["title"], "url": block["url"], "snippet": snippet[:650]})
        if len(results) >= limit:
            break
    if content.strip() and not results and not re.fullmatch(
        r"no (?:search )?results(?: found)?[.!]?", content.strip(), re.IGNORECASE
    ):
        raise ValueError("Exa returned an unrecognized search result.")
    return results


async def call_anonymous_exa(
    tool: str, arguments: dict[str, Any], *, timeout: float
) -> str:
    response, _ = await _mcp_http_rpc(
        WEB_SEARCH_URLS["exa_free"], "tools/call", {"name": tool, "arguments": arguments}, timeout=timeout
    )
    result = response.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        details = response.get("error") or result or "Invalid response"
        raise ValueError(f"Exa: {str(details)[:220]}")
    return "\n".join(
        item["text"] for item in result.get("content", [])
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
    )


def _parse_mcp_http_json(resp: httpx.Response) -> dict[str, Any]:
    """Parse either plain JSON or Streamable-HTTP `data: {...}` SSE response."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        for line in resp.text.splitlines():
            s = line.strip()
            if s.startswith("data:"):
                payload = s[5:].strip()
                if payload:
                    try:
                        parsed = json.loads(payload)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        continue
        return {}
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


async def _mcp_http_rpc(
    url: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    auth_token: str = "",
    session_id: str | None = None,
    timeout: float = 15.0,
) -> tuple[dict[str, Any], str | None]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if auth_token:
        headers["Authorization"] = (
            auth_token if auth_token.lower().startswith("bearer ") else f"Bearer {auth_token}"
        )
    if session_id:
        headers["Mcp-Session-Id"] = session_id

    body: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": int(time.time() * 1000) % 1_000_000,
        "method": method,
    }
    if params is not None:
        body["params"] = params

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        new_sid = resp.headers.get("mcp-session-id") or session_id
        return _parse_mcp_http_json(resp), new_sid


async def _mcp_stdio_session(
    command: str,
    args: list[str],
    requests: list[dict[str, Any]],
    *,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    proc = await asyncio.create_subprocess_exec(
        command,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    responses: list[dict[str, Any]] = []
    try:
        for req in requests:
            line = (json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8")
            proc.stdin.write(line)
            await proc.stdin.drain()
            if "id" not in req:
                continue
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = await asyncio.wait_for(
                    proc.stdout.readline(),
                    timeout=max(0.5, deadline - time.monotonic()),
                )
                if not raw:
                    break
                text = raw.decode("utf-8", errors="ignore").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                    if isinstance(msg, dict) and msg.get("id") == req["id"]:
                        responses.append(msg)
                        break
                except json.JSONDecodeError:
                    continue
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except TimeoutError:
                proc.kill()
    return responses


async def probe_external_mcp_server(
    *,
    transport: str,
    url: str = "",
    command: str = "",
    args: list[str] | None = None,
    auth_token: str = "",
    allow_local: bool = True,
    timeout: float = 15.0,
) -> tuple[bool, list[dict[str, Any]], str]:
    """Connect to an external MCP server (HTTP or Stdio), initialize, and discover its tools."""
    t0 = time.perf_counter()
    try:
        if transport == "http":
            safe_url = validate_provider_base_url(url, allow_local=allow_local)
            _, sid = await _mcp_http_rpc(
                safe_url,
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "DeltaRAG", "version": "0.2.1"},
                },
                auth_token=auth_token,
                timeout=timeout,
            )
            list_res, _ = await _mcp_http_rpc(
                safe_url,
                "tools/list",
                {},
                auth_token=auth_token,
                session_id=sid,
                timeout=timeout,
            )
            raw_tools = (list_res.get("result") or {}).get("tools") or []
        else:
            if not command.strip():
                return False, [], "Stdio command is required."
            resps = await _mcp_stdio_session(
                command.strip(),
                args or [],
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "DeltaRAG", "version": "0.2.1"},
                        },
                    },
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                ],
                timeout=timeout,
            )
            list_res = resps[-1] if resps else {}
            raw_tools = (list_res.get("result") or {}).get("tools") or []

        tools: list[dict[str, Any]] = []
        for item in raw_tools:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            tools.append(
                {
                    "name": str(item["name"]),
                    "description": str(item.get("description") or ""),
                    "inputSchema": item.get("inputSchema")
                    or {"type": "object", "properties": {}},
                }
            )
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return True, tools, f"Connected · {len(tools)} tools ({ms:.0f}ms)"
    except Exception as exc:
        return False, [], str(exc)[:260]


async def call_external_mcp_tool(
    *,
    transport: str,
    url: str = "",
    command: str = "",
    args: list[str] | None = None,
    auth_token: str = "",
    tool_name: str,
    arguments: dict[str, Any],
    allow_local: bool = True,
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Invoke a tool on an external MCP server via JSON-RPC `tools/call`."""
    t0 = time.perf_counter()
    try:
        if transport == "http":
            safe_url = validate_provider_base_url(url, allow_local=allow_local)
            _, sid = await _mcp_http_rpc(
                safe_url,
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "DeltaRAG", "version": "0.2.1"},
                },
                auth_token=auth_token,
                timeout=timeout,
            )
            res, _ = await _mcp_http_rpc(
                safe_url,
                "tools/call",
                {"name": tool_name, "arguments": arguments},
                auth_token=auth_token,
                session_id=sid,
                timeout=timeout,
            )
        else:
            resps = await _mcp_stdio_session(
                command.strip(),
                args or [],
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "DeltaRAG", "version": "0.2.1"},
                        },
                    },
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": arguments},
                    },
                ],
                timeout=timeout,
            )
            res = resps[-1] if resps else {}

        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if "error" in res:
            return {"ok": False, "latency_ms": ms, "error": str(res["error"])}
        result_body = res.get("result") or {}
        return {
            "ok": True,
            "latency_ms": ms,
            "summary": f"MCP {tool_name} ({ms:.0f}ms)",
            "result": result_body,
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "error": str(exc)[:300],
        }


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


def parse_uploaded_skill_file(filename: str, raw_text: str) -> tuple[str, str, str]:
    """Parse an uploaded SKILL.md / .md / .txt / .json file into (name, description, prompt)."""
    stem = re.sub(r"\.[^.]+$", "", filename.strip()) or "custom-skill"
    cleaned = raw_text.strip()

    if filename.lower().endswith(".json"):
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                name = str(obj.get("name") or stem).strip()
                desc = str(obj.get("description") or "").strip()
                prompt = str(obj.get("prompt") or obj.get("instructions") or "").strip()
                if prompt:
                    return name, desc, prompt
        except json.JSONDecodeError:
            pass

    name = stem
    description = ""
    body = cleaned

    m = _FRONTMATTER_RE.match(cleaned)
    if m:
        try:
            meta = yaml.safe_load(m.group(1))
            if isinstance(meta, dict):
                if meta.get("name"):
                    name = str(meta["name"]).strip()
                if meta.get("description"):
                    description = str(meta["description"]).strip()
        except yaml.YAMLError:
            meta = None
        body = cleaned[m.end() :].strip()

    if not description:
        for line in body.splitlines():
            s = line.strip().lstrip("#").strip()
            if s:
                description = s[:140]
                break

    return name, description, body or cleaned
