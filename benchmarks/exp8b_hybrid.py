"""Exp 8B: full zero-LLM Merkle outline, then page backfill.

The top tier may only choose node ids. Physical pages are copied from a bottom-tier
citation inside that node, otherwise from the best already-indexed text unit, otherwise
from the outline start page. A one-document pool sends its whole outline even when the
bottom tier returns nothing. A multi-document pool sends the full outlines of the two
documents named by bottom-tier citations. Gold labels are not read here.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

import exp5_delta as delta
import exp5_pageindex as pi
import pymupdf
from exp5_corpus import Source, _units, read_pages_and_outline, scaling_variants
from exp5_delta import overlap
from exp5_metrics import DRAWS, QUALITY, SEED, _paired_interval, aggregate, summarize
from exp5_offline import OfflineCompletion
from exp5_run import COLLECTION, Experiment, _citation_inputs
from exp8_hybrid import (
    BLENDED,
    CITATION_CAP,
    DOC_CAP,
    PAGEINDEX,
    account_simulated,
    load_evolution_shortlist,
    rerank_changes,
)
from exp8_hybrid import _rotate as rotate_arms

OUTLINE = "hybrid_outline_v2"
MAIN_ARMS = (BLENDED, OUTLINE, PAGEINDEX)
SCALE_ARMS = (OUTLINE, PAGEINDEX)
HETERO_COLLECTION = "exp8b-hetero"
# Distractors are unversioned background. This stamp is not a disclosure time.
DISTRACTOR_STAMP = datetime(2020, 1, 1, tzinfo=UTC)
SECTION_INSTRUCTION = (
    "Select up to five distinct node_ids from the supplied outline only. "
    "Do not invent node ids. Do not choose or rewrite physical page numbers. "
    "Prefer the most specific relevant node. "
    "An empty list is valid when none apply. "
    'JSON: {"nodes":[{"node_id":"id"}]} in relevance order.'
)


def public_skeleton(nodes: list[dict]) -> list[dict]:
    return [
        {"node_id": node["node_id"], "title": node["title"], "page_span": node["page_span"]}
        for node in nodes
    ]


def build_skeleton(sources: list[Source]) -> list[dict]:
    nodes: list[dict] = []
    seen: set[str] = set()
    for source in sources:
        for section in source.sections:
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
                "page_span": [section.start_page, section.end_page],
            })
    return nodes


def select_outline_sources(
    pool: list[Source], citations: list[dict],
) -> tuple[list[Source], str]:
    """One document in the pool is that document. Otherwise keep two cited documents."""
    doc_ids = {source.doc_id for source in pool}
    if len(doc_ids) <= 1:
        return list(pool)[:DOC_CAP], "single_document_pool"
    by_key = {(source.doc_id, source.version): source for source in pool}
    chosen: list[Source] = []
    seen: set[tuple[str, int]] = set()
    for cite in citations:
        key = _route_key(cite, by_key)
        if key is None or key in seen:
            continue
        seen.add(key)
        chosen.append(by_key[key])
        if len(chosen) == DOC_CAP:
            break
    if not chosen:
        return [], "abstain_no_route"
    return chosen, "routed_top2"


def _route_key(cite: dict, by_key: dict[tuple[str, int], Source]) -> tuple[str, int] | None:
    doc_id = cite.get("doc_id")
    version = cite.get("version")
    if (doc_id, version) in by_key:
        return doc_id, version
    versions = [key for key in by_key if key[0] == doc_id]
    if len(versions) == 1:
        return versions[0]
    return None


def _covers(node_section: str, cited_section: str) -> bool:
    if not cited_section:
        return False
    return cited_section == node_section or cited_section.startswith(node_section + " > ")


def _page_in_span(page: object, start: int, end: int) -> bool:
    return type(page) is int and start <= page <= end


def _cited_page(node: dict, citations: list[dict], *, match_version: bool) -> int | None:
    start, end = node["start_page"], node["end_page"]
    for cite in citations:
        if cite.get("doc_id") != node["doc_id"]:
            continue
        if match_version and cite.get("version") != node["version"]:
            continue
        if not _covers(node["section"], cite.get("section") or ""):
            continue
        if _page_in_span(cite.get("page"), start, end):
            return cite["page"]
    return None


def backfill_page(query: str, node: dict, source: Source, citations: list[dict]) -> tuple[int, str]:
    start, end = node["start_page"], node["end_page"]
    exact = _cited_page(node, citations, match_version=True)
    if exact is not None:
        return exact, "bottom_citation"
    # A one-snapshot ingest stores that snapshot as lineage version 1 even when the
    # source label is version 2. Use its page only when no citation carries the label.
    doc_versions = {
        cite.get("version") for cite in citations if cite.get("doc_id") == node["doc_id"]
    }
    if doc_versions and node["version"] not in doc_versions and len(doc_versions) == 1:
        relabeled = _cited_page(node, citations, match_version=False)
        if relabeled is not None:
            return relabeled, "bottom_citation_relabeled"
    best_page = None
    best_score = 0
    best_order = None
    path = node["section"]
    prefix = path + " > "
    for unit in source.units:
        if unit.modality != "text":
            continue
        section_path = unit.section_path or ""
        if section_path != path and not section_path.startswith(prefix):
            continue
        if not _page_in_span(unit.page_num, start, end):
            continue
        score = overlap(query, unit.text_content or "")
        if score > best_score or (
            score == best_score and score > 0 and best_order is not None
            and unit.reading_order < best_order
        ):
            best_score = score
            best_page = unit.page_num
            best_order = unit.reading_order
    if best_page is not None:
        return best_page, "indexed_chunk"
    return start, "section_start"


def accept_outline(
    result: dict, nodes: list[dict], query: str, sources: list[Source], citations: list[dict],
) -> list[dict]:
    lookup = {node["node_id"]: node for node in nodes}
    by_key = {(source.doc_id, source.version): source for source in sources}
    hits = result.get("nodes") if isinstance(result, dict) else None
    if not isinstance(hits, list) or len(hits) > CITATION_CAP:
        raise ValueError("Expected at most five outline node ids")
    identifiers = []
    for hit in hits:
        if not isinstance(hit, dict) or not isinstance(hit.get("node_id"), str):
            raise TypeError("Outline hit must carry a node_id")
        identifiers.append(hit["node_id"])
    if len(set(identifiers)) != len(hits):
        raise ValueError("Duplicate node citation")
    chosen = []
    for hit in hits:
        node = lookup.get(hit["node_id"])
        if node is None:
            raise ValueError("Node is outside the outline")
        page, page_source = backfill_page(query, node, by_key[node["doc_id"], node["version"]], citations)
        chosen.append({
            "doc_id": node["doc_id"], "version": node["version"], "page": page,
            "section": node["section"], "node_id": node["node_id"],
            "page_span": list(node["page_span"]), "page_source": page_source,
            "origin": "hybrid_outline_v2",
        })
    return chosen


def lexical_outline_result(query: str, nodes: list[dict]) -> dict:
    def haystack(node: dict) -> str:
        return f"{node['title']} {node['section']}"

    ranked = sorted(nodes, key=lambda node: (
        -overlap(query, haystack(node)), node["end_page"] - node["start_page"], node["node_id"],
    ))
    hits = []
    for node in ranked:
        if overlap(query, haystack(node)) <= 0:
            break
        hits.append({"node_id": node["node_id"]})
        if len(hits) == CITATION_CAP:
            break
    return {"nodes": hits}


async def rerank_outline(
    query: str, sources: list[Source], citations: list[dict], completion, mode: str,
    scope: str,
) -> dict:
    nodes = build_skeleton(sources)
    documents: list[list] = []
    for node in nodes:
        pair = [node["doc_id"], node["version"]]
        if pair not in documents:
            documents.append(pair)
    payload = {"query": query, "nodes": public_skeleton(nodes)}
    details = {
        "protocol": "exp8b-outline-v2",
        "outline_scope": scope,
        "bottom_tier": BLENDED,
        "doc_cap": DOC_CAP,
        "node_cap": None,
        "skeleton_fields": ["node_id", "title", "page_span"],
        "skeleton_nodes": len(nodes),
        "skeleton_chars": len(json.dumps(payload["nodes"], ensure_ascii=False)),
        "shortlist_documents": documents,
        "shortlist_node_ids": [node["node_id"] for node in nodes],
        "bottom_citations": [
            {
                "doc_id": cite.get("doc_id"), "version": cite.get("version"),
                "page": cite.get("page"), "section": cite.get("section"),
            }
            for cite in citations[:8]
        ],
        "page_policy": "backfill_bottom_citation_or_indexed_chunk",
        "llm_called": False,
        "model_invoked": False,
    }
    if not nodes:
        details["selected_node_ids"] = []
        return {"citations": [], "details": details}
    if mode == "offline":
        result = lexical_outline_result(query, nodes)
        account_simulated(SECTION_INSTRUCTION, payload, result)
        citations_out = accept_outline(result, nodes, query, sources, citations)
    else:
        citations_out = await pi._ask(
            completion, "rerank_outline", SECTION_INSTRUCTION, payload, 360,
            lambda obj: accept_outline(obj, nodes, query, sources, citations),
        )
        details["model_invoked"] = True
    details["llm_called"] = True
    details["selected_node_ids"] = [cite["node_id"] for cite in citations_out]
    details["page_sources"] = [cite["page_source"] for cite in citations_out]
    return {"citations": citations_out, "details": details}


def read_distractor(path: Path, doc_id: str) -> Source:
    with pymupdf.open(path) as pdf:
        pages, sections = read_pages_and_outline(pdf, doc_id)
        units = _units(pdf, sections, columns=False)
    return Source(
        doc_id, path.stem, 2, DISTRACTOR_STAMP, DISTRACTOR_STAMP,
        sections, pages, units, str(path),
    )


def load_qasper_distractors(datasets: Path) -> tuple[list[Source], list[str]]:
    folder = datasets / "qasper-weak-holdout"
    if not folder.is_dir():
        return [], [f"missing {folder}"]
    sources = []
    errors = []
    for path in sorted(folder.glob("*.pdf")):
        doc_id = "qasper-" + path.stem
        try:
            sources.append(read_distractor(path, doc_id))
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
    return sources, errors


class Exp8BExperiment(Experiment):
    def __init__(self, meter, mode: str, sources: list[Source]) -> None:
        super().__init__(meter, mode, sources, lab_tree_diff=True)
        self.distractors: list[Source] = []
        self.heterogeneous_sizes: list[int] = [17]
        self.distractor_errors: list[str] = []

    async def _query(self, case, arm, collection, available, size):
        if arm != OUTLINE:
            return await Experiment._query(self, case, arm, collection, available, size)
        text, target = _citation_inputs(case)
        if case["category"] == "cross_version_diff":
            shortlist = await load_evolution_shortlist(
                self.svc, collection, target, text, self.receipts,
            )
            ranked = await rerank_changes(text, shortlist, self.completion, self.mode)
            ranked["details"]["protocol"] = "exp8b-outline-v2"
            ranked["details"]["diff_path"] = "exp8_evolution_shortlist_unchanged"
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
        scoped, reason = select_outline_sources(pool, cites)
        ranked = await rerank_outline(
            text, scoped, cites, self.completion, self.mode, reason,
        )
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
                for arm in rotate_arms(MAIN_ARMS, index):
                    await self._record(case, arm, COLLECTION, self.latest, None)
            await self._scale(sizes, sample)
            await self._scale_heterogeneous(sample)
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
                    # Same corpus construction as Exp 8: the harness puts one revision in
                    # the collection. The reranker still does not read gold labels.
                    source = self.sources[case["gold_doc_id"], 2]
                    pool, collection = [source], f"exp8-single-{source.doc_id}"
                    if collection not in singleton:
                        await self._delta_ingest(source, collection, "scaling-singleton")
                        singleton.add(collection)
                self._remember_corpus(str(n), case, pool)
                for arm in rotate_arms(SCALE_ARMS, index):
                    await self._record(case, arm, collection, pool, n)

    async def _scale_heterogeneous(self, sample: list[dict]) -> None:
        sizes = [size for size in self.heterogeneous_sizes if size > 1]
        if not sizes or not sample or not self.distractors:
            self.levels["heterogeneous"] = {
                "ran": False,
                "reason": "skipped" if not sizes else "no_distractors",
                "errors": self.distractor_errors,
            }
            return
        corpus = list(self.latest) + list(self.distractors)
        actual = len(corpus)
        for requested in sizes:
            n = min(requested, actual)
            pool = corpus[:n]
            collection = f"{HETERO_COLLECTION}-{n}"
            for source in pool:
                await self._delta_ingest(source, collection, "heterogeneous")
                if (source.doc_id, source.version) not in self.trees:
                    await self._tree_ingest(source, "heterogeneous")
            label = f"h{n}"
            encoded = 1000 + n
            self.levels[label] = {
                "requested_n": requested, "actual_n": n, "scale_n": encoded,
                "family": "heterogeneous_qasper",
                "collection": collection,
                "corpora": {}, "query_ids": [query["id"] for query in sample],
                "documents": [source.doc_id for source in pool],
            }
            for index, case in enumerate(sample):
                self._remember_corpus(label, case, pool)
                for arm in rotate_arms(SCALE_ARMS, index):
                    await self._record(case, arm, collection, pool, encoded)

    def _remember_corpus(self, label: str, case: dict, pool: list[Source]) -> None:
        self.levels[label]["corpora"][case["id"]] = [
            {
                "doc_id": item.doc_id, "title": item.title, "source": item.origin,
                "source_start": item.source_start, "pages": len(item.pages),
                "nodes": len(item.sections),
            }
            for item in pool
        ]


def _sum_tokens(rows: list[dict], *, live: bool) -> int:
    if not rows:
        return 0
    prompt, completion = (
        ("llm_prompt_tokens", "llm_completion_tokens") if live
        else ("simulated_prompt_tokens", "simulated_completion_tokens")
    )
    return sum(row.get(prompt, 0) + row.get(completion, 0) for row in rows)


def _main_rows(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("scale_n") is None]


def exp8b_scaling_summary(rows: list[dict], sizes: list[int]) -> dict:
    levels = {}
    for size in sizes:
        level = [row for row in rows if row.get("scale_n") == size]
        levels[str(size)] = {
            arm: aggregate([row for row in level if row["arm"] == arm]) for arm in SCALE_ARMS
        }
    hetero = {}
    for row in rows:
        size = row.get("scale_n")
        if isinstance(size, int) and size >= 1000:
            hetero.setdefault(str(size - 1000), []).append(row)
    heterogeneous = {
        label: {
            arm: aggregate([row for row in level if row["arm"] == arm]) for arm in SCALE_ARMS
        }
        for label, level in sorted(hetero.items(), key=lambda item: int(item[0]))
    }
    return {
        "levels": levels,
        "arms": list(SCALE_ARMS),
        "heterogeneous_levels": heterogeneous,
        "heterogeneous_note": (
            "scale_n >= 1000 is the QASPER-distractor ladder. "
            "The plotted levels are the frozen overlapping-extract ladder only."
        ),
    }


def exp8b_summary(rows: list[dict], ingestions: list[dict]) -> dict:
    base = summarize(_main_rows(rows), ingestions)
    main: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in _main_rows(rows):
        main[row["arm"]][row["query_id"]] = row
    contrasts = {}
    leak_metrics = (
        *QUALITY, "stale_version_at_5", "pit_wrong_revision_at_5", "current_guidance_at_5",
    )
    for arm, other in ((OUTLINE, PAGEINDEX), (OUTLINE, BLENDED), (BLENDED, PAGEINDEX)):
        metrics = {}
        left, right = main.get(arm, {}), main.get(other, {})
        for metric in leak_metrics:
            pairs = []
            for qid in sorted(left.keys() & right.keys()):
                left_row, right_row = left[qid], right[qid]
                if metric in left_row["quality"] and metric in right_row["quality"]:
                    pairs.append((
                        left_row["category"],
                        left_row["quality"][metric] - right_row["quality"][metric],
                    ))
            if pairs:
                metrics[metric] = _paired_interval(pairs)
        contrasts[f"{arm} - {other}"] = metrics
    live = bool(rows) and rows[0].get("mode") == "live"
    pageindex_ingest = [
        row for row in ingestions if row["stage"] == "main" and row["system"] == "pageindex"
    ]
    hetero_pageindex = [
        row for row in ingestions
        if row["stage"] == "heterogeneous" and row["system"] == "pageindex"
    ]
    for indexed in main.values():
        arm_rows = list(indexed.values())
        if not arm_rows:
            continue
        arm = arm_rows[0]["arm"]
        base["arms"][arm]["cited_or_predicted_items_mean"] = mean(
            len(row["changes"] or row["citations"]) for row in arm_rows
        )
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
        "outline_main_ingest_llm_tokens": 0,
        "blended_main_ingest_llm_tokens": 0,
        "pageindex_main_ingest_llm_tokens": _sum_tokens(pageindex_ingest, live=live),
        "heterogeneous_pageindex_ingest_llm_tokens": _sum_tokens(hetero_pageindex, live=live),
        "query_token_ratio_vs_pageindex": query_ratio,
        "token_kind": "provider_reported" if live else "offline_token_proxy",
        "note": (
            "Outline and blended ingest spend no LLM tokens. The outline query sends "
            "node_id, title, and page_span only. PageIndex ingest tokens are not charged "
            "to the outline arm. "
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
