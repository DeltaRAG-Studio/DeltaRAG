"""Resolve historical cross-references using the source fact's versioned outline."""

from deltarag.models import ChunkRecord, CrossRefEdge, TocNode
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs
from deltarag.storage.base import StorageBackend


def _section_paths(nodes: list[TocNode]) -> list[str]:
    paths: list[str] = []
    for node in nodes:
        paths.append(node.section_path)
        paths.extend(_section_paths(node.children))
    return paths


async def historical_cross_refs(
    storage: StorageBackend, chunks: list[ChunkRecord], *, outline: list[TocNode] | None = None,
) -> dict[str, list[CrossRefEdge]]:
    snapshot_paths = _section_paths(outline) if outline is not None else None
    paths_by_version: dict[tuple[str, int], list[str]] = {}
    refs: dict[str, list[CrossRefEdge]] = {}
    for chunk in chunks:
        key = (chunk.lineage_id, chunk.version)
        if snapshot_paths is None and key not in paths_by_version:
            version = await storage.get_version(*key)
            paths_by_version[key] = _section_paths(version.toc_tree) if version else []
        edges = extract_zero_llm_cross_refs(
            chunk.chunk_id, chunk.text_content, snapshot_paths if snapshot_paths is not None else paths_by_version[key]
        )
        if edges:
            refs[chunk.chunk_id] = edges
    return refs


def snapshot_title(nodes: list[TocNode], external_id: str) -> str:
    return nodes[0].title if nodes else external_id
