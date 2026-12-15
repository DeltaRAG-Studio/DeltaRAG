"""Resolve historical cross-references using the source fact's versioned outline."""

from datetime import datetime
from typing import NamedTuple

from deltarag.models import ChunkRecord, CrossRefEdge, TocNode
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs
from deltarag.parsers.section_refs import section_references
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


class NamedSection(NamedTuple):
    lineage: str
    title: str
    token: str
    paths: list[str]


async def named_section_targets(
    storage: StorageBackend, collection_id: str, chunks: list[ChunkRecord],
    valid: datetime, tx: datetime, allowed: set[str],
) -> dict[str, list[NamedSection]]:
    """Bind the document first; resolving a former number also needs its visible text."""
    named = [
        (chunk, token, title)
        for chunk in chunks
        for token, title in section_references(chunk.text_content)
        if title
    ]
    if not named or len(allowed) == 1:
        return {}

    requested = {name.casefold() for _, _, name in named}
    by_title: dict[str, list[tuple[str, str, list[TocNode]]]] = {}
    for lineage, _, external_id, tree in await storage.list_visible_outlines(collection_id, valid, tx):
        if allowed and lineage not in allowed and external_id not in allowed:
            continue
        title = snapshot_title(tree, external_id)
        if title.casefold() in requested:
            by_title.setdefault(title.casefold(), []).append((lineage, title, tree))

    targets: dict[str, list[NamedSection]] = {}
    for chunk, token, name in named:
        matches = by_title.get(name.casefold(), [])
        if len(matches) != 1:
            continue
        lineage, title, tree = matches[0]
        # A sibling root is not part of the named document heading.
        if lineage == chunk.lineage_id or len(tree) != 1:
            continue
        target = NamedSection(lineage, title, token, _section_paths(tree))
        targets.setdefault(chunk.chunk_id, []).append(target)
    return targets
