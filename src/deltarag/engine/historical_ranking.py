"""Apply directory priors only to candidates already visible in a historical search."""

from collections import defaultdict
from typing import Any

from deltarag.engine.toc_semantics import score_toc_soft_scoping
from deltarag.models import ChunkRecord, FusionMode, TocNodeVector
from deltarag.storage.base import StorageBackend


async def apply_historical_prior(
    storage: StorageBackend,
    collection_id: str,
    query_vector: list[float],
    entries: dict[str, dict[str, Any]],
    fusion_mode: FusionMode,
    *, tree_scale: float = 1.0,
) -> None:
    versions: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for entry in entries.values():
        chunk: ChunkRecord = entry["chunk"]
        versions[chunk.version].add((chunk.lineage_id, chunk.section_path))
    outlines = await storage.get_toc_vectors_for_versions(
        collection_id,
        {(lineage, version) for version, sections in versions.items() for lineage, _ in sections},
    )
    by_version: dict[int, list[TocNodeVector]] = defaultdict(list)
    for node in outlines:
        if (node.lineage_id, node.section_path) in versions[node.version]:
            by_version[node.version].append(node)
    priors = {
        version: score_toc_soft_scoping(query_vector, nodes)
        for version, nodes in by_version.items()
    }
    scale = 0.12 if fusion_mode == "potas" else 0.004
    for entry in entries.values():
        chunk: ChunkRecord = entry["chunk"]
        prior = priors.get(chunk.version, {}).get((chunk.lineage_id, chunk.section_path))
        if prior is not None:
            prior *= tree_scale
            entry["tree_prior_score"] = prior
            entry["fused"] += scale * prior
