"""Run the official MCP client against Studio's actual HTTP listener and both stores."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import httpx2
import pymupdf
import pytest
import pytest_asyncio
import uvicorn
from mcp import ClientSession, MCPError, types
from mcp.client.streamable_http import streamable_http_client

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def query_config(request, tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.backend = request.param
    cfg.storage.sqlite_path = str(tmp_path / "mcp.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.server.host = "127.0.0.1"
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.lab.async_ingest_pipeline = False
    if request.param == "sqlite":
        yield cfg
        return
    if os.getenv("DELTARAG_RUN_DOCKER_TESTS") != "1":
        pytest.skip("Enable real PostgreSQL with DELTARAG_RUN_DOCKER_TESTS=1")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    dsn = os.environ["DELTARAG_TEST_POSTGRES_DSN"]
    database = f"mcp_readonly_{uuid4().hex}"
    cfg.storage.postgres_dsn = make_conninfo(dsn, dbname=database)
    schema = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            async with await psycopg.AsyncConnection.connect(
                cfg.storage.postgres_dsn, autocommit=True
            ) as connection:
                await connection.execute(schema.read_text(encoding="utf-8"))
            yield cfg
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


@asynccontextmanager
async def studio_url(cfg):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        host, port = listener.getsockname()
        app = create_app(DeltaRAGService(cfg))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Studio did not start")
                    await asyncio.sleep(0.01)
            yield f"http://{host}:{port}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=15)


def handbook_pdf(marker):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text(
            (50, 70), "Cover sheet listing the handbook editors and the publication information.",
        )
        pdf.new_page().insert_text(
            (50, 70), f"Orchid checkpoint {marker} sets the approval procedure for the operations group.",
        )
        return pdf.tobytes()


async def upload_handbook(rest, marker, valid_from):
    response = await rest.post(
        "/api/v1/collections/default/documents/upsert-file",
        data={"external_id": "handbook.pdf", "title": "Operations handbook", "valid_from": valid_from},
        files={"file": ("handbook.pdf", handbook_pdf(marker), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()


@asynccontextmanager
async def query_client(url, key, *, event_hooks=None):
    async with (
        httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {key}"}, trust_env=False, event_hooks=event_hooks,
        ) as http,
        streamable_http_client(f"{url}/mcp", http_client=http) as (read, write),
        ClientSession(read, write, read_timeout_seconds=10) as client,
    ):
        initialized = await client.initialize()
        assert initialized.server_info.name == "DeltaRAG"
        yield client


def tool_text(result, *, denied=False):
    assert isinstance(result, types.CallToolResult)
    assert result.is_error == denied, result.content
    content, = result.content
    assert isinstance(content, types.TextContent)
    return content.text


async def test_mcp_readonly_query_over_streamable_http(query_config):
    keys = "/api/v1/workspaces/default/api-keys"
    async with studio_url(query_config) as url, httpx.AsyncClient(
        base_url=url, trust_env=False, timeout=20,
    ) as rest:
        register = await rest.post("/api/v1/auth/register", json={
            "email": "owner@example.test", "username": "owner", "password": "local-test-password",
        })
        assert register.status_code == 200, register.status_code
        rest.headers["Authorization"] = f"Bearer {register.json()['token']}"
        workspace = await rest.post("/api/v1/tenants", json={"name": "Second workspace"})
        assert workspace.is_success, workspace.text
        other = workspace.json()
        foreign_collection = f"{other['slug']}-kb"
        switch = "/api/v1/auth/switch-tenant"
        assert (await rest.post(switch, json={"tenant_id": other["tenant_id"]})).is_success
        seeded = await rest.post(f"/api/v1/collections/{foreign_collection}/documents/upsert-text", json={
            "external_id": "other-note.md",
            "content": "Jasmine checkpoint records the procedure for the operations team in the second workspace.",
        })
        assert seeded.is_success, seeded.text
        assert (await rest.post(switch, json={"tenant_id": "default"})).is_success

        old = await upload_handbook(rest, "COPPER", "2020-01-01T00:00:00+00:00")
        new = await upload_handbook(rest, "SILVER", "2021-01-01T00:00:00+00:00")
        assert old["lineage_id"] == new["lineage_id"]
        assert (old["version"], new["version"]) == (1, 2)

        async def issue(name, scopes, *, workspace_id="default"):
            response = await rest.post(
                f"/api/v1/workspaces/{workspace_id}/api-keys", json={"name": name, "scopes": scopes},
            )
            assert response.is_success, response.status_code
            return response.json()

        current_key = await issue("Current queries", ["search:read"])
        history_key = await issue("Current and historical queries", ["search:read", "time_travel:read"])
        foreign_key = await issue("Second workspace queries", ["search:read"], workspace_id=other["tenant_id"])
        foreign = {"query": "Jasmine checkpoint", "collection": foreign_collection}
        async with query_client(url, foreign_key["plaintext"]) as client:
            result = json.loads(tool_text(await client.call_tool("search_latest", foreign)))
            assert any("Jasmine checkpoint" in row["context_envelope"] for row in result["results"])
        query = {"query": "Orchid checkpoint", "lineage_ids": [new["lineage_id"]]}
        latest = {**query, "collection": "default"}
        past = {**query, "at_time": "2020-06-01T00:00:00+00:00"}

        def cite(result, version, marker):
            rows = json.loads(tool_text(result))["results"]
            other_marker = "COPPER" if marker == "SILVER" else "SILVER"
            assert all(other_marker not in row["context_envelope"] for row in rows)
            hit = next(row for row in rows if marker in row["context_envelope"])
            assert hit["version"] == version
            assert (hit["collection"], hit["doc_title"], hit["lineage_id"]) == (
                "default", "Operations handbook", new["lineage_id"],
            )
            return hit.get("page_num")

        async with query_client(url, current_key["plaintext"]) as client:
            tools = (await client.list_tools()).tools
            assert {"search_latest", "time_travel_search"} <= {tool.name for tool in tools}
            assert cite(await client.call_tool("search_latest", latest), 2, "SILVER") == 2
            denied = await client.call_tool("time_travel_search", {**past, "collection": "default"})
            assert tool_text(denied, denied=True)

        statuses = []

        async def record_status(response):
            statuses.append(response.status_code)

        async with query_client(
            url, history_key["plaintext"], event_hooks={"response": [record_status]},
        ) as client:
            for tool, args in (
                ("search_latest", foreign),
                ("time_travel_search", {**past, "collections": ["default", foreign_collection]}),
            ):
                denied = await client.call_tool(tool, args)
                assert tool_text(denied, denied=True)

            doc = {"collection": "default", "external_id": "handbook.pdf"}
            denied = await client.call_tool("upsert_document", {**doc, "content": "New handbook text."})
            assert tool_text(denied, denied=True)
            for purge in (False, True):
                denied = await client.call_tool("delete_document", {**doc, "hard_delete": purge})
                assert tool_text(denied, denied=True)

            assert cite(await client.call_tool("search_latest", latest), 2, "SILVER") == 2
            history_pages = [
                cite(await client.call_tool("time_travel_search", {**past, **target}), 1, "COPPER")
                for target in ({"collection": "default"}, {"collections": ["default"]})
            ]

            revoked = await rest.delete(f"{keys}/{history_key['key']['key_id']}")
            assert revoked.is_success and revoked.json() == {"revoked": True}
            # Unlike tool-level denials, a revoked credential fails before JSON-RPC dispatch.
            before = len(statuses)
            with pytest.raises(MCPError):
                await client.call_tool("search_latest", latest)
            assert statuses[before:] == [401]

        assert history_pages == [2, 2]
