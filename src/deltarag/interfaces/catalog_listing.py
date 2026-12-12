"""Catalogue listing shared by the built-in MCP tools and their HTTP equivalents.

Both surfaces answer the same questions - which knowledge bases may this credential read, and
what documents does one knowledge base hold - so the scoping rules live here once: a listing is
always limited to the caller's own workspace and to the knowledge bases that caller may read.
"""

from __future__ import annotations

from typing import Any

from deltarag.engine.service import DeltaRAGService

MAX_LISTING_LIMIT = 1000


async def list_workspace_collections(
    svc: DeltaRAGService,
    tenant_id: str,
    actor: dict[str, Any] | None,
) -> dict[str, Any]:
    """List readable knowledge bases of one workspace.

    `actor` is the signed-in user or the API key owner. `None` means the deployment has no
    accounts yet, where the tenant filter alone is the whole rule.
    """
    scoped = [col for col in await svc.list_collections() if col.tenant_id == tenant_id]
    if actor is not None and scoped:
        readable = set(await svc.rbac.readable_collection_names(actor, scoped))
        scoped = [col for col in scoped if col.name in readable]
    collections = [
        {
            "name": col.name,
            "description": col.description,
            "document_count": col.document_count,
            "active_chunks": col.active_chunks,
            "staged_chunks": col.staged_chunks,
            "history_chunks": col.history_chunks,
            "embed_model": col.embed_model,
            "embedding_dim": col.embedding_dim,
            "requires_vision": col.requires_vision,
            "formal_only": col.formal_only,
            "created_at": col.created_at.isoformat(),
        }
        for col in scoped
    ]
    return {"total": len(collections), "collections": collections}


async def list_collection_files(
    svc: DeltaRAGService,
    collection: str,
    *,
    include_deleted: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """List one knowledge base's documents, newest revision first.

    Raises `KeyError` when the knowledge base does not exist, so each caller can map that to its
    own error shape (`404` over HTTP, an errored tool result over MCP). The message names the
    rejected value and the tool that resolves it, because a caller that mistyped a knowledge base
    name has nothing else to act on.
    """
    if await svc.get_collection(collection) is None:
        raise KeyError(
            f"Collection '{collection}' not found. Call list_collections to see the knowledge "
            "bases this credential may read."
        )
    documents = await svc.list_documents(collection, include_deleted=include_deleted)
    start = max(0, offset)
    page = documents[start:start + max(1, min(limit, MAX_LISTING_LIMIT))]
    return {
        "collection": collection,
        "total": len(documents),
        "offset": start,
        "returned": len(page),
        "include_deleted": include_deleted,
        "files": [
            {
                "external_id": doc.external_id,
                "lineage_id": doc.lineage_id,
                "title": doc.title,
                "source_format": doc.source_format,
                "current_version": doc.current_version,
                "active_text_chunks": doc.active_text_chunks,
                "active_visual_chunks": doc.active_visual_chunks,
                "staged_chunks": doc.staged_chunks,
                "is_deleted": doc.is_deleted,
                "updated_at": doc.updated_at.isoformat(),
            }
            for doc in page
        ],
    }
