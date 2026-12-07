from __future__ import annotations

from deltarag.models import (
    AnchorEvolutionPair,
    ChunkRecord,
    LineageEdge,
    TocDiffNode,
    TocNode,
)


def _flatten_toc(nodes: list[TocNode]) -> dict[str, TocNode]:
    out: dict[str, TocNode] = {}

    def _walk(items: list[TocNode]) -> None:
        for n in items:
            out[n.section_path] = n
            if n.children:
                _walk(n.children)

    _walk(nodes)
    return out


def diff_toc_trees(toc_a: list[TocNode], toc_b: list[TocNode]) -> list[TocDiffNode]:
    """Zero-vector Merkle structural diff with GumTree-inspired RENAME/MOVE detection."""
    map_a = _flatten_toc(toc_a)
    map_b = _flatten_toc(toc_b)

    # Detect renamed sections strictly 1-to-1: path missing in B, new path in B, identical Merkle hash
    unmatched_a_by_hash: dict[str, list[TocNode]] = {}
    for sp, na in map_a.items():
        if sp not in map_b and na.node_hash:
            unmatched_a_by_hash.setdefault(na.node_hash, []).append(na)

    renamed_sources: set[str] = set()
    rename_map_b_to_a: dict[str, TocNode] = {}
    for sp, nb in map_b.items():
        if sp not in map_a:
            bucket = unmatched_a_by_hash.get(nb.node_hash)
            if bucket:
                # Prefer closest page number when multiple old sections share an identical hash
                best_idx = min(
                    range(len(bucket)),
                    key=lambda idx: abs((bucket[idx].page_num or 0) - (nb.page_num or 0)),
                )
                src = bucket.pop(best_idx)
                rename_map_b_to_a[sp] = src
                renamed_sources.add(src.section_path)

    def _build_b(node_b: TocNode) -> TocDiffNode:
        node_a = map_a.get(node_b.section_path)
        renamed_from: str | None = None
        if node_a is None and node_b.section_path in rename_map_b_to_a:
            node_a = rename_map_b_to_a[node_b.section_path]
            renamed_from = node_a.section_path
            status = "shifted"
        elif node_a is None:
            status = "added"
        elif node_a.node_hash != node_b.node_hash:
            status = "modified"
        elif node_a.page_num != node_b.page_num:
            status = "shifted"
        else:
            status = "unchanged"

        children_diff = [_build_b(ch) for ch in node_b.children]
        if node_a is not None:
            b_child_paths = {c.section_path for c in node_b.children}
            for ch_a in node_a.children:
                if ch_a.section_path not in b_child_paths and ch_a.section_path not in renamed_sources:
                    children_diff.append(_build_removed(ch_a))

        return TocDiffNode(
            section_path=node_b.section_path,
            title=node_b.title,
            level=node_b.level,
            status=status,  # type: ignore[arg-type]
            page_a=node_a.page_num if node_a else None,
            page_b=node_b.page_num,
            hash_a=node_a.node_hash if node_a else None,
            hash_b=node_b.node_hash,
            renamed_from=renamed_from,
            children=children_diff,
        )

    def _build_removed(node_a: TocNode) -> TocDiffNode:
        return TocDiffNode(
            section_path=node_a.section_path,
            title=node_a.title,
            level=node_a.level,
            status="removed",
            page_a=node_a.page_num,
            page_b=None,
            hash_a=node_a.node_hash,
            hash_b=None,
            children=[
                _build_removed(ch)
                for ch in node_a.children
                if ch.section_path not in renamed_sources
            ],
        )

    result = [_build_b(n) for n in toc_b]
    b_root_paths = {n.section_path for n in toc_b}
    for n_a in toc_a:
        if (
            n_a.section_path not in b_root_paths
            and n_a.section_path not in map_b
            and n_a.section_path not in renamed_sources
        ):
            result.append(_build_removed(n_a))
    return result


