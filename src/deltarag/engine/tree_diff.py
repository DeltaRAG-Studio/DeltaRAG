from __future__ import annotations

import re
from collections import Counter, deque

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse import csr_matrix

from deltarag.models import (
    AnchorEvolutionPair,
    ChunkRecord,
    LineageEdge,
    TocDiffNode,
    TocNode,
)

_HEADING_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"(?:chapter|section|appendix|annex|part)\s+[a-z0-9]+(?:[.\-][0-9a-z]+)*[\s.:\-—–]*"
    r"|[0-9]+(?:\.[0-9]+)*\.?[\s\-—–]+"
    r")",
    re.IGNORECASE,
)
_STEM_WORD_RE = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]+")
_BODY_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]{2,}")
_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
        "have", "in", "is", "it", "of", "on", "or", "that", "the", "this",
        "to", "was", "were", "will", "with",
    }
)
_EVO_CONTENT_FLOOR = 0.25
_EVO_SCORE_THRESHOLD = 0.38
_EVO_FLOW_OVERRIDE = 0.45


def normalize_heading_stem(title: str) -> str:
    """Strip leading chapter/section/appendix numbering to expose the canonical heading stem."""
    cleaned = title.strip()
    for _ in range(2):
        stripped = _HEADING_PREFIX_RE.sub("", cleaned).strip()
        if not stripped or stripped == cleaned:
            break
        cleaned = stripped
    tokens = _STEM_WORD_RE.findall(cleaned.casefold())
    return " ".join(tokens)


