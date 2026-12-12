"""The MCP surface an outside agent sees: its tool inventory, its advertised version, and the
shape of a failed call.

An agent discovers DeltaRAG through three strings only - the tool list, the `instructions`
header, and the error text of a failed call. Each of them drifted once, so each is pinned here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from deltarag import __version__
from deltarag.interfaces import mcp_server
from deltarag.retrieval_budget import QueryBudgetError, SearchBusyError

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_TOOLS = {
    "browse_doc_tree",
    "compare_versions",
    "delete_document",
    "list_collections",
    "list_files",
    "routed_search",
    "search_latest",
    "time_travel_search",
    "upsert_document",
    "web_fetch",
}


async def test_tool_inventory_matches_the_documented_surface():
    tools = {tool.name for tool in await mcp_server.mcp.list_tools()}
    assert tools == EXPECTED_TOOLS


async def test_instructions_advertise_the_running_version():
    instructions = mcp_server.mcp.instructions or ""
    assert f"v{__version__}" in instructions
    # Every tool an agent may call should be discoverable from the header alone.
    for name in EXPECTED_TOOLS:
        assert f"`{name}`" in instructions


@pytest.mark.parametrize("readme", sorted(path.name for path in ROOT.glob("README*.md")))
def test_readme_diagram_states_the_real_tool_count(readme: str):
    text = (ROOT / readme).read_text(encoding="utf-8")
    match = re.search(r"MCP Server \((\d+)", text)
    assert match, f"{readme} no longer labels its MCP node"
    assert int(match.group(1)) == len(EXPECTED_TOOLS), readme


async def _raise(exc: Exception) -> None:
    raise exc


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (KeyError("Collection 'kb' not found."), "not_found: Collection 'kb' not found."),
        (
            ValueError("Provide `file_path` or `content`."),
            "invalid_argument: Provide `file_path` or `content`.",
        ),
        (QueryBudgetError("Query exceeds 60 req/min."), "budget_exhausted: Query exceeds 60 req/min."),
        (SearchBusyError("Search is busy."), "search_busy: Search is busy."),
        (HTTPException(status_code=401, detail="Key required."), "unauthorized: Key required."),
        (HTTPException(status_code=403, detail="Denied."), "forbidden: Denied."),
        (HTTPException(status_code=422, detail="Name it."), "invalid_argument: Name it."),
        (HTTPException(status_code=500, detail="Unexpected."), "request_rejected: Unexpected."),
    ],
)
async def test_anticipated_failures_keep_their_message(exc: Exception, expected: str):
    """Anything the SDK would flatten into `Error executing tool <name>` must arrive as text."""
    wrapped = mcp_server._tool_call(_raise)
    with pytest.raises(mcp_server.ToolError) as failure:
        await wrapped(exc)
    assert str(failure.value).startswith(expected)
    assert str(failure.value).split(":", 1)[0] in mcp_server.ERROR_CODES


async def test_unknown_http_rejection_still_reports_a_listed_code():
    wrapped = mcp_server._tool_call(_raise)
    with pytest.raises(mcp_server.ToolError) as failure:
        await wrapped(HTTPException(status_code=418, detail="Teapot."))
    assert str(failure.value) == "request_rejected: Teapot."


async def test_unexpected_failures_stay_crashes():
    """A bug is still a crash, so the server logs a traceback instead of calling it anticipated."""
    wrapped = mcp_server._tool_call(_raise)
    with pytest.raises(RuntimeError):
        await wrapped(RuntimeError("boom"))