def _compose_multihop_edges(
    by_id_a: dict[str, ChunkRecord],
    by_id_b: dict[str, ChunkRecord],
    lineage_edges: list[LineageEdge],
) -> list[tuple[ChunkRecord, ChunkRecord, str]]:
    """Compose multi-hop evolution paths (e.g. v1 --split--> v2 --modified--> v3) into (pa, cb, rel)."""
    if not lineage_edges:
        return []
    adj: dict[str, list[LineageEdge]] = {}
    for edge in lineage_edges:
        adj.setdefault(edge.parent_chunk_id, []).append(edge)

    composed: list[tuple[ChunkRecord, ChunkRecord, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for pa_id, pa in by_id_a.items():
        # BFS from pa_id tracking whether any split/merged hop occurred along the path
        queue: list[tuple[str, set[str]]] = [(pa_id, set())]
        visited: set[str] = {pa_id}
        while queue:
            cur_id, rels = queue.pop(0)
            for edge in adj.get(cur_id, []):
                nxt = edge.child_chunk_id
                nxt_rels = rels | {edge.relation_type}
                if nxt in by_id_b and (pa_id, nxt) not in seen_pairs:
                    seen_pairs.add((pa_id, nxt))
                    if "split" in nxt_rels:
                        agg_rel = "split"
                    elif "merged" in nxt_rels:
                        agg_rel = "merged"
                    else:
                        agg_rel = "modified"
                    composed.append((pa, by_id_b[nxt], agg_rel))
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, nxt_rels))
    return composed


def diff_version_chunks_by_anchor(
    chunks_a: list[ChunkRecord],
    chunks_b: list[ChunkRecord],
    lineage_edges: list[LineageEdge] | None = None,
) -> tuple[list[AnchorEvolutionPair], dict[str, int]]:
    """Compare two version snapshots using multi-hop Evolution DAG composition + Anchor IDs."""
    by_anchor_a: dict[str, ChunkRecord] = {c.anchor_id: c for c in chunks_a}
    by_anchor_b: dict[str, ChunkRecord] = {c.anchor_id: c for c in chunks_b}
    by_id_a: dict[str, ChunkRecord] = {c.chunk_id: c for c in chunks_a}
    by_id_b: dict[str, ChunkRecord] = {c.chunk_id: c for c in chunks_b}

    changes: list[AnchorEvolutionPair] = []
    counts = {
        "unchanged": 0,
        "modified": 0,
        "added": 0,
        "removed": 0,
        "shifted": 0,
        "split": 0,
        "merged": 0,
    }

    handled_a: set[str] = set()
    handled_b: set[str] = set()

    # First emit single-hop or composed multi-hop SPLIT / MERGE pairs from chunk_lineage_edges
    for pa, cb, agg_rel in _compose_multihop_edges(by_id_a, by_id_b, lineage_edges or []):
        if agg_rel in {"split", "merged"}:
            counts[agg_rel] += 1
            handled_a.add(pa.anchor_id)
            handled_b.add(cb.anchor_id)
            changes.append(
                AnchorEvolutionPair(
                    anchor_id=cb.anchor_id,
                    modality=cb.modality,
                    section_path=cb.section_path,
                    change_type=agg_rel,  # type: ignore[arg-type]
                    before=pa,
                    after=cb,
                )
            )

    for aid, cb in by_anchor_b.items():
        if aid in handled_b:
            continue
        ca = by_anchor_a.get(aid)
        if ca is None:
            counts["added"] += 1
            changes.append(
                AnchorEvolutionPair(
                    anchor_id=aid,
                    modality=cb.modality,
                    section_path=cb.section_path,
                    change_type="added",
                    before=None,
                    after=cb,
                )
            )
        elif ca.exact_hash != cb.exact_hash:
            counts["modified"] += 1
            changes.append(
                AnchorEvolutionPair(
                    anchor_id=aid,
                    modality=cb.modality,
                    section_path=cb.section_path,
                    change_type="modified",
                    before=ca,
                    after=cb,
                )
            )
        elif ca.page_num != cb.page_num or ca.section_path != cb.section_path:
            counts["shifted"] += 1
            changes.append(
                AnchorEvolutionPair(
                    anchor_id=aid,
                    modality=cb.modality,
                    section_path=cb.section_path,
                    change_type="shifted",
                    before=ca,
                    after=cb,
                )
            )
        else:
            counts["unchanged"] += 1

    for aid, ca in by_anchor_a.items():
        if aid not in by_anchor_b and aid not in handled_a:
            counts["removed"] += 1
            changes.append(
                AnchorEvolutionPair(
                    anchor_id=aid,
                    modality=ca.modality,
                    section_path=ca.section_path,
                    change_type="removed",
                    before=ca,
                    after=None,
                )
            )

    return changes, counts
