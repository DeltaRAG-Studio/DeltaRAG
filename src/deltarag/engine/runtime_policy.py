"""Shared routing policy for the search, chat and tool entry points."""

from __future__ import annotations

import re
from datetime import datetime
from uuid import UUID

from deltarag.engine.identifier_lookup import identifier
from deltarag.engine.retrieval import format_context_envelope
from deltarag.engine.search_evidence import blended_hits
from deltarag.models import SearchHit, SearchResponse

_STRUCTURE = re.compile(
    r"\b(?:chapter|section|appendix|clause|subsection)\b|章节|附录|条款|第.{1,8}[章节条]",
    re.IGNORECASE,
)


def should_route(lab, query, ids, mode, latency):
    if mode == "timeline_diff":
        return bool(lab.routed_retrieval_default or (lab.tree_diff_change_routing and ids))
    if ids and len(ids) == 1 and lab.exact_identifier_retrieval and identifier(query):
        return False
    return bool(
        lab.routed_retrieval_default
        or (lab.intent_routing_default and ids and len(ids) == 1)
        or (lab.adaptive_outline_rerank and latency == "accurate" and _STRUCTURE.search(query))
    )


async def unique_owner(storage, cols, selector):
    try:
        uid = str(UUID(selector))
    except ValueError:
        uid = None
    doc = await storage.get_lineage(uid) if uid and uid == selector else None
    owners = {}
    for col in cols:
        if doc and doc.collection_id == col.collection_id:
            owners[doc.lineage_id] = col
        external = await storage.get_lineage_by_external_id(col.collection_id, selector)
        if external and external.collection_id == col.collection_id:
            owners[external.lineage_id] = col
        if len(owners) > 1:
            return None
    return next(iter(owners.values()), None)


def auto_outline(lab, request, result):
    return bool(
        lab.adaptive_outline_rerank
        and request.latency_mode == "accurate"
        and request.temporal_mode != "timeline_diff"
        and result.search
        and result.search.identifier_match == "none"
        and (
            result.routing_signals.get("query_intent") == "mixed"
            or _STRUCTURE.search(request.query)
        )
    )


async def materialize(storage, route, collection, options, lab):
    from deltarag.engine.term_dependencies import annotate

    result = route.search
    if result is None:
        result = SearchResponse(
            collection=collection.name,
            query=options["query"],
            temporal_mode=options["temporal_mode"],
            latency_mode=options["latency_mode"],
            fusion_mode=options["fusion_mode"],
            section_changes=route.section_changes,
        )
        if not route.drilldown:
            return result
        result.snapshot_valid_time = datetime.fromisoformat(route.routing_signals["valid_time"])
        result.snapshot_tx_time = datetime.fromisoformat(route.routing_signals["tx_time"])
        result.historical_tree_boost = options.get("historical_tree_boost", False)
        result.channels.tree = sum(len(s.chunks) for s in route.drilldown)
        route = route.model_copy(update={"search": result})
    hits = blended_hits(route, options["top_k"])
    valid, known = result.snapshot_valid_time, result.snapshot_tx_time
    if (
        route.outline_rerank
        and route.outline_rerank.citations
        and valid
        and known
        and result.identifier_match == "none"
    ):
        # The model selects node IDs only. Fetch and validate the source again.
        promoted = {}
        existing = {h.chunk.chunk_id: h for h in hits}
        sources = {}
        for ref in route.outline_rerank.citations:
            if ref.lineage_id not in sources:
                facts = await storage.get_lineage_chunks_at(ref.lineage_id, valid, known)
                sources[ref.lineage_id] = {
                    c.chunk_id: c for c in facts if c.collection_id == collection.collection_id
                }
            chunk = sources[ref.lineage_id].get(ref.chunk_id)
            if chunk and chunk.version == ref.version and chunk.page_num == ref.page_num:
                promoted[chunk.chunk_id] = existing.get(chunk.chunk_id) or SearchHit(
                    chunk=chunk,
                    rrf_score=0.0,
                    final_score=0.0,
                    context_envelope=format_context_envelope(chunk),
                )
        hits = list({**promoted, **existing}.values())[: options["top_k"]]
    ids = route.routing_signals.get("scoped_lineage_ids", [])
    if (
        lab.snapshot_citation_binding
        and valid
        and known
        and len(ids) == 1
        and (route.drilldown or route.outline_rerank)
    ):
        from deltarag.engine.identifier_lookup import visible_document

        document = await visible_document(
            storage, collection, ids[0], valid, known, strict=True, bind=True
        )
        if document and document.members:
            hits = [hit.model_copy() for hit in hits]
            for hit in hits:
                version = document.binding(hit.chunk)
                if version:
                    hit.chunk = hit.chunk.model_copy(
                        update={"version": version, "origin_version": hit.chunk.version}
                    )
                    hit.context_envelope = format_context_envelope(hit.chunk)
    if valid and known and lab.term_dependencies:
        await annotate(storage, [h for h in hits if not h.definitions], valid, known)
    if hits and result.result_status == "empty":
        result = result.model_copy(update={"result_status": "ok"})
    result = result.model_copy(update={"hits": hits}, deep=True)
    result.timings.total_ms = route.latency_ms
    return result


