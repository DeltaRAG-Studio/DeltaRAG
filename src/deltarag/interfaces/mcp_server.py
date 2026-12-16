from __future__ import annotations

import argparse
import asyncio
import json
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Annotated

import uvicorn

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
    from mcp.server.mcpserver.context import Context
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError

from fastapi import HTTPException
from pydantic import Field

from deltarag import __version__
from deltarag.config import load_config
from deltarag.directory_binding import CommitPendingError, bound_target
from deltarag.engine.demo_mode import enforce_demo_rate_limit, reject_in_demo_mode
from deltarag.engine.evidence_gap import evidence_gaps, gap_notice
from deltarag.engine.query_media import (
    QueryAttachment,
    QueryMedia,
    decode_query_media,
    search_attachment_queries,
)
from deltarag.engine.search_evidence import (
    SearchEvidence,
    retrieval_health_payload,
    score_kind,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.web_fetch import execute_web_fetch
from deltarag.interfaces.catalog_listing import (
    list_collection_files,
    list_workspace_collections,
)
from deltarag.interfaces.mcp_access import MCP_TOOL_SCOPES, authorize_mcp_tool
from deltarag.interfaces.mcp_routed_output import routed_tool_payload
from deltarag.interfaces.request_tenant import scoped_mcp_call
from deltarag.models import (
    ConcurrencyConflictError,
    FusionMode,
    PublicationStatus,
    RetrievalRouteMode,
    RoutedSearchRequest,
    SearchHealth,
    SearchLatencyMode,
    SearchTemporalMode,
)
from deltarag.retrieval_budget import QueryBudgetError, SearchBusyError, check_query

#: A failed call starts with one of these, then `: `, then a sentence for the model to read.
#: The code tells a caller what to do next: retry, resolve the name, fix the arguments, or stop
#: and ask for a credential. Keeping the sentence after it means a model needs no parser.
ERROR_CODES = (
    "budget_exhausted",     # query budget or rate limit spent: retry later
    "search_busy",          # concurrent search refusal: retry shortly
    "not_found",            # unknown knowledge base or document: resolve with list_collections
    "unauthorized",         # missing or invalid workspace API key
    "forbidden",            # key lacks the scope, or a host path was sent over HTTP
    "conflict",             # the caller's expected version is no longer current
    "commit_pending",       # the vault file changed and the version commit did not finish
    "invalid_argument",     # rejected parameter, timestamp or collection selector
    "request_rejected",     # any other refusal raised while authorizing the call
)

_HTTP_ERROR_CODES = {
    400: "invalid_argument",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "invalid_argument",
}


def _tool_error(exc: Exception) -> ToolError:
    """Name the failure class in front of the message a caller can act on.

    The text is `code: message`, so a client branches on the first token while a model still
    reads a sentence. `KeyError` carries its message in `args`, because `str()` on it would add
    quotes around text that is already a finished sentence.
    """
    if isinstance(exc, QueryBudgetError):
        return ToolError(f"budget_exhausted: {exc}")
    if isinstance(exc, SearchBusyError):
        return ToolError(f"search_busy: {exc}")
    if isinstance(exc, KeyError):
        return ToolError(f"not_found: {exc.args[0] if exc.args else 'not found'}")
    if isinstance(exc, CommitPendingError):
        return ToolError(f"commit_pending: {exc}")
    if isinstance(exc, ConcurrencyConflictError):
        return ToolError(f"conflict: {exc}")
    if isinstance(exc, HTTPException):
        code = _HTTP_ERROR_CODES.get(exc.status_code, "request_rejected")
        return ToolError(f"{code}: {exc.detail}")
    return ToolError(f"invalid_argument: {exc}")


def _tool_call(func):
    """Bind one tool call's tenant lifetime and report every anticipated failure as `ToolError`.

    The MCP SDK turns any exception it does not recognise into a crash result whose text is
    only `Error executing tool <name>`, so the actionable message never reaches the caller.
    Everything these tools can anticipate is therefore mapped explicitly - budget and concurrency
    refusals, an unknown knowledge base, a rejected timestamp or argument, and a denied workspace
    scope - each behind a code from `ERROR_CODES`. An unexpected exception is left alone on
    purpose: it is a bug, and the server should log it with its traceback.
    """

    @wraps(func)
    async def run(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except (
            QueryBudgetError, SearchBusyError, KeyError, HTTPException, ValueError,
            CommitPendingError, ConcurrencyConflictError,
        ) as exc:
            raise _tool_error(exc) from exc

    return scoped_mcp_call(run)


mcp = _MCPServer(
    "DeltaRAG",
    instructions=(
        f"DeltaRAG v{__version__} is an LLM-free incremental multimodal RAG engine with "
        "three-partition bi-temporal isolation (Active / Staged / History). Start with "
        "`list_collections`, then `list_files`, to resolve the `collection` name and document "
        "identifiers every other tool accepts. Read current authoritative facts with "
        "`search_latest` (0% stale/future contamination), or `routed_search` to reach one "
        "document through its outline. Audit history with `time_travel_search` (`at_time` valid "
        "time x `as_known_at` tx time), `compare_versions` (zero-vector Merkle TOC + SPLIT/MERGE "
        "DAG diffs) and `browse_doc_tree`. Write with `upsert_document` and `delete_document`, and "
        "use `web_fetch` for public pages. A failed call returns an error result shaped "
        "`code: message`, for example `not_found: Collection 'kb' not found. Call "
        "list_collections ...`, so the reason is actionable without parsing prose."
    ),
)

app_service: ContextVar[DeltaRAGService | None] = ContextVar("mcp_app_service", default=None)
_service: DeltaRAGService | None = None
_service_lock = asyncio.Lock()


async def _get_service() -> DeltaRAGService:
    global _service
    if bound := app_service.get():
        return bound
    if _service is not None:
        return _service
    async with _service_lock:
        if _service is None:
            service = DeltaRAGService(load_config())
            await service.start()
            _service = service
        return _service


@mcp.tool()
@_tool_call
async def web_fetch(url: str, ctx: Context | None = None) -> str:
    """Fetch the readable text of a public HTTP(S) page with the configured provider."""
    svc = await _get_service()
    if svc.cfg.demo.enabled:
        return json.dumps(
            {"ok": False, "error": "Web fetch is disabled in online demo mode."},
            ensure_ascii=False,
        )
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["web_fetch"][0],
    )
    result = await execute_web_fetch(await svc.read_shared_web_fetch_config(), url)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
@_tool_call
async def upsert_document(
    collection: str = "default",
    external_id: str = "",
    content: str | None = None,
    file_path: str | None = None,
    title: str | None = None,
    valid_from: str | None = None,
    valid_to: str | None = None,
    async_embed: bool = False,
    publication_status: PublicationStatus | None = None,
    expected_version: int = 0,
    ctx: Context | None = None,
) -> str:
    """Incrementally ingest or update a document (inline text/Markdown or local file path).

    Formal libraries require explicit published status and valid_from. Never infer confirmation.
    Uses BLAKE3 exact-hash diffing (0 LLM ingestion cost). Pass a future ISO-8601 `valid_from`
    to stage future-effective policies cleanly into `chunks_staged` without polluting current search.
    """
    svc = await _get_service()
    reject_in_demo_mode(svc, "Document ingestion")
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["upsert_document"][0], [collection], host_file=bool(file_path),
    )
    vf = datetime.fromisoformat(valid_from) if valid_from else None
    vt = datetime.fromisoformat(valid_to) if valid_to else None

    if file_path:
        p = Path(file_path)
        receipt = await svc.upsert_file(
            collection_name=collection,
            external_id=external_id or p.name,
            file_path=p,
            title=title or p.stem,
            publication_status=publication_status,
            valid_from=vf,
            valid_to=vt,
            async_embed=async_embed,
            expect_version=expected_version or None,
        )
    elif content:
        if not external_id:
            raise ValueError("`external_id` is required when upserting inline `content`.")
        receipt = await svc.upsert_text(
            collection_name=collection,
            external_id=external_id,
            text_content=content,
            title=title or external_id,
            publication_status=publication_status,
            valid_from=vf,
            valid_to=vt,
            async_embed=async_embed,
            expect_version=expected_version or None,
        )
    else:
        raise ValueError("Provide either `file_path` or `content`.")
    return receipt.model_dump_json(indent=2)


