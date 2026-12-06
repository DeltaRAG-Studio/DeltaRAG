"""Knowledge-base exchange and query protocol adapters."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

import yaml

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

OKF_SPEC_VERSION = "0.3"
NLWEB_SPEC_VERSION = "0.55"

_SLUG_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


def slugify(value: str) -> str:
    """Stable, filesystem-safe concept name that keeps CJK characters readable."""
    cleaned = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    return cleaned[:80] or "concept"


def _frontmatter(meta: dict[str, Any], body: str) -> str:
    header = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{header}\n---\n\n{body.rstrip()}\n"


def parse_okf_document(text: str) -> tuple[dict[str, Any], str]:
    """Split an OKF concept file into (frontmatter, body). Tolerates missing frontmatter."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0] != "---":
        return {}, text.strip()
    try:
        end = lines.index("---", 1)
    except ValueError:
        return {}, text.strip()
    raw_meta = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1:])
    try:
        meta = yaml.safe_load(raw_meta) or {}
    except yaml.YAMLError:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return meta, body.strip()


def _bundle_summary(files: dict[str, str]) -> dict[str, Any]:
    return {
        "okf_version": OKF_SPEC_VERSION,
        "file_count": len(files),
        "index": "index.md" in files,
        "log": "log.md" in files,
    }


async def export_okf_bundle(service: DeltaRAGService, collection_name: str) -> dict[str, Any]:
    """Render a knowledge base as an OKF bundle (concept files + index + log)."""
    collection = await service.get_collection(collection_name)
    if collection is None:
        raise KeyError(f"Collection '{collection_name}' not found.")
    documents = await service.list_documents(collection_name, include_deleted=False)

    files: dict[str, str] = {}
    index_lines: list[str] = [
        f"# {collection.name}",
        "",
        collection.description or "Knowledge base exported from DeltaRAG.",
        "",
        "## Concepts",
        "",
    ]
    log_lines: list[str] = ["# Change log", "", "Revisions recorded by DeltaRAG.", ""]
    used_names: set[str] = set()

    for doc in documents:
        if doc.active_text_chunks == 0 and doc.active_visual_chunks == 0:
            continue
        content = await service.document_editor_content(collection_name, doc.external_id)
        body = str(content.get("content") or "").strip()
        if not body:
            # Visual-only documents still deserve an entry, but there is no text to export.
            body = (
                f"> This concept is stored as {doc.active_visual_chunks} visual region(s) in "
                f"DeltaRAG and has no text layer. Retrieve it through the search tool."
            )
        concept = slugify(doc.external_id.rsplit(".", 1)[0])
        if concept in used_names:
            concept = f"{concept}-{doc.lineage_id[:6]}"
        used_names.add(concept)
        path = f"concepts/{concept}.md"
        meta = {
            "type": "document",
            "title": doc.title or doc.external_id,
            "x-deltarag-external-id": doc.external_id,
            "x-deltarag-lineage-id": doc.lineage_id,
            "x-deltarag-version": doc.current_version,
            "x-deltarag-format": doc.source_format,
            "x-deltarag-updated-at": doc.updated_at.isoformat(),
            "tags": [collection.name, doc.source_format or "md"],
            "resource": f"deltarag://{quote(collection.name, safe='')}/{quote(doc.external_id)}",
        }
        files[path] = _frontmatter(meta, body)
        index_lines.append(f"- [{meta['title']}]({path}) — v{doc.current_version}")
        log_lines.append(
            f"- `{doc.updated_at.isoformat()}` · {meta['title']} · v{doc.current_version} "
            f"({doc.source_format})"
        )

    index_lines.extend(
        [
            "",
            "## Provenance",
            "",
            f"- Exported from DeltaRAG knowledge base `{collection.name}`.",
            f"- Embedding model: `{collection.embed_model}` ({collection.embedding_dim}d).",
            "- Every concept keeps its DeltaRAG lineage id, so revisions stay traceable.",
        ]
    )
    files["index.md"] = _frontmatter(
        {
            "title": collection.name,
            "description": collection.description or "",
            "okf_version": OKF_SPEC_VERSION,
        },
        "\n".join(index_lines),
    )
    files["log.md"] = "\n".join(log_lines) + "\n"

    return {"collection": collection.name, "files": files, **_bundle_summary(files)}


