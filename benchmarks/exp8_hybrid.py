"""Exp 8 hybrid two-tier protocol.

The bottom tier is DeltaRAG with zero LLM tokens: routed blended retrieval for
sections, and the published high-recall evolution shortlist for changes. The top
tier may only rerank that shortlist. Caps were fixed from the Exp 5 citation and
rerank budgets and the Exp 7B high-recall setting before this run.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from statistics import mean

import exp5_delta as delta
import exp5_pageindex as pi
from exp5_corpus import Source, scaling_variants
from exp5_delta import overlap
from exp5_meter import active_operation
from exp5_metrics import (
    DRAWS,
    PAGEINDEX,
    QUALITY,
    SEED,
    _paired_interval,
    aggregate,
    summarize,
)
from exp5_offline import OfflineCompletion
from exp5_run import COLLECTION, Experiment, _citation_inputs

from deltarag.engine.change_retrieval import rank_section_changes, section_changes

HYBRID = "hybrid_two_tier"
BLENDED = "deltarag_routed_blended"
MAIN_ARMS = (BLENDED, HYBRID, PAGEINDEX)
SCALE_ARMS = (HYBRID, PAGEINDEX)
DOC_CAP = 2
NODE_CAP = 24
EXCERPT_CHARS = 120
DIFF_SHORTLIST = 8
DIFF_SCORE_GAP = 0.0
CITATION_CAP = 5

SECTION_INSTRUCTION = (
    "Rank up to five distinct nodes from the supplied neighborhood only. "
    "Do not invent node ids. Prefer the most specific relevant node. "
    "Choose one physical page inside each node's inclusive page range. "
    "An empty list is valid when none apply. "
    'JSON: {"nodes":[{"node_id":"id","page":1}]} in relevance order.'
)
CHANGE_INSTRUCTION = (
    "Select the single most relevant change from the supplied shortlist. "
    "Use only change_id values that appear in the shortlist. "
    "Do not add pages, sections, or changes that are absent. "
    "An empty list is valid when none apply. "
    'JSON: {"change_ids":["c0"]}.'
)


def _excerpt(source: Source, path: str) -> str:
    own = [
        unit.text_content for unit in source.units
        if unit.modality == "text" and unit.section_path == path and unit.text_content
    ]
    if not own:
        prefix = path + " > "
        own = [
            unit.text_content for unit in source.units
            if unit.modality == "text" and unit.section_path.startswith(prefix) and unit.text_content
        ]
    return " ".join(" ".join(own).split())[:EXCERPT_CHARS]


def _window(source: Source, cited_paths: list[str], limit: int) -> list:
    if limit <= 0:
        return []
    by_path = {section.path: section for section in source.sections}
    ordered = []
    seen: set[str] = set()

    def add(path: str) -> None:
        if path in by_path and path not in seen:
            seen.add(path)
            ordered.append(by_path[path])

    for path in cited_paths:
        parts = path.split(" > ")
        for end in range(1, len(parts) + 1):
            add(" > ".join(parts[:end]))
        prefix = path + " > "
        for section in source.sections:
            rest = section.path[len(prefix):] if section.path.startswith(prefix) else ""
            if rest and " > " not in rest:
                add(section.path)
        if len(ordered) >= limit:
            return ordered[:limit]
    if ordered:
        return ordered[:limit]
    if not source.sections:
        return []
    top = min(section.level for section in source.sections)
    for section in source.sections:
        if section.level == top:
            add(section.path)
        if len(ordered) >= limit:
            break
    return ordered[:limit]


def build_neighborhood(sources: list[Source], citations: list[dict]) -> list[dict]:
    """Keep at most two cited versions and a fixed structural neighborhood of each."""
    by_key = {(source.doc_id, source.version): source for source in sources}
    doc_order: list[tuple[str, int]] = []
    cited: dict[tuple[str, int], list[str]] = {}
    for cite in citations:
        key = (cite.get("doc_id"), cite.get("version"))
        if key not in by_key:
            continue
        if key not in cited:
            if len(doc_order) >= DOC_CAP:
                continue
            doc_order.append(key)
            cited[key] = []
        path = cite.get("section") or ""
        if path and path not in cited[key]:
            cited[key].append(path)
    nodes: list[dict] = []
    seen: set[str] = set()
    for key in doc_order:
        source = by_key[key]
        for section in _window(source, cited[key], NODE_CAP - len(nodes)):
            node_id = f"{source.identifier}/{section.node_id}"
            if node_id in seen:
                continue
            seen.add(node_id)
            nodes.append({
                "node_id": node_id,
                "doc_id": source.doc_id,
                "version": source.version,
                "title": section.title,
                "section": section.path,
                "start_page": section.start_page,
                "end_page": section.end_page,
                "excerpt": _excerpt(source, section.path),
            })
        if len(nodes) >= NODE_CAP:
            break
    return nodes[:NODE_CAP]


def public_nodes(nodes: list[dict]) -> list[dict]:
    fields = ("node_id", "title", "section", "start_page", "end_page", "excerpt")
    return [{field: node[field] for field in fields} for node in nodes]


def accept_sections(result: dict, nodes: list[dict]) -> list[dict]:
    lookup = {node["node_id"]: node for node in nodes}
    hits = result.get("nodes") if isinstance(result, dict) else None
    if not isinstance(hits, list) or len(hits) > CITATION_CAP:
        raise ValueError("Expected at most five neighborhood citations")
    identifiers = [hit.get("node_id") for hit in hits]
    if len(set(identifiers)) != len(hits):
        raise ValueError("Duplicate node citation")
    citations = []
    for hit in hits:
        node = lookup.get(hit.get("node_id"))
        page = hit.get("page")
        if node is None or type(page) is not int:
            raise ValueError("Node is outside the shortlist")
        if not node["start_page"] <= page <= node["end_page"]:
            raise ValueError("Citation page outside its node")
        citations.append({
            "doc_id": node["doc_id"], "version": node["version"], "page": page,
            "section": node["section"], "node_id": node["node_id"], "origin": "hybrid_rerank",
        })
    return citations


def lexical_section_result(query: str, nodes: list[dict]) -> dict:
    def haystack(node: dict) -> str:
        return f"{node['title']} {node['section']} {node['excerpt']}"

    ranked = sorted(nodes, key=lambda node: (
        -overlap(query, haystack(node)), node["end_page"] - node["start_page"], node["node_id"],
    ))
    hits = []
    for node in ranked:
        if overlap(query, haystack(node)) <= 0:
            break
        hits.append({"node_id": node["node_id"], "page": node["start_page"]})
        if len(hits) == CITATION_CAP:
            break
    return {"nodes": hits}


def _change_row(index: int, change, doc_id: str) -> dict:
    def side(version: int, page: int | None, section: str | None) -> dict | None:
        if page is None:
            return None
        return {
            "doc_id": doc_id, "version": version, "page": page,
            "section": section or change.section_path,
        }

    prediction = {
        "kind": change.change_type,
        "before": side(1, change.page_a, change.previous_section_path or change.section_path),
        "after": side(2, change.page_b, change.section_path),
    }
    return {
        "change_id": f"c{index}",
        "kind": change.change_type,
        "title": change.title,
        "section": change.section_path,
        "previous_title": change.previous_section_path or "",
        "previous_section": change.previous_section_path or "",
        "page_a": change.page_a,
        "page_b": change.page_b,
        "prediction": prediction,
    }


def public_changes(shortlist: list[dict]) -> list[dict]:
    fields = (
        "change_id", "kind", "title", "section", "previous_title",
        "previous_section", "page_a", "page_b",
    )
    return [{field: item[field] for field in fields} for item in shortlist]


def accept_changes(result: dict, shortlist: list[dict]) -> list[dict]:
    allowed = {item["change_id"]: item["prediction"] for item in shortlist}
    values = result.get("change_ids") if isinstance(result, dict) else None
    if (
        not isinstance(values, list) or len(values) > CITATION_CAP
        or len(set(values)) != len(values)
        or any(value not in allowed for value in values)
    ):
        raise ValueError("change_ids must be distinct shortlist ids")
    return [allowed[value] for value in values]


def lexical_change_result(query: str, shortlist: list[dict]) -> dict:
    def haystack(item: dict) -> str:
        return " ".join((
            item["kind"], item["title"], item["section"],
            item["previous_title"], item["previous_section"],
        ))

    ranked = sorted(
        shortlist, key=lambda item: (-overlap(query, haystack(item)), item["change_id"]),
    )
    if not ranked or overlap(query, haystack(ranked[0])) <= 0:
        return {"change_ids": []}
    return {"change_ids": [ranked[0]["change_id"]]}


def account_simulated(instruction: str, data: dict, result: dict) -> None:
    scope = active_operation.get()
    if scope is None:
        return
    scope.simulated_prompt_tokens += (len(instruction) + len(json.dumps(data, ensure_ascii=False)) + 3) // 4
    scope.simulated_completion_tokens += (len(json.dumps(result, ensure_ascii=False)) + 3) // 4


async def _complete_sections(query: str, nodes: list[dict], completion, mode: str) -> list[dict]:
    payload = {"query": query, "nodes": public_nodes(nodes)}
    if mode == "offline":
        result = lexical_section_result(query, nodes)
        account_simulated(SECTION_INSTRUCTION, payload, result)
        return accept_sections(result, nodes)
    return await pi._ask(
        completion, "rerank_sections", SECTION_INSTRUCTION, payload, 360,
        lambda obj: accept_sections(obj, nodes),
    )


async def _complete_changes(query: str, shortlist: list[dict], completion, mode: str) -> list[dict]:
    payload = {"query": query, "changes": public_changes(shortlist)}
    if mode == "offline":
        result = lexical_change_result(query, shortlist)
        account_simulated(CHANGE_INSTRUCTION, payload, result)
        return accept_changes(result, shortlist)
    return await pi._ask(
        completion, "rerank_changes", CHANGE_INSTRUCTION, payload, 240,
        lambda obj: accept_changes(obj, shortlist),
    )


async def rerank_neighborhood(
    query: str, sources: list[Source], citations: list[dict], completion, mode: str,
) -> dict:
    nodes = build_neighborhood(sources, citations)
    documents: list[list] = []
    for node in nodes:
        pair = [node["doc_id"], node["version"]]
        if pair not in documents:
            documents.append(pair)
    details = {
        "bottom_tier": BLENDED,
        "doc_cap": DOC_CAP,
        "node_cap": NODE_CAP,
        "shortlist_documents": documents,
        "shortlist_node_ids": [node["node_id"] for node in nodes],
        "llm_called": bool(nodes),
    }
    if not nodes:
        details["selected_node_ids"] = []
        return {"citations": [], "details": details}
    citations_out = await _complete_sections(query, nodes, completion, mode)
    details["selected_node_ids"] = [cite["node_id"] for cite in citations_out]
    return {"citations": citations_out, "details": details}


async def load_evolution_shortlist(svc, collection: str, target: str, query: str, receipts) -> list[dict]:
    receipt = receipts[collection, target, 2]
    storage = svc.storage
    lineage = receipt.lineage_id
    before, after = await asyncio.gather(
        storage.get_version(lineage, 1), storage.get_version(lineage, 2),
    )
    if before is None or after is None:
        raise RuntimeError(f"Missing version pair for {target}")
    chunks_a, chunks_b = await asyncio.gather(
        storage.get_chunks_for_version(lineage, 1),
        storage.get_chunks_for_version(lineage, 2),
    )
    edges = await storage.list_lineage_edges(
        lineage, from_version_exclusive=1, to_version_inclusive=2,
    )
    raw = section_changes(
        lineage, target, 1, 2, before.toc_tree, after.toc_tree,
        chunks_a=chunks_a, chunks_b=chunks_b, lineage_edges=edges,
    )
    ranked = rank_section_changes(
        raw, query, DIFF_SHORTLIST, chunks_a, chunks_b, score_gap_ratio=DIFF_SCORE_GAP,
    )
    return [_change_row(i, change, target) for i, change in enumerate(ranked.changes[:DIFF_SHORTLIST])]


async def rerank_changes(query: str, shortlist: list[dict], completion, mode: str) -> dict:
    details = {
        "bottom_tier": "evolution_section_changes",
        "score_gap_ratio": DIFF_SCORE_GAP,
        "diff_shortlist": DIFF_SHORTLIST,
        "shortlist": public_changes(shortlist),
        "llm_called": bool(shortlist),
    }
    if not shortlist:
        details["selected_change_ids"] = []
        return {"changes": [], "details": details}
    chosen = await _complete_changes(query, shortlist, completion, mode)
    details["selected_change_ids"] = [
        item["change_id"] for item in shortlist if any(item["prediction"] is row for row in chosen)
    ]
    return {"changes": chosen, "details": details}


def _rotate(arms: tuple[str, ...], index: int) -> tuple[str, ...]:
    cut = index % len(arms)
    return arms[cut:] + arms[:cut]


class Exp8Experiment(Experiment):
    async def _query(
        self, case: dict, arm: str, collection: str, available: list[Source], size: int | None,
    ):
        if arm != HYBRID:
            return await super()._query(case, arm, collection, available, size)
        text, target = _citation_inputs(case)
        if case["category"] == "cross_version_diff":
            shortlist = await load_evolution_shortlist(
                self.svc, collection, target, text, self.receipts,
            )
            ranked = await rerank_changes(text, shortlist, self.completion, self.mode)
            return [], ranked["changes"], ranked["details"]
        valid = known = None
        pool = list(available)
        if case["category"] == "bitemporal_pit":
            visible, valid, known = self._historical(case, target)
            pool = [visible]
        elif target is not None:
            pool = [source for source in available if source.doc_id == target]
        cites, detail = await delta.retrieve(
            self.svc, collection, BLENDED, text, self.meter,
            target=target, valid=valid, known=known,
        )
        ranked = await rerank_neighborhood(text, pool, cites, self.completion, self.mode)
        return ranked["citations"], [], {**detail, **ranked["details"]}

    async def run(self, root, settings, cases, sizes, sample) -> None:
        self.svc, live_completion = await delta.open_service(root, self.meter, settings)
        self.svc.cfg.lab.tree_diff_change_routing = True
        if live_completion:
            self.completion = live_completion
        elif not isinstance(self.completion, OfflineCompletion):
            self.completion = OfflineCompletion()
        try:
            for source in self.sources.values():
                await self._delta_ingest(source, COLLECTION, "main")
                await self._tree_ingest(source, "main")
            for index, case in enumerate(cases):
                for arm in _rotate(MAIN_ARMS, index):
                    await self._record(case, arm, COLLECTION, self.latest, None)
            await self._scale(sizes, sample)
        finally:
            try:
                await self.svc.stop()
            finally:
                if live_completion:
                    await live_completion.client.aclose()

    async def _scale(self, sizes: list[int], sample: list[dict]) -> None:
        variants = scaling_variants(self.latest, max(0, max(sizes, default=0) - len(self.latest)))
        ingested = 0
        singleton: set[str] = set()
        for n in sizes:
            while n > 1 and ingested < n - len(self.latest):
                source = variants[ingested]
                await self._delta_ingest(source, COLLECTION, "scaling")
                await self._tree_ingest(source, "scaling")
                ingested += 1
            available = self.latest + variants[:ingested]
            self.levels[str(n)] = {"corpora": {}, "query_ids": [query["id"] for query in sample]}
            for index, case in enumerate(sample):
                collection = COLLECTION
                pool = available
                if n == 1:
                    source = self.sources[case["gold_doc_id"], 2]
                    pool, collection = [source], f"exp8-single-{source.doc_id}"
                    if collection not in singleton:
                        await self._delta_ingest(source, collection, "scaling-singleton")
                        singleton.add(collection)
                self.levels[str(n)]["corpora"][case["id"]] = [
                    {
                        "doc_id": item.doc_id, "title": item.title, "source": item.origin,
                        "source_start": item.source_start, "pages": len(item.pages),
                        "nodes": len(item.sections),
                    }
                    for item in pool
                ]
                for arm in _rotate(SCALE_ARMS, index):
                    await self._record(case, arm, collection, pool, n)


def _sum_tokens(rows: list[dict], *, live: bool) -> int:
    if not rows:
        return 0
    prompt, completion = (
        ("llm_prompt_tokens", "llm_completion_tokens") if live
        else ("simulated_prompt_tokens", "simulated_completion_tokens")
    )
    return sum(row.get(prompt, 0) + row.get(completion, 0) for row in rows)


def exp8_scaling_summary(rows: list[dict], sizes: list[int]) -> dict:
    levels = {}
    for size in sizes:
        level = [row for row in rows if row["scale_n"] == size]
        levels[str(size)] = {
            arm: aggregate([row for row in level if row["arm"] == arm]) for arm in SCALE_ARMS
        }
    return {"levels": levels, "arms": list(SCALE_ARMS)}


def exp8_summary(rows: list[dict], ingestions: list[dict]) -> dict:
    """Paired bootstrap plus explicit ingest accounting for the hybrid arm."""
    base = summarize(rows, ingestions)
    main: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in rows:
        if row["scale_n"] is None:
            main[row["arm"]][row["query_id"]] = row
    contrasts = {}
    leak_metrics = (
        *QUALITY, "stale_version_at_5", "pit_wrong_revision_at_5", "current_guidance_at_5",
    )
    for arm, other in ((HYBRID, PAGEINDEX), (HYBRID, BLENDED), (BLENDED, PAGEINDEX)):
        metrics = {}
        left, right = main.get(arm, {}), main.get(other, {})
        for metric in leak_metrics:
            pairs = []
            for qid in sorted(left.keys() & right.keys()):
                a, b = left[qid], right[qid]
                if metric in a["quality"] and metric in b["quality"]:
                    pairs.append((a["category"], a["quality"][metric] - b["quality"][metric]))
            if pairs:
                metrics[metric] = _paired_interval(pairs)
        contrasts[f"{arm} - {other}"] = metrics
    live = bool(rows) and rows[0].get("mode") == "live"
    pageindex_ingest = [
        row for row in ingestions
        if row["stage"] == "main" and row["system"] == "pageindex"
    ]
    for arm, indexed in main.items():
        arm_rows = list(indexed.values())
        base["arms"][arm]["cited_or_predicted_items_mean"] = mean(
            len(row["changes"] or row["citations"]) for row in arm_rows
        ) if arm_rows else 0
    query_ratio = {}
    page_mean = base["arms"].get(PAGEINDEX, {}).get("query_llm_tokens_mean")
    for arm, report in base["arms"].items():
        tokens = report.get("query_llm_tokens_mean")
        query_ratio[arm] = (tokens / page_mean) if page_mean else None
    base["bootstrap"] = {
        "draws": DRAWS, "seed": SEED, "unit": "paired query, stratified by category",
        "contrasts": contrasts,
    }
    base["cost_accounting"] = {
        "hybrid_main_ingest_llm_tokens": 0,
        "blended_main_ingest_llm_tokens": 0,
        "pageindex_main_ingest_llm_tokens": _sum_tokens(pageindex_ingest, live=live),
        "query_token_ratio_vs_pageindex": query_ratio,
        "token_kind": "provider_reported" if live else "offline_token_proxy",
        "note": (
            "Hybrid and blended ingest spend no LLM tokens. PageIndex ingest tokens are the "
            "full per-node summary build and are not charged to the hybrid arm. "
            + (
                "Provider token totals include cache-replayed responses. "
                "billing.json is this process's new ledger, and account_invoice_verified is false."
                if live else
                "Offline numbers are a character/4 proxy of the model-visible payload, "
                "not a provider invoice."
            )
        ),
    }
    return base
