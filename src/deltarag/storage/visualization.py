"""Lightweight metadata projections for the collection visualization."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from deltarag.models import Modality
from deltarag.storage.base import compute_collection_reuse_stats

Partition = Literal["active", "staged", "history"]
PARTITIONS: tuple[Partition, ...] = ("active", "staged", "history")
_PATH_SEPARATOR = re.compile(r"[>/]")


class VisualizationCollection(BaseModel):
    name: str
    embedding_dim: int
    embed_model: str
    active_chunks: int
    staged_chunks: int
    history_chunks: int
    storage_backend: Literal["sqlite", "postgres"]


class VisualizationSummary(BaseModel):
    total_lineages: int
    active_lineages: int
    archived_lineages: int
    total_versions: int
    total_toc_nodes: int
    text_chunks: int
    visual_chunks: int
    avg_reuse_ratio: float | None


class VisualizationVersion(BaseModel):
    version_id: str
    version: int
    committed_at: datetime
    valid_from: datetime
    reuse_ratio: float
    reused: int
    shifted: int
    inserted: int
    expired: int
    active_count: int
    staged_count: int
    history_count: int
    toc_node_count: int


class VisualizationLineage(BaseModel):
    lineage_id: str
    external_id: str
    title: str
    source_format: str
    current_version: int
    is_deleted: bool
    active_text_chunks: int
    active_visual_chunks: int
    created_at: datetime
    updated_at: datetime
    versions: list[VisualizationVersion]


class VisualizationPoint(BaseModel):
    chunk_id: str
    lineage_id: str
    doc_title: str
    external_id: str
    version: int
    partition: Partition
    modality: Modality
    section_path: str
    section_depth: int
    page_num: int | None
    reading_order: int
    valid_from: datetime
    valid_to: datetime | None
    tx_from: datetime
    embed_status: str
    text_preview: str


class CollectionVisualization(BaseModel):
    collection: VisualizationCollection
    summary: VisualizationSummary
    lineages: list[VisualizationLineage]
    points: list[VisualizationPoint]
    truncated: bool


def _count_toc_nodes(tree: Any) -> int:
    pending = list(json.loads(tree) if isinstance(tree, str) else tree)
    count = 0
    while pending:
        count += 1
        pending.extend(pending.pop().get("children", []))
    return count


def _sample_limits(counts: Counter[Partition], limit: int) -> dict[Partition, int]:
    limits = {}
    # Redistribute unused quotas from small partitions to the remaining partitions.
    for size, partition in enumerate(sorted(PARTITIONS, key=counts.__getitem__)):
        quota = min(counts[partition], limit // (len(PARTITIONS) - size))
        limits[partition] = quota
        limit -= quota
    return limits


def _sample_sql(partition: Partition, param: str, postgres: bool) -> str:
    dates = (
        "lower(c.valid_period) AS valid_from, upper(c.valid_period) AS valid_to, lower(c.tx_period) AS tx_from"
        if postgres
        else "c.valid_from, NULLIF(c.valid_to, '9999-12-31T23:59:59+00:00') AS valid_to, c.tx_from"
    )
    return f"""
        WITH sample AS (
            SELECT c.id, c.chunk_id, c.lineage_id, c.anchor_id, c.version, c.modality,
                   c.section_path, c.page_num, {dates}, c.embed_status,
                   SUBSTR(c.text_content, 1, 160) AS text_preview,
                   l.title AS doc_title, l.external_id
            FROM chunks_{partition} c
            JOIN doc_lineages l ON l.lineage_id = c.lineage_id AND l.collection_id = c.collection_id
            WHERE l.collection_id = {param}
            ORDER BY c.id
            LIMIT {param}
        ), sample_versions AS (
            SELECT DISTINCT lineage_id, version FROM sample
        ), ranked AS (
            SELECT d.lineage_id, d.version, d.anchor_id,
                   ROW_NUMBER() OVER (PARTITION BY d.lineage_id, d.version ORDER BY d.id) - 1 AS reading_order
            FROM doc_version_chunks d
            JOIN sample_versions v ON v.lineage_id = d.lineage_id AND v.version = d.version
        ), positions AS (
            SELECT lineage_id, version, anchor_id, MIN(reading_order) AS reading_order
            FROM ranked
            GROUP BY lineage_id, version, anchor_id
        )
        SELECT s.chunk_id, s.lineage_id, s.doc_title, s.external_id, s.version, s.modality,
               s.section_path, s.page_num, COALESCE(p.reading_order, s.id) AS reading_order,
               s.valid_from, s.valid_to, s.tx_from, s.embed_status, s.text_preview
        FROM sample s
        LEFT JOIN positions p ON p.lineage_id = s.lineage_id AND p.version = s.version AND p.anchor_id = s.anchor_id
        ORDER BY s.id
    """


async def read_collection_visualization(
    conn: Any,
    name: str,
    tenant_id: str,
    max_chunks: int,
    *,
    postgres: bool,
) -> CollectionVisualization | None:
    param = "%s" if postgres else "?"
    collection = await (
        await conn.execute(
            f"SELECT collection_id, name, embedding_dim, embed_model FROM collections "
            f"WHERE name = {param} AND tenant_id = {param}",
            (name, tenant_id),
        )
    ).fetchone()
    if collection is None:
        return None
    args = (collection["collection_id"],)

    versions: dict[str, list[VisualizationVersion]] = {}
    counts: Counter[Partition] = Counter()
    modalities: Counter[Modality] = Counter()
    version_counts: Counter[tuple[str, int, Partition]] = Counter()
    active_counts: Counter[tuple[str, Modality]] = Counter()
    for partition in PARTITIONS:
        rows = await (
            await conn.execute(
                f"""
            SELECT c.lineage_id, c.version, c.modality, COUNT(*) AS total
            FROM doc_lineages l
            JOIN chunks_{partition} c ON c.lineage_id = l.lineage_id AND c.collection_id = l.collection_id
            WHERE l.collection_id = {param}
            GROUP BY c.lineage_id, c.version, c.modality
            """,
                args,
            )
        ).fetchall()
        for row in rows:
            lid, version, modality, total = (
                str(row["lineage_id"]),
                row["version"],
                row["modality"],
                row["total"],
            )
            counts[partition] += total
            modalities[modality] += total
            version_counts[lid, version, partition] += total
            if partition == "active":
                active_counts[lid, modality] += total

    version_rows = await (
        await conn.execute(
            f"""
        SELECT v.lineage_id, v.version_id, v.version, v.committed_at, v.valid_from, v.diff_summary, v.toc_tree
        FROM doc_versions v JOIN doc_lineages l ON v.lineage_id = l.lineage_id
        WHERE l.collection_id = {param}
        ORDER BY v.lineage_id, v.version
        """,
            args,
        )
    ).fetchall()
    total_toc_nodes = 0
    for row in version_rows:
        lid, version = str(row["lineage_id"]), row["version"]
        summary = row["diff_summary"]
        if isinstance(summary, str):
            summary = json.loads(summary)
        toc_node_count = _count_toc_nodes(row["toc_tree"])
        total_toc_nodes += toc_node_count
        versions.setdefault(lid, []).append(
            VisualizationVersion(
                version_id=str(row["version_id"]),
                version=version,
                committed_at=row["committed_at"],
                valid_from=row["valid_from"],
                reuse_ratio=summary.get("reuse_ratio", 0.0),
                reused=summary.get("reused", 0),
                shifted=summary.get("shifted", 0),
                inserted=summary.get("inserted", 0),
                expired=summary.get("expired", 0),
                active_count=version_counts[lid, version, "active"],
                staged_count=version_counts[lid, version, "staged"],
                history_count=version_counts[lid, version, "history"],
                toc_node_count=toc_node_count,
            )
        )

    lineage_rows = await (
        await conn.execute(
            f"""
        SELECT lineage_id, external_id, title, source_format, current_version, is_deleted, updated_at
        FROM doc_lineages
        WHERE collection_id = {param}
        ORDER BY external_id
        """,
            args,
        )
    ).fetchall()
    lineages = []
    for row in lineage_rows:
        lid = str(row["lineage_id"])
        timeline = versions.get(lid, [])
        lineages.append(
            VisualizationLineage(
                **{**dict(row), "lineage_id": lid},
                created_at=timeline[0].committed_at if timeline else row["updated_at"],
                active_text_chunks=active_counts[lid, "text"],
                active_visual_chunks=active_counts[lid, "visual_region"],
                versions=timeline,
            )
        )

    points = []
    limits = _sample_limits(counts, max_chunks)
    for partition in PARTITIONS:
        if not limits[partition]:
            continue
        rows = await (
            await conn.execute(
                _sample_sql(partition, param, postgres),
                (*args, limits[partition]),
            )
        ).fetchall()
        for row in rows:
            path = row["section_path"]
            points.append(
                VisualizationPoint(
                    **{
                        **dict(row),
                        "chunk_id": str(row["chunk_id"]),
                        "lineage_id": str(row["lineage_id"]),
                    },
                    partition=partition,
                    section_depth=max(
                        1, sum(bool(part.strip()) for part in _PATH_SEPARATOR.split(path))
                    )
                    if path
                    else 0,
                )
            )

    avg_reuse, _, _, _ = compute_collection_reuse_stats(
        (row["version"], row["diff_summary"]) for row in version_rows
    )
    archived = sum(lineage.is_deleted for lineage in lineages)
    return CollectionVisualization(
        collection=VisualizationCollection(
            name=collection["name"],
            embedding_dim=collection["embedding_dim"],
            embed_model=collection["embed_model"],
            active_chunks=counts["active"],
            staged_chunks=counts["staged"],
            history_chunks=counts["history"],
            storage_backend="postgres" if postgres else "sqlite",
        ),
        summary=VisualizationSummary(
            total_lineages=len(lineages),
            active_lineages=len(lineages) - archived,
            archived_lineages=archived,
            total_versions=len(version_rows),
            total_toc_nodes=total_toc_nodes,
            text_chunks=modalities["text"],
            visual_chunks=modalities["visual_region"],
            avg_reuse_ratio=avg_reuse,
        ),
        lineages=lineages,
        points=points,
        truncated=counts.total() > max_chunks,
    )