async def import_okf_bundle(
    service: DeltaRAGService,
    collection_name: str,
    files: dict[str, str],
    *,
    tenant_id: str = "default",
    created_by: str = "",
) -> dict[str, Any]:
    """Ingest every concept file as one document revision.

    Reserved files (``index.md``, ``log.md``) describe the bundle and are skipped. A
    concept without a ``type`` field is rejected, since that is the only rule OKF has.
    """
    if not files:
        raise ValueError("The bundle is empty.")
    collection = await service.ensure_collection(
        collection_name, tenant_id=tenant_id, created_by=created_by
    )
    if collection.tenant_id != tenant_id:
        raise PermissionError("The knowledge base belongs to a different workspace.")
    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for path, raw in sorted(files.items()):
        parts = path.split("/")
        if "\\" in path or any(not part or part.startswith(".") for part in parts):
            skipped.append({"path": path, "reason": "outside the bundle or hidden path"})
            continue
        if not path.endswith(".md"):
            skipped.append({"path": path, "reason": "not a Markdown file"})
            continue
        name = path.rsplit("/", 1)[-1].lower()
        if name in {"index.md", "log.md"}:
            skipped.append({"path": path, "reason": "reserved OKF file"})
            continue
        meta, body = parse_okf_document(raw)
        if not isinstance(meta.get("type"), str) or not meta["type"].strip():
            skipped.append({"path": path, "reason": "missing required 'type' field"})
            continue
        if not body.strip():
            skipped.append({"path": path, "reason": "empty body"})
            continue
        external_id = str(meta.get("x-deltarag-external-id") or meta.get("external_id") or path)
        title = str(meta.get("title") or meta.get("name") or external_id)
        receipt = await service.upsert_text(
            collection_name=collection.name,
            external_id=external_id,
            title=title,
            text_content=body,
            source_format="md",
        )
        imported.append(
            {
                "path": path,
                "external_id": external_id,
                "version": receipt.version,
                "type": meta.get("type"),
            }
        )
    return {
        "collection": collection.name,
        "imported": imported,
        "skipped": skipped,
        "imported_count": len(imported),
    }


def nlweb_answer(
    *,
    collection: str,
    query: str,
    hits: list[Any],
    site: str = "",
    mode: str = "list",
    base_url: str = "",
) -> dict[str, Any]:
    """Shape DeltaRAG hits as an NLWeb ``/ask`` response (Schema.org typed)."""
    metadata = {"version": NLWEB_SPEC_VERSION, "response_type": "answer"}
    if mode != "list" or not hits:
        return {
            "_meta": {**metadata, "response_type": "failure"},
            "error": {
                "code": "UNSUPPORTED_MODE" if mode != "list" else "NO_RESULTS",
                "message": "Only list mode is supported." if mode != "list" else "No matching documents.",
            },
        }
    results = []
    for hit in hits:
        chunk = hit.chunk
        query_params = {"v": chunk.version}
        if chunk.section_path:
            query_params["section"] = chunk.section_path
        url = f"{base_url}/kb/doc/{quote(collection, safe='')}/{chunk.lineage_id}?{urlencode(query_params)}"
        result = {
            "@context": "https://schema.org",
            "@type": "DigitalDocument",
            "url": url,
            "name": chunk.doc_title or chunk.external_id,
            "description": (chunk.text_content or "")[:320],
            "identifier": chunk.lineage_id,
            "version": str(chunk.version),
            "isPartOf": {"@type": "Collection", "name": collection},
            "pagination": chunk.page_num,
            "keywords": chunk.section_path,
        }
        results.append({
            **result, "site": site or f"deltarag:{collection}",
            "score": round(float(hit.final_score), 6), "schema_object": result,
        })
    return {"_meta": metadata, "results": results, "answer": {"results": results}, "query": query}



def openai_vector_store_page(
    *,
    collection: str,
    query: str,
    hits: list[Any],
    max_num_results: int,
) -> dict[str, Any]:
    """Shape results like the OpenAI vector store search response."""
    data = []
    for hit in hits[:max_num_results]:
        chunk = hit.chunk
        data.append(
            {
                "file_id": chunk.lineage_id,
                "filename": chunk.external_id,
                "score": round(float(hit.final_score), 6),
                "attributes": {
                    "collection": collection,
                    "version": chunk.version,
                    "section": chunk.section_path,
                    "page": chunk.page_num,
                    "modality": chunk.modality,
                    "title": chunk.doc_title,
                },
                "content": [
                    {
                        "type": "text",
                        "text": chunk.text_content or f"[{chunk.modality} chunk]",
                    }
                ],
            }
        )
    return {
        "object": "vector_store.search_results.page",
        "search_query": [query],
        "data": data,
        "has_more": False,
        "next_page": None,
    }


def interop_manifest(*, base_url: str = "") -> dict[str, Any]:
    """Capability descriptor so a client can discover what it can speak to."""
    return {
        "name": "DeltaRAG",
        "protocols": [
            {
                "id": "mcp",
                "version": "negotiated",
                "transport": "stdio",
                "entry": "deltarag-mcp",
                "note": "Built-in tool server. Use the scoped HTTP tool API for workspace isolation.",
            },
            {
                "id": "okf",
                "version": OKF_SPEC_VERSION,
                "kind": "format",
                "export": base_url + "/api/v1/interop/okf/{collection}",
                "import": base_url + "/api/v1/interop/okf/{collection}/import",
                "note": "Markdown concepts via ZIP export or JSON import/export.",
            },
            {
                "id": "nlweb",
                "version": NLWEB_SPEC_VERSION,
                "kind": "query",
                "endpoint": base_url + "/api/v1/interop/ask",
                "note": "Schema.org-typed list answers for site-level questions.",
            },
            {
                "id": "openai-vector-store",
                "version": "2024-08",
                "kind": "query",
                "endpoint": base_url + "/api/v1/interop/openai/vector_stores/{collection}/search",
                "note": "Search response compatibility subset; vector store management is outside this endpoint.",
            },
        ],
        "auth": {
            "scheme": "Bearer workspace API key",
            "scopes": "see /api/v1/api-keys/scopes",
            "session": "Signed-in Studio sessions use the same endpoints.",
        },
        "generated_at": datetime.now(UTC).isoformat(),
    }