def _section_ancestors(section_path: str) -> list[str]:
    if not section_path:
        return []
    parts = section_path.split(" > ")
    return [" > ".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _flatten_toc(nodes: list[TocNode]) -> dict[str, TocNode]:
    out: dict[str, TocNode] = {}

    def _walk(items: list[TocNode]) -> None:
        for n in items:
            out[n.section_path] = n
            if n.children:
                _walk(n.children)

    _walk(nodes)
    return out


def _build_section_profiles(
    nodes: list[TocNode],
    chunks: list[ChunkRecord],
) -> tuple[
    list[set[str]],
    list[Counter[str]],
    list[set[str]],
    list[set[str]],
    list[int],
]:
    """Build per-section subtree profiles (anchors, exact_hashes, chunk_ids, body_tokens, chunk_count)."""
    target_paths = {n.section_path for n in nodes}
    by_path: dict[str, list[ChunkRecord]] = {p: [] for p in target_paths}
    for ch in chunks:
        if not ch.section_path:
            continue
        for anc in _section_ancestors(ch.section_path):
            bucket = by_path.get(anc)
            if bucket is not None:
                bucket.append(ch)

    anchors_list: list[set[str]] = []
    hashes_list: list[Counter[str]] = []
    ids_list: list[set[str]] = []
    tokens_list: list[set[str]] = []
    counts_list: list[int] = []

    for node in nodes:
        sec_chunks = by_path.get(node.section_path, [])
        anchors: set[str] = set()
        hashes: Counter[str] = Counter()
        cids: set[str] = set()
        toks: set[str] = set()
        for ch in sec_chunks:
            if ch.anchor_id:
                anchors.add(ch.anchor_id)
            if ch.exact_hash:
                hashes[ch.exact_hash] += 1
            if ch.chunk_id:
                cids.add(ch.chunk_id)
            if ch.text_content:
                toks.update(
                    w for w in _BODY_TOKEN_RE.findall(ch.text_content.casefold())
                    if w not in _STOP_WORDS
                )
        anchors_list.append(anchors)
        hashes_list.append(hashes)
        ids_list.append(cids)
        tokens_list.append(toks)
        counts_list.append(len(sec_chunks))

    return anchors_list, hashes_list, ids_list, tokens_list, counts_list


def _build_sparse_token_matrix(token_sets: list[set[str]], vocab: dict[str, int]) -> csr_matrix:
    n_rows = len(token_sets)
    if n_rows == 0 or not vocab:
        return csr_matrix((n_rows, max(1, len(vocab))), dtype=np.int32)
    indptr = np.zeros(n_rows + 1, dtype=np.int32)
    indices: list[int] = []
    for i, toks in enumerate(token_sets):
        if toks:
            cols = sorted(vocab[t] for t in toks if t in vocab)
            indices.extend(cols)
        indptr[i + 1] = len(indices)
    return csr_matrix(
        (np.ones(len(indices), dtype=np.int32), np.asarray(indices, dtype=np.int32), indptr),
        shape=(n_rows, len(vocab)),
        dtype=np.int32,
    )


def _solve_bipartite_section_matching(
    n_a: int,
    n_b: int,
    edges: list[tuple[int, int, float]],
) -> list[tuple[int, int]]:
    """Optimal 1-to-1 section assignment over connected components with dummy slack."""
    if not edges:
        return []
    adj_a: list[list[tuple[int, float]]] = [[] for _ in range(n_a)]
    adj_b: list[list[int]] = [[] for _ in range(n_b)]
    for i, j, sc in edges:
        adj_a[i].append((j, sc))
        adj_b[j].append(i)

    vis_a = [False] * n_a
    vis_b = [False] * n_b
    matched: list[tuple[int, int]] = []

    for start in range(n_a):
        if vis_a[start] or not adj_a[start]:
            continue
        comp_a: list[int] = []
        comp_b: list[int] = []
        q: deque[tuple[bool, int]] = deque([(True, start)])
        vis_a[start] = True
        while q:
            is_a, idx = q.popleft()
            if is_a:
                comp_a.append(idx)
                for j, _ in adj_a[idx]:
                    if not vis_b[j]:
                        vis_b[j] = True
                        q.append((False, j))
            else:
                comp_b.append(idx)
                for i in adj_b[idx]:
                    if not vis_a[i]:
                        vis_a[i] = True
                        q.append((True, i))

        if len(comp_a) == 1 and len(comp_b) == 1:
            matched.append((comp_a[0], comp_b[0]))
            continue

        comp_a.sort()
        comp_b.sort()
        amap = {idx: r for r, idx in enumerate(comp_a)}
        bmap = {idx: c for c, idx in enumerate(comp_b)}
        lr, lc = len(comp_a), len(comp_b)
        aug = np.zeros((lr, lc + lr), dtype=np.float64)
        aug[:, :lc] = -1e6
        valid_cells: set[tuple[int, int]] = set()
        for ia in comp_a:
            r = amap[ia]
            for jb, sc in adj_a[ia]:
                c = bmap[jb]
                aug[r, c] = sc
                valid_cells.add((r, c))
        r_ind, c_ind = linear_sum_assignment(-aug)
        for r_raw, c_raw in zip(r_ind, c_ind, strict=False):
            r, c = int(r_raw), int(c_raw)
            if c < lc and (r, c) in valid_cells:
                matched.append((comp_a[r], comp_b[c]))

    return matched


def _evolution_align_unmatched_sections(
    unmatched_a: list[TocNode],
    unmatched_b: list[TocNode],
    chunks_a: list[ChunkRecord],
    chunks_b: list[ChunkRecord],
    lineage_edges: list[LineageEdge] | None = None,
) -> list[tuple[TocNode, TocNode]]:
    """Stage 2 zero-LLM section rename/renumber alignment via chunk lineage + CSR body overlap."""
    if not unmatched_a or not unmatched_b:
        return []

    anc_a, hash_a, id_a, tok_a, cnt_a = _build_section_profiles(unmatched_a, chunks_a)
    anc_b, hash_b, id_b, tok_b, cnt_b = _build_section_profiles(unmatched_b, chunks_b)

    stems_a = [normalize_heading_stem(n.title) for n in unmatched_a]
    stems_b = [normalize_heading_stem(n.title) for n in unmatched_b]
    stem_toks_a = [set(s.split()) for s in stems_a]
    stem_toks_b = [set(s.split()) for s in stems_b]

    # Map lineage edges (parent_chunk_id -> set[child_chunk_id]) for cross-version split/merge/modify flow
    edge_map: dict[str, set[str]] = {}
    for edge in lineage_edges or []:
        edge_map.setdefault(edge.parent_chunk_id, set()).add(edge.child_chunk_id)

    # Sparse inverted indices for candidate generation
    anchor_to_b: dict[str, list[int]] = {}
    hash_to_b: dict[str, list[int]] = {}
    cid_to_b: dict[str, list[int]] = {}
    stem_to_b: dict[str, list[int]] = {}
    for j in range(len(unmatched_b)):
        for a in anc_b[j]:
            anchor_to_b.setdefault(a, []).append(j)
        for h in hash_b[j]:
            hash_to_b.setdefault(h, []).append(j)
        for cid in id_b[j]:
            cid_to_b.setdefault(cid, []).append(j)
        if len(stems_b[j]) >= 3:
            stem_to_b.setdefault(stems_b[j], []).append(j)

    # Sparse CSR token overlap between section bodies
    vocab: dict[str, int] = {}
    for toks in tok_a:
        for t in toks:
            if t not in vocab:
                vocab[t] = len(vocab)
    for toks in tok_b:
        for t in toks:
            if t not in vocab:
                vocab[t] = len(vocab)

    xa = _build_sparse_token_matrix(tok_a, vocab)
    xb_t = _build_sparse_token_matrix(tok_b, vocab).T.tocsc()
    inter_mat = (xa @ xb_t).tocsr()
    inter_mat.sort_indices()

    len_ta = [len(t) for t in tok_a]
    len_tb = [len(t) for t in tok_b]

    edges: list[tuple[int, int, float]] = []
    for i, na in enumerate(unmatched_a):
        # Gather sparse candidate j indices from body token overlap, lineage flow, and exact title stems
        inter_lookup: dict[int, int] = {}
        r0, r1 = int(inter_mat.indptr[i]), int(inter_mat.indptr[i + 1])
        for pos in range(r0, r1):
            inter_lookup[int(inter_mat.indices[pos])] = int(inter_mat.data[pos])

        cand_js: set[int] = set(inter_lookup.keys())
        for a in anc_a[i]:
            cand_js.update(anchor_to_b.get(a, ()))
        for h in hash_a[i]:
            cand_js.update(hash_to_b.get(h, ()))
        if edge_map:
            for cid in id_a[i]:
                for child_cid in edge_map.get(cid, ()):
                    cand_js.update(cid_to_b.get(child_cid, ()))
        if len(stems_a[i]) >= 3:
            cand_js.update(stem_to_b.get(stems_a[i], ()))

        for j in cand_js:
            nb = unmatched_b[j]
            level_gap = abs(na.level - nb.level)
            if level_gap > 1:
                continue

            title_exact = bool(stems_a[i] and stems_a[i] == stems_b[j] and len(stems_a[i]) >= 3)
            if title_exact:
                title_sim = 1.0
            elif stem_toks_a[i] and stem_toks_b[j]:
                union_t = len(stem_toks_a[i] | stem_toks_b[j])
                title_sim = len(stem_toks_a[i] & stem_toks_b[j]) / union_t if union_t else 0.0
            else:
                title_sim = 0.0

            # Empty container headings with identical stripped stem & same hierarchy level
            if len_ta[i] == 0 and len_tb[j] == 0:
                if title_exact and level_gap == 0:
                    page_pen = 1e-4 * abs((na.page_num or 0) - (nb.page_num or 0))
                    edges.append((i, j, 0.40 - page_pen))
                continue

            if len_ta[i] == 0 or len_tb[j] == 0:
                continue

            inter_toks = inter_lookup.get(j, 0)
            body_dice = (2.0 * inter_toks) / (len_ta[i] + len_tb[j])
            body_union = len_ta[i] + len_tb[j] - inter_toks
            body_jaccard = (inter_toks / body_union) if body_union > 0 else 0.0

            # Chunk evolution flow (shared anchors, shared exact hashes, or lineage DAG edges)
            flow = 0.0
            if cnt_a[i] > 0 and cnt_b[j] > 0:
                shared_anc = len(anc_a[i] & anc_b[j])
                shared_hash = sum((hash_a[i] & hash_b[j]).values())
                shared_edge = 0
                if edge_map:
                    for cid in id_a[i]:
                        if cid in edge_map and (edge_map[cid] & id_b[j]):
                            shared_edge += 1
                matched_chunks = min(cnt_a[i], cnt_b[j], max(shared_anc, shared_hash, shared_edge))
                flow = (2.0 * matched_chunks) / (cnt_a[i] + cnt_b[j])

            content_signal = max(flow, body_dice)
            if content_signal < _EVO_CONTENT_FLOOR:
                continue

            score = 0.50 * content_signal + 0.30 * body_jaccard + 0.20 * title_sim
            accepted = (
                score >= _EVO_SCORE_THRESHOLD
                or flow >= _EVO_FLOW_OVERRIDE
                or (title_exact and content_signal >= _EVO_CONTENT_FLOOR)
            )
            if not accepted:
                continue

            tie_break = -0.015 * level_gap - 1e-4 * abs((na.page_num or 0) - (nb.page_num or 0))
            edges.append((i, j, score + tie_break))

    pairs = _solve_bipartite_section_matching(len(unmatched_a), len(unmatched_b), edges)
    return [(unmatched_a[i], unmatched_b[j]) for i, j in pairs]


def diff_toc_trees(
    toc_a: list[TocNode],
    toc_b: list[TocNode],
    *,
    chunks_a: list[ChunkRecord] | None = None,
    chunks_b: list[ChunkRecord] | None = None,
    lineage_edges: list[LineageEdge] | None = None,
) -> list[TocDiffNode]:
    """Zero-LLM Evolution-Aware Merkle structural diff with two-stage RENAME/MOVE detection.

    Stage 1: Strict 1-to-1 exact Merkle subtree hash matching for pure renames/renumbers.
    Stage 2 (when chunk snapshots are provided): Chunk-lineage + CSR body-token + heading-stem
             bipartite alignment to recover renamed/renumbered sections even when body text changed.
    """
    map_a = _flatten_toc(toc_a)
    map_b = _flatten_toc(toc_b)

    # Stage 1: Detect renamed sections strictly 1-to-1: path missing in B, new path in B, identical Merkle hash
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

    # Stage 2: Evolution-aware alignment for remaining unmatched sections (handles renamed + edited)
    if chunks_a is not None and chunks_b is not None:
        rem_a = [
            na for sp, na in map_a.items()
            if sp not in map_b and sp not in renamed_sources
        ]
        rem_b = [
            nb for sp, nb in map_b.items()
            if sp not in map_a and sp not in rename_map_b_to_a
        ]
        for src, dst in _evolution_align_unmatched_sections(
            rem_a, rem_b, chunks_a, chunks_b, lineage_edges,
        ):
            rename_map_b_to_a[dst.section_path] = src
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