async def refine_federated(service, pairs, collections, query, mode, latency, fusion, valid, known):
    """Refine only a majority document's existing slots after the global ranking."""
    from collections import Counter

    from deltarag.engine.outline_rerank import rerank_outline
    from deltarag.engine.routed_retrieval import _drilldown, _one_outline, _query_intent
    from deltarag.models import RoutedSearchRequest, RoutedSearchResponse

    lab = service.cfg.lab
    if (
        not pairs
        or mode == "timeline_diff"
        or not (
            lab.routed_retrieval_default
            or lab.intent_routing_default
            or (lab.adaptive_outline_rerank and latency == "accurate" and _STRUCTURE.search(query))
        )
    ):
        return pairs
    counts = Counter((name, h.chunk.lineage_id) for name, h in pairs)
    (name, lid), count = counts.most_common(1)[0]
    if count * 2 <= len(pairs):
        return pairs
    col = collections[name]
    doc = await service.storage.get_lineage(lid)
    if doc is None or doc.collection_id != col.collection_id:
        return pairs
    outline, rows = await _one_outline(service.storage, doc, valid, known)
    if not outline or any(row.collection_id != col.collection_id for row in rows):
        return pairs
    intent, path = _query_intent(query, outline[3]) if lab.intent_routing_default else (None, "")
    if intent == "content" and not lab.routed_retrieval_default:
        return pairs
    indexes = [i for i, (n, h) in enumerate(pairs) if n == name and h.chunk.lineage_id == lid][:30]
    hits = [pairs[i][1] for i in indexes]
    req = RoutedSearchRequest(
        query=query,
        lineage_id=lid,
        section_path=path,
        top_k=len(indexes),
        temporal_mode=mode,
        latency_mode=latency,
        fusion_mode=fusion,
    )
    sections = await _drilldown(
        service.storage,
        [outline],
        req,
        valid,
        known,
        {lid: rows},
        {},
        Counter((lid, h.chunk.section_path) for h in hits),
        single=False,
    )
    result = SearchResponse(
        collection=name,
        query=query,
        temporal_mode=mode,
        latency_mode=latency,
        fusion_mode=fusion,
        snapshot_valid_time=valid,
        snapshot_tx_time=known,
        hits=[] if intent == "structure" and sections else hits,
    )
    route = RoutedSearchResponse(
        requested_mode="auto",
        selected_mode="blended",
        routing_reason="majority_document",
        routing_signals={"query_intent": intent, "scoped_lineage_ids": [lid]},
        search=result,
        drilldown=sections,
        route_ms=0,
        latency_ms=0,
    )
    if intent != "structure" and auto_outline(lab, req, route):
        route.outline_rerank = await rerank_outline(service, col, req, route, visual=False)
    refined = await materialize(service.storage, route, col, req.model_dump(), lab)
    replacements = {h.chunk.chunk_id: h for h in [*refined.hits, *hits]}
    seen = {h.chunk.chunk_id for i, (_, h) in enumerate(pairs) if i not in indexes}
    for i, hit in zip(indexes, (h for k, h in replacements.items() if k not in seen), strict=False):
        pairs[i] = (name, hit)
    return pairs
