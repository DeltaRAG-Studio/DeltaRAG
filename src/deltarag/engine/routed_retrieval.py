"""Deterministic routing over hybrid search and visible, versioned outline branches."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

from deltarag.engine.change_retrieval import rank_section_changes, section_changes
from deltarag.engine.historical_refs import historical_cross_refs, snapshot_title
from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.engine.toc_semantics import score_toc_soft_scoping
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    DocLineage,
    FusionMode,
    RoutedSearchRequest,
    RoutedSearchResponse,
    TocNode,
    TreeDrilldownSection,
)
from deltarag.providers.base import ModalInput
from deltarag.retrieval_budget import check_query
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc

_STRUCTURAL = re.compile(
    r"\b(?:sections?|chapters?|appendix|appendices|tables?|clauses?|toc|outline)\b"
    r"|第\s*[\d一二三四五六七八九十百零〇两]+\s*[章节条款]|条款|附录|目录|表格",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]+")
_SECTION_LABEL = r"\d+(?:\.\d+)*(?![a-zA-Z0-9_]|\.\d)"
_SECTION_REFERENCE = re.compile(
    rf"\b(?:section|chapter|clause)\s+({_SECTION_LABEL})|§\s*({_SECTION_LABEL})"
    rf"|第\s*({_SECTION_LABEL})\s*[章节条款]", re.IGNORECASE,
)
_HEADING_NUMBER = re.compile(rf"^(?:第\s*)?({_SECTION_LABEL})")
_LOCATE_PREFIX = re.compile(
    r"^(?:(?:find|locate|show|open|go to)\s+(?:me\s+)?|(?:查找|定位|打开|查看)\s*)",
    re.IGNORECASE,
)
_OUTLINE_QUESTION = re.compile(
    r"^which\s+(?:[\w-]+\s+){0,3}(?:subsection|section|chapter|appendix|clause)\b"
    r"|^where\b.*\b(?:look up|find|discuss(?:es)?|describe(?:s)?|explain(?:s)?)\b"
    r"|(?:哪[个一]?[章节条款]|哪一节|哪个附录)",
    re.IGNORECASE,
)
_OUTLINE_MIN = 3
_Outline = tuple[str, int, str, list[TocNode]]


def _nodes(tree: list[TocNode]) -> Iterator[TocNode]:
    for node in tree:
        yield node
        yield from _nodes(node.children)


def _query_intent(query: str, tree: list[TocNode]) -> tuple[str, str]:
    """Only steer away from body search when the visible outline supports the cue."""
    label = " ".join(query.casefold().strip().rstrip("?.。？！").split())
    target = _LOCATE_PREFIX.sub("", label)
    paths = [
        node.section_path for node in _nodes(tree)
        if target in {" ".join(value.casefold().split()) for value in (node.title, node.section_path)}
    ]
    if len(paths) == 1:
        return "structure", paths[0]

    refs = list(_SECTION_REFERENCE.finditer(target))
    if len(refs) != 1:
        return ("mixed", "") if refs or _OUTLINE_QUESTION.search(target) else ("content", "")
    ref = refs[0]
    number = next(value for value in ref.groups() if value is not None)
    paths = [
        node.section_path for node in _nodes(tree)
        if (match := _HEADING_NUMBER.match(node.title.strip())) and match[1] == number
    ]
    if len(paths) != 1:
        return "mixed", ""
    tail = target[ref.end():].strip(" :-–—")
    title = paths[0].rsplit(" > ", 1)[-1].casefold()
    heading_text = _HEADING_NUMBER.sub("", title, count=1).strip(" .:-–—")
    if title.startswith("第"):
        heading_text = re.sub(r"^[章节条款]+\s*", "", heading_text)
    if ref.start() == 0 and (not tail or tail == heading_text):
        return "structure", paths[0]
    return "mixed", paths[0]


def _in_branch(path: str, root: str) -> bool:
    path, root = path.casefold(), root.casefold()
    return not root or path == root or path.startswith(root + " > ")


async def _scope(
    storage: StorageBackend, col: CollectionInfo, req: RoutedSearchRequest
) -> tuple[list[str], DocLineage | None]:
    docs: dict[str, DocLineage] = {}
    ids = dict.fromkeys(list(req.lineage_ids or []) + ([req.lineage_id] if req.lineage_id else []))
    for raw_id in ids:
        try:
            lineage_id = str(UUID(raw_id))
        except (ValueError, TypeError) as exc:
            raise KeyError("Document lineage not found in this collection.") from exc
        doc = await storage.get_lineage(lineage_id)
        if doc is None or doc.collection_id != col.collection_id:
            raise KeyError("Document lineage not found in this collection.")
        docs[doc.lineage_id] = doc
    if req.external_id is not None:
        doc = await storage.get_lineage_by_external_id(col.collection_id, req.external_id)
        if doc is None:
            raise KeyError("Document lineage not found in this collection.")
        docs[doc.lineage_id] = doc
    if (req.lineage_id or req.external_id) and len(docs) != 1:
        raise ValueError("Single-document selectors must refer to the same scoped document.")
    if req.section_path.strip() and len(docs) != 1:
        raise ValueError("section_path requires a single scoped document.")
    return list(docs), next(iter(docs.values())) if len(docs) == 1 else None


async def _one_outline(
    storage: StorageBackend, doc: DocLineage, valid: datetime, tx: datetime,
) -> tuple[_Outline | None, list[ChunkRecord]]:
    chunks = await storage.get_lineage_chunks_at(doc.lineage_id, valid, tx)
    if not chunks:
        return None, []
    version = max(chunk.version for chunk in chunks)
    revision = await storage.get_version(doc.lineage_id, version)
    if revision is None:
        return None, []
    return (doc.lineage_id, version, doc.external_id, revision.toc_tree), chunks


def _branch_scores(
    outlines: list[_Outline], query: str, section: str, priors: dict[tuple[str, str], float],
    hit_paths: Counter[tuple[str, str]], *, single: bool,
) -> list[tuple[float, _Outline, TocNode, list[str]]]:
    terms = set(_TOKEN.findall(query.casefold()))
    scores = []
    for outline in outlines:
        lineage_id, _, _, tree = outline
        for node in _nodes(tree):
            path = node.section_path
            if section and section.casefold() != path.casefold():
                continue
            lexical = len(terms.intersection(_TOKEN.findall(
                " ".join([node.title, path, *node.keyphrases]).casefold()
            ))) / max(1, len(terms))
            dense = priors.get((lineage_id, path), 0.0)
            hits = hit_paths[lineage_id, path]
            matched = [
                name for name, value in (
                    ("section_path", section), ("outline_lexical", lexical),
                    ("outline_vector", dense), ("hybrid_hit", hits),
                ) if value
            ]
            if matched or single:
                score = 3.0 * bool(section) + lexical + 0.35 * dense + 0.2 * hits
                scores.append((score, outline, node, matched or ["outline_order"]))
    return sorted(scores, key=lambda row: (
        -row[0], row[2].page_num or 0, row[2].section_path, row[1][0],
    ))


async def _drilldown(
    storage: StorageBackend, outlines: list[_Outline], req: RoutedSearchRequest,
    valid: datetime, tx: datetime, cached_chunks: dict[str, list[ChunkRecord]],
    priors: dict[tuple[str, str], float], hit_paths: Counter[tuple[str, str]], *, single: bool,
) -> list[TreeDrilldownSection]:
    section = req.section_path.strip()
    ranked = _branch_scores(outlines, req.query, section, priors, hit_paths, single=single)
    sections: list[TreeDrilldownSection] = []
    selected_lineage = None
    for score, (lineage_id, version, external_id, tree), node, matched in ranked:
        path = node.section_path
        if selected_lineage and selected_lineage != lineage_id:
            continue
        if any(s.lineage_id == lineage_id and (
            _in_branch(path, s.section_path) or _in_branch(s.section_path, path)
        ) for s in sections):
            continue
        if lineage_id not in cached_chunks:
            cached_chunks[lineage_id] = await storage.get_lineage_chunks_at(lineage_id, valid, tx)
        visible = cached_chunks[lineage_id]
        chunks = sorted(
            (chunk for chunk in visible if _in_branch(chunk.section_path, path)),
            key=lambda chunk: (chunk.page_num or 0, chunk.section_path, chunk.chunk_id),
        )[:req.max_section_chunks]
        if not chunks:
            continue
        title = snapshot_title(tree, external_id)
        refs = await historical_cross_refs(storage, chunks, outline=tree)
        visible_paths = {chunk.section_path for chunk in visible}
        for key, edges in refs.items():
            refs[key] = [
                edge for edge in edges if not edge.target_section_path
                or any(_in_branch(candidate, edge.target_section_path) for candidate in visible_paths)
            ]
        selected_lineage = lineage_id
        sections.append(TreeDrilldownSection(
            lineage_id=lineage_id, external_id=external_id, version=version, title=title,
            section_path=path, score=round(score, 6), matched_by=matched, toc_nodes=[node],
            chunks=[chunk.model_copy(update={"doc_title": title}) for chunk in chunks],
            cross_refs={key: edges for key, edges in refs.items() if edges},
            at_time=valid, at_tx_time=tx,
        ))
        if len(sections) >= req.max_drilldown_sections:
            break
    return sections


async def routed_search(
    storage: StorageBackend, engine: TemporalRetrievalEngine, col: CollectionInfo,
    req: RoutedSearchRequest, default_fusion: FusionMode, *, change_routing: bool = False,
    image_bytes: bytes | None = None,
) -> RoutedSearchResponse:
    check_query(req.query)
    start = time.perf_counter()
    ids, single = await _scope(storage, col, req)
    now = datetime.now(UTC)
    valid, tx = ensure_utc(req.at_time or now), ensure_utc(req.at_tx_time or now)
    historical = req.temporal_mode == "point_in_time" or req.at_time is not None or req.at_tx_time is not None
    explicit_versions = req.version_a is not None or req.version_b is not None
    if image_bytes and (req.route_mode == "tree_drilldown" or req.section_path.strip() or explicit_versions
                        or req.temporal_mode == "timeline_diff"):
        raise ValueError("Use corpus_hybrid or blended routing for visual queries.")
    if explicit_versions and not change_routing:
        raise ValueError("Version selectors require the tree_diff_change_routing lab setting.")
    if explicit_versions and single is None:
        raise ValueError("Version selectors require a single scoped document.")
    if explicit_versions and req.section_path.strip():
        raise ValueError("Use version selectors or section_path.")
    if change_routing and single and (explicit_versions or (
        req.temporal_mode == "timeline_diff" and not req.section_path.strip()
    )):
        vb = req.version_b
        if vb is None:
            visible = await storage.get_lineage_chunks_at(single.lineage_id, valid, tx)
            if not visible:
                raise KeyError("No document version is visible at the requested snapshot.")
            vb = max(chunk.version for chunk in visible)
        va = req.version_a or max(1, vb - 1)
        before = await storage.get_version(single.lineage_id, va)
        after = await storage.get_version(single.lineage_id, vb)
        if before is None or after is None or (historical and any(
            ensure_utc(version.committed_at) > tx
            or (version.valid_from is not None and ensure_utc(version.valid_from) > valid)
            for version in (before, after)
        )):
            raise KeyError("Requested versions were not found at the requested snapshot.")
        chunks_a, chunks_b = await asyncio.gather(*(
            storage.get_chunks_for_version(single.lineage_id, version) for version in (va, vb)
        ))
        edges_b = (
            await storage.list_lineage_edges(
                single.lineage_id, from_version_exclusive=va, to_version_inclusive=vb,
            )
            if va < vb
            else await storage.list_lineage_edges(single.lineage_id, vb)
        )
        changes = section_changes(
            single.lineage_id, single.external_id, va, vb, before.toc_tree, after.toc_tree,
            chunks_a=chunks_a, chunks_b=chunks_b, lineage_edges=edges_b,
        )
        if changes.changes and req.query.strip():
            changes = rank_section_changes(changes, req.query, req.top_k, chunks_a, chunks_b)
        return RoutedSearchResponse(
            requested_mode=req.route_mode, selected_mode="tree_diff", routing_reason="version_comparison",
            routing_signals={"scoped_lineage_ids": ids, "single_document": True},
            section_changes=changes,
            route_ms=round((time.perf_counter() - start) * 1000, 2),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )
    signal = _STRUCTURAL.search(req.query)
    mode = req.route_mode
    outline, chunks = (None, [])
    if single and mode != "corpus_hybrid":
        outline, chunks = await _one_outline(storage, single, valid, tx)
    node_count = sum(1 for _ in _nodes(outline[3])) if outline else 0
    reason = "explicit_mode"
    intent = None
    intent_path = ""
    if mode == "auto":
        if req.section_path.strip():
            mode, reason = "tree_drilldown", "section_path"
        elif req.intent_routing and outline and req.query.strip() and not image_bytes:
            intent, intent_path = _query_intent(req.query, outline[3])
            if intent_path and not any(_in_branch(chunk.section_path, intent_path) for chunk in chunks):
                intent, intent_path = "content", ""
            mode = {"structure": "tree_drilldown", "content": "corpus_hybrid", "mixed": "blended"}[intent]
            reason = f"intent_{intent}"
        elif node_count >= _OUTLINE_MIN:
            mode, reason = "blended", "single_long_document"
        else:
            mode, reason = "corpus_hybrid", "single_short_or_invisible" if single else "corpus_scope"
    route_ms = (time.perf_counter() - start) * 1000
    search = None
    search_ms = drill_ms = 0.0
    drilldown: list[TreeDrilldownSection] = []
    vector = None
    use_toc_vector = req.tree_boost_enabled and not (historical and not req.historical_tree_boost)
    if mode != "tree_drilldown":
        stage = time.perf_counter()
        embedding = await engine._embed_query_safe(ModalInput(
            text=req.query, image_bytes=image_bytes if engine.embedder.supports_vision else None,
        ), scope=None if image_bytes else engine.cache_scope(col))
        vector = embedding[0]
        search = await engine.search(
            collection=col, query=req.query, image_bytes=image_bytes, query_embedding=embedding, routed_snapshot=True,
            temporal_mode="point_in_time" if historical else req.temporal_mode,
            at_time=valid if historical else None, at_tx_time=tx if historical else None,
            latency_mode=req.latency_mode, fusion_mode=req.fusion_mode or default_fusion,
            top_k=req.top_k, lineage_ids=ids or None, tree_boost_enabled=req.tree_boost_enabled and intent is None,
            historical_tree_boost=req.historical_tree_boost and intent is None,
        )
        search_ms = (time.perf_counter() - stage) * 1000
    scoped = [outline] if outline else []
    counts: Counter[str] = Counter()
    if mode in {"tree_drilldown", "blended"}:
        stage = time.perf_counter()
        hit_paths = Counter(
            (hit.chunk.lineage_id, hit.chunk.section_path) for hit in search.hits
        ) if search and intent is None else Counter()
        counts = Counter(hit.chunk.lineage_id for hit in search.hits) if search else Counter()
        if not single and (search is None or counts):
            catalog = await storage.list_visible_outlines(col.collection_id, valid, tx)
            scoped = [
                row for row in catalog if (not ids or row[0] in ids)
                and sum(1 for _ in _nodes(row[3])) >= _OUTLINE_MIN
            ]
            if search:
                leader = counts.most_common(1)[0][0]
                concentrated = counts[leader] * 2 >= sum(counts.values())
                scoped = [row for row in scoped if concentrated and row[0] == leader]
        section_path = req.section_path.strip() or intent_path
        if scoped and use_toc_vector and search is None and req.query and not section_path:
            vector, _, _ = await engine._embed_query_safe(ModalInput(text=req.query), scope=engine.cache_scope(col))
        priors = {}
        if scoped and use_toc_vector and vector and len(vector) == col.embedding_dim and not intent_path:
            vectors = await storage.get_toc_vectors_for_versions(
                col.collection_id, {(row[0], row[1]) for row in scoped}
            )
            priors = score_toc_soft_scoping(vector, vectors)
        drilldown = await _drilldown(
            storage, scoped, req.model_copy(update={"section_path": intent_path}) if intent_path else req,
            valid, tx, {single.lineage_id: chunks} if single else {},
            priors, hit_paths, single=single is not None and intent is None,
        )
        drill_ms = (time.perf_counter() - stage) * 1000
    return RoutedSearchResponse(
        requested_mode=req.route_mode, selected_mode=mode, routing_reason=reason,
        routing_signals={
            "scoped_lineage_ids": ids, "single_document": single is not None,
            "toc_node_count": node_count, "structural_cue": signal.group() if signal else None,
            "section_path": req.section_path.strip(), "historical": historical,
            "valid_time": valid.isoformat(), "tx_time": tx.isoformat(),
            "hybrid_hit_counts": dict(counts), "outline_candidates": len(scoped),
            **({"query_intent": intent, "intent_section_path": intent_path} if intent else {}),
        },
        search=search, drilldown=drilldown,
        drilldown_status="ok" if drilldown else (
            "not_requested" if mode == "corpus_hybrid" else "no_visible_content"
        ),
        route_ms=round(route_ms, 2), search_ms=round(search_ms, 2),
        drilldown_ms=round(drill_ms, 2), latency_ms=round((time.perf_counter() - start) * 1000, 2),
    )