@mcp.tool()
@_tool_call
async def delete_document(
    collection: str = "default",
    external_id: str = "",
    hard_delete: bool = False,
    remove_file: bool = False,
    ctx: Context | None = None,
) -> str:
    """Delete a document from the active knowledge base with zero ghost residue.

    By default (`hard_delete=False`), active chunks are atomically archived to cold history for time-travel audits.
    Set `hard_delete=True` for permanent compliance purge (including unreferenced CAS images).
    """
    svc = await _get_service()
    reject_in_demo_mode(svc, "Document deletion")
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["delete_document"][int(hard_delete)], [collection],
    )
    receipt = await svc.delete_document(
        collection_name=collection,
        external_id=external_id,
        hard_delete=hard_delete,
    )
    removed = False
    if hard_delete and remove_file:
        target = bound_target(svc.cfg, collection, external_id)
        if target is not None and target.is_file():
            target.unlink()
            removed = True
    payload = json.loads(receipt.model_dump_json())
    payload["file_removed"] = removed
    return json.dumps(payload, indent=2)


@mcp.tool()
@_tool_call
async def search_latest(
    query: str = "",
    collection: str = "default",
    collections: list[str] | None = None,
    lineage_ids: list[str] | None = None,
    image_path: str | None = None,
    top_k: Annotated[int, Field(ge=1, le=50)] = 5,
    mode: str = "accurate",
    fusion_mode: FusionMode | None = None,
    tree_boost: bool = True,
    min_score: float | None = None,
    max_per_doc: int | None = None,
    attachments: list[QueryAttachment] | None = None,
    ctx: Context | None = None,
) -> str:
    """Search strictly against CURRENT active knowledge (0% superseded/future contamination).

    Supports federated multi-collection search (`collections=["kb1", "kb2"]`) and
    document-scoped filtering (`lineage_ids=[...]`, accepting either lineage_id or external_id).
    Optional `max_per_doc` limits repeated documents. Use `min_score` only with an evaluated
    score scale. Without it, the tool abstains only when it finds no candidates.
    For HTTP, supply files as attachments with filename and data_base64. Images and visual
    document regions can be searched directly, with optional text. Total decoded size is 6 MiB.
    """
    svc = await _get_service()
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["search_latest"][0], collections or [collection], host_file=bool(image_path),
    )
    check_query(query)
    if image_path and attachments:
        raise ValueError("Use attachments or a local image_path in one request.")
    media = await decode_query_media(svc.parser, attachments)
    if image_path:
        media = QueryMedia(images=(Path(image_path).read_bytes(),))
    lat_mode = "fast" if mode == "fast" else "accurate"
    f_mode = fusion_mode or svc.cfg.engine.default_fusion_mode

    evidence = SearchEvidence(max(1, top_k), min_score=min_score, max_per_doc=max_per_doc)

    if collections or attachments:
        health = SearchHealth()
        merged_hits, elapsed_ms, searched_cols = await search_attachment_queries(
            svc, media,
            collection_names=collections or [collection],
            query=query,
            temporal_mode="latest",
            latency_mode=lat_mode,
            fusion_mode=f_mode,
            tree_boost_enabled=tree_boost,
            top_k=evidence.candidate_limit,
            lineage_ids=lineage_ids,
            health=health,
        )
        merged_hits, report = evidence.select(merged_hits)
        return json.dumps(
            {
                **report,
                "collections": searched_cols,
                "temporal_mode": "latest",
                "fusion_mode": f_mode,
                "filtered_files": len(lineage_ids or []),
                "elapsed_ms": elapsed_ms,
                "retrieval_health": retrieval_health_payload(health),
                "results": [
                    {
                        "collection": col_name,
                        "lineage_id": h.chunk.lineage_id,
                        "score": h.final_score,
                        "score_kind": score_kind(h, f_mode),
                        "tree_prior_score": h.tree_prior_score,
                        "doc_title": h.chunk.doc_title,
                        "external_id": h.chunk.external_id,
                        "version": h.chunk.version,
                        "status": h.chunk.status,
                        "section_path": h.chunk.section_path,
                        "page_num": h.chunk.page_num,
                        "modality": h.chunk.modality,
                        "blob_uri": h.chunk.blob_uri,
                        "cross_refs": [xr.model_dump() for xr in h.cross_refs],
                        "context_envelope": h.context_envelope,
                        **(
                            {"definitions": [item.model_dump() for item in h.definitions]}
                            if h.definitions
                            else {}
                        ),
                    }
                    for col_name, h in merged_hits
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    res = await svc.search(
        collection_name=collection,
        query=query,
        image_bytes=media.images[0] if media.images else None,
        temporal_mode="latest",
        latency_mode=lat_mode,
        fusion_mode=f_mode,
        tree_boost_enabled=tree_boost,
        top_k=evidence.candidate_limit,
        lineage_ids=lineage_ids,
    )
    selected, report = evidence.select([(res.collection, hit) for hit in res.hits])
    return json.dumps(
        {
            **report,
            "collection": res.collection,
            "temporal_mode": res.temporal_mode,
            "fusion_mode": res.fusion_mode,
            "index_freshness": res.index_freshness,
            "retrieval_health": {
                "result_status": res.result_status,
                "vector_readiness": res.vector_readiness,
                "channels": res.channels.model_dump(),
                "degradations": [d.model_dump() for d in res.degradations],
                "counts": res.chunk_counts,
            },
            "timings_ms": res.timings.model_dump(),
            "results": [
                {
                    "collection": res.collection,
                    "lineage_id": h.chunk.lineage_id,
                    "score": h.final_score,
                    "score_kind": score_kind(h, f_mode),
                    "tree_prior_score": h.tree_prior_score,
                    "doc_title": h.chunk.doc_title,
                    "external_id": h.chunk.external_id,
                    "version": h.chunk.version,
                    "status": h.chunk.status,
                    "section_path": h.chunk.section_path,
                    "page_num": h.chunk.page_num,
                    "modality": h.chunk.modality,
                    "blob_uri": h.chunk.blob_uri,
                    "cross_refs": [xr.model_dump() for xr in h.cross_refs],
                    "context_envelope": h.context_envelope,
                    **(
                        {"definitions": [item.model_dump() for item in h.definitions]}
                        if h.definitions
                        else {}
                    ),
                }
                for _, h in selected
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
@_tool_call
async def routed_search(
    query: str = "",
    collection: str = "default",
    route_mode: RetrievalRouteMode = "auto",
    lineage_id: str | None = None,
    external_id: str | None = None,
    lineage_ids: list[str] | None = None,
    section_path: str = "",
    temporal_mode: SearchTemporalMode = "latest",
    latency_mode: SearchLatencyMode = "accurate",
    fusion_mode: FusionMode | None = None,
    tree_boost_enabled: bool = True,
    historical_tree_boost: bool | None = None,
    version_a: int | None = None,
    version_b: int | None = None,
    at_time: datetime | None = None,
    at_tx_time: datetime | None = None,
    top_k: int = 5,
    max_drilldown_sections: int = 2,
    max_section_chunks: int = 12,
    intent_routing: bool | None = None,
    outline_rerank: bool | None = None,
    attachments: list[QueryAttachment] | None = None,
    ctx: Context | None = None,
) -> str:
    """Retrieve evidence via hybrid search, versioned outline drilldown, or both.

    Auto blends long single-document queries. Set intent_routing to try separate
    body and outline routing for text queries with a single document selector.
    Set outline_rerank for optional model-selected, source-verified chapter citations.
    Specify an exact section_path with a document selector to drill into that branch.
    at_time and at_tx_time select business time and recorded-as-of time respectively.
    Accepts text from attachments and one visual in hybrid or blended mode. Use search_latest
    or time_travel_search to search multiple images or document figures together.
    """
    svc = await _get_service()
    request = ctx.request_context.request if ctx is not None else None
    await authorize_mcp_tool(svc, request, MCP_TOOL_SCOPES["routed_search"][0], [collection])
    check_query(query)
    if request is not None:
        enforce_demo_rate_limit(svc, request, bucket="search")
    media = await decode_query_media(svc.parser, attachments)
    if len(media.images) > 1:
        raise ValueError("Routed search accepts one visual. Use search_latest or time_travel_search for multiple visuals.")
    result = await svc.routed_search(
        collection_name=collection,
        image_bytes=media.images[0] if media.images else None,
        request=RoutedSearchRequest(
            query=media.with_query(query),
            route_mode=route_mode,
            **({"intent_routing": intent_routing} if intent_routing is not None else {}),
            **({"outline_rerank": outline_rerank} if outline_rerank is not None else {}),
            lineage_id=lineage_id,
            external_id=external_id,
            lineage_ids=lineage_ids,
            section_path=section_path,
            temporal_mode=temporal_mode,
            latency_mode=latency_mode,
            fusion_mode=fusion_mode,
            tree_boost_enabled=tree_boost_enabled,
            historical_tree_boost=(
                svc.cfg.lab.historical_tree_boost_default
                if historical_tree_boost is None
                else historical_tree_boost
            ),
            version_a=version_a,
            version_b=version_b,
            at_time=at_time,
            at_tx_time=at_tx_time,
            top_k=top_k,
            max_drilldown_sections=max_drilldown_sections,
            max_section_chunks=max_section_chunks,
        ),
    )
    return json.dumps(routed_tool_payload(collection, result), ensure_ascii=False)


@mcp.tool()
@_tool_call
async def time_travel_search(
    query: str,
    at_time: str,
    collection: str = "default",
    collections: list[str] | None = None,
    lineage_ids: list[str] | None = None,
    as_known_at: str | None = None,
    top_k: Annotated[int, Field(ge=1, le=50)] = 5,
    historical_tree_boost: bool | None = None,
    attachments: list[QueryAttachment] | None = None,
    ctx: Context | None = None,
) -> str:
    """True Bi-Temporal Search: query knowledge valid at `at_time` (ISO-8601 business time).

    Supports multi-collection search (`collections`) and file-scoped filtering (`lineage_ids`),
    plus optional `as_known_at` transaction audit time and `historical_tree_boost` ranking.
    Accepts base64 attachments with the same format as search_latest. Use an empty query for image-only search.
    """
    svc = await _get_service()
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["time_travel_search"][0], collections or [collection],
    )
    check_query(query)
    ts_v = datetime.fromisoformat(at_time)
    ts_tx = datetime.fromisoformat(as_known_at) if as_known_at else None
    if collections or attachments:
        health = SearchHealth()
        media = await decode_query_media(svc.parser, attachments)
        merged_hits, elapsed_ms, searched_cols = await search_attachment_queries(
            svc, media,
            collection_names=collections or [collection],
            query=query,
            temporal_mode="point_in_time",
            latency_mode="accurate",
            at_time=ts_v,
            at_tx_time=ts_tx,
            historical_tree_boost=historical_tree_boost,
            top_k=top_k,
            lineage_ids=lineage_ids,
            health=health,
        )
        return json.dumps(
            {
                "collections": searched_cols,
                "at_time": ts_v.isoformat(),
                **(gap_notice(evidence_gaps(query, (h for _, h in merged_hits)))
                   if svc.cfg.lab.historical_evidence_warnings and not attachments else {}),
                "as_known_at": ts_tx.isoformat() if ts_tx else None,
                "elapsed_ms": elapsed_ms,
                "retrieval_health": retrieval_health_payload(health),
                "results": [
                    {
                        "collection": col_name,
                        "lineage_id": h.chunk.lineage_id,
                        "score": h.final_score,
                        "doc_title": h.chunk.doc_title,
                        "version": h.chunk.version,
                        "page_num": h.chunk.page_num,
                        "modality": h.chunk.modality,
                        "blob_uri": h.chunk.blob_uri,
                        "status": h.chunk.status,
                        "valid_from": h.chunk.valid_from.isoformat(),
                        "valid_to": h.chunk.valid_to.isoformat() if h.chunk.valid_to else None,
                        "tx_from": h.chunk.tx_from.isoformat() if h.chunk.tx_from else None,
                        "tx_to": h.chunk.tx_to.isoformat() if h.chunk.tx_to else None,
                        "context_envelope": h.context_envelope,
                        **(
                            {"definitions": [item.model_dump() for item in h.definitions]}
                            if h.definitions
                            else {}
                        ),
                    }
                    for col_name, h in merged_hits
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    res = await svc.search(
        collection_name=collection,
        query=query,
        temporal_mode="point_in_time",
        latency_mode="accurate",
        at_time=ts_v,
        at_tx_time=ts_tx,
        historical_tree_boost=historical_tree_boost,
        top_k=top_k,
        lineage_ids=lineage_ids,
    )
    return json.dumps(
        {
            "collection": res.collection,
            **gap_notice(res.evidence_gaps),
            "at_time": ts_v.isoformat(),
            "as_known_at": ts_tx.isoformat() if ts_tx else None,
            "timings_ms": res.timings.model_dump(),
            "results": [
                {
                    "collection": res.collection,
                    "lineage_id": h.chunk.lineage_id,
                    "score": h.final_score,
                    "doc_title": h.chunk.doc_title,
                    "version": h.chunk.version,
                    "page_num": h.chunk.page_num,
                    "status": h.chunk.status,
                    "valid_from": h.chunk.valid_from.isoformat(),
                    "valid_to": h.chunk.valid_to.isoformat() if h.chunk.valid_to else None,
                    "tx_from": h.chunk.tx_from.isoformat() if h.chunk.tx_from else None,
                    "tx_to": h.chunk.tx_to.isoformat() if h.chunk.tx_to else None,
                    "context_envelope": h.context_envelope,
                    **(
                        {"definitions": [item.model_dump() for item in h.definitions]}
                        if h.definitions
                        else {}
                    ),
                }
                for h in res.hits
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
@_tool_call
async def compare_versions(
    external_id: str,
    collection: str = "default",
    version_a: int | None = None,
    version_b: int | None = None,
    ctx: Context | None = None,
) -> str:
    """Compare two versions via zero-vector Merkle TOC Tree Diff + Evolution DAG (MODIFIED/SPLIT/MERGE)."""
    svc = await _get_service()
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["compare_versions"][0], [collection],
    )
    diff = await svc.compare_versions(
        collection_name=collection,
        external_id=external_id,
        version_a=version_a,
        version_b=version_b,
    )
    return diff.model_dump_json(indent=2)


@mcp.tool()
@_tool_call
async def browse_doc_tree(
    external_id: str,
    collection: str = "default",
    version: int | None = None,
    section_path: str = "",
    at_time: datetime | None = None,
    as_known_at: datetime | None = None,
    ctx: Context | None = None,
) -> str:
    """Browse a document tree by version or by the same timestamps used in time_travel_search."""
    svc = await _get_service()
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["browse_doc_tree"][0], [collection],
    )
    tree_data = await svc.browse_doc_tree(
        collection_name=collection,
        external_id=external_id,
        version=version,
        section_path=section_path,
        at_time=at_time,
        at_tx_time=as_known_at,
    )
    return json.dumps(tree_data, ensure_ascii=False, indent=2)


@mcp.tool()
@_tool_call
async def list_collections(ctx: Context | None = None) -> str:
    """List the knowledge bases this credential may read inside its own workspace.

    Discovery only: returns names, descriptions and chunk/document counters. Pass a returned
    `name` to `list_files` for its documents, or to any search tool as `collection`. Entries
    hidden by a per-knowledge-base access grant are omitted, and other workspaces are never
    listed.
    """
    svc = await _get_service()
    access = await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["list_collections"][0],
    )
    listing = await list_workspace_collections(
        svc, access["tenant_id"], access.get("key_actor") or access.get("user"),
    )
    return json.dumps(listing, ensure_ascii=False, indent=2)


@mcp.tool()
@_tool_call
async def list_files(
    collection: str = "default",
    include_deleted: bool = False,
    limit: int = 100,
    offset: int = 0,
    ctx: Context | None = None,
) -> str:
    """List the documents in one knowledge base, newest revision first.

    Returns each document's `external_id`, `lineage_id`, `title` and current version, which are
    the identifiers accepted by `browse_doc_tree`, `compare_versions` and the `lineage_ids`
    filter of the search tools. `include_deleted` also returns archived documents. `total` is the
    full count, so `limit`/`offset` can page through large libraries.
    """
    svc = await _get_service()
    await authorize_mcp_tool(
        svc, ctx.request_context.request if ctx else None,
        MCP_TOOL_SCOPES["list_files"][0], [collection],
    )
    listing = await list_collection_files(
        svc, collection, include_deleted=include_deleted, limit=limit, offset=offset,
    )
    return json.dumps(listing, ensure_ascii=False, indent=2)


def main() -> None:
    parser = argparse.ArgumentParser(description="DeltaRAG MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        if args.transport == "sse":
            app = mcp.sse_app()
        else:
            from deltarag.interfaces.mcp_http_transport import create_standalone_http_app

            config = load_config()
            config.server.host = args.host
            app = create_standalone_http_app(config)
        uvicorn.run(app, host=args.host, port=args.port, proxy_headers=False)



if __name__ == "__main__":
    main()
