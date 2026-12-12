"""Run and checkpoint Exp 5 over all revisions and the nested scaling ladder."""

from __future__ import annotations

import random
from datetime import datetime
from pathlib import Path
from time import perf_counter

import exp5_delta as delta
import exp5_pageindex as pi
from exp5_corpus import Source, scaling_variants
from exp5_ground_truth import visible_revision
from exp5_meter import Meter, operation
from exp5_metrics import MIXED, PAGEINDEX, SEED, score
from exp5_offline import OfflineCompletion

COLLECTION = "exp5"
LAB_TREE_DIFF = "deltarag_lab_tree_diff"
PRIMARY_ARMS = (*delta.ARMS, PAGEINDEX)


def sample_for_scaling(cases: list[dict], count: int) -> list[dict]:
    rng = random.Random(SEED)
    grouped = {}
    for query in cases:
        if query["category"] == "multi_doc_corpus":
            grouped.setdefault(query["gold_doc_id"], []).append(query)
    for pool in grouped.values():
        rng.shuffle(pool)
    result = []
    while grouped and len(result) < count:
        for key in sorted(grouped):
            result.append(grouped[key].pop())
            if not grouped[key]:
                del grouped[key]
            if len(result) == count:
                break
    return result


def _citation_inputs(case: dict) -> tuple[str, str | None]:
    # This is the entire ordinary question input. Gold labels go only to score().
    return case["query"], case.get("target_doc_id")


class Experiment:
    def __init__(
        self, meter: Meter, mode: str, sources: list[Source], *,
        lab_tree_diff: bool = False, intent_routing: bool = False,
    ) -> None:
        self.lab_tree_diff = lab_tree_diff
        self.intent_routing = intent_routing
        self.meter = meter
        self.mode = mode
        self.sources = {(r.doc_id, r.version): r for r in sources}
        self.latest = [r for r in sources if r.version == 2]
        self.rows = []
        self.ingestions = []
        self.receipts = {}
        self.trees = {}
        self.levels = {}
        self.completion = OfflineCompletion()

    async def _delta_ingest(self, source: Source, collection: str, stage: str) -> None:
        key = f"{stage}:delta:{source.identifier}"
        with operation("ingest:" + key) as scope:
            start = perf_counter()
            receipt = await delta.ingest(self.svc, collection, source, self.meter)
        self.receipts[collection, source.doc_id, source.version] = receipt
        row = {
            **scope.stats(), "stage": stage, "system": "delta", "source": source.identifier,
            "nodes": len(source.sections), "delta_summary": receipt.summary.model_dump(mode="json"),
            "observed_wall_ms": (perf_counter() - start) * 1000,
        }
        row["latency_ms"] = row["observed_wall_ms"] + row["cached_provider_latency_ms"]
        self._ingestion_row(key, row)

    async def _tree_ingest(self, source: Source, stage: str) -> None:
        key = f"{stage}:pageindex:{source.identifier}"
        with operation("ingest:" + key) as scope:
            start = perf_counter()
            tree = await pi.build_tree(
                source, self.completion, self.meter.cache if self.mode == "live" else None,
            )
        self.trees[source.doc_id, source.version] = tree
        row = {
            **scope.stats(), "stage": stage, "system": "pageindex", "source": source.identifier,
            "nodes": len(tree.nodes), "summaries_written_by_full_build": len(tree.nodes) + 1,
            "observed_wall_ms": (perf_counter() - start) * 1000,
        }
        row["latency_ms"] = row["observed_wall_ms"] + row["cached_provider_latency_ms"]
        if source.version == 2 and stage == "main":
            prior = self.sources[source.doc_id, 1]
            old, new = (
                {n["section"]: n["excerpt"] for n in pi._ingestion_nodes(r)}
                for r in (prior, source)
            )
            changed = sum(old.get(path) != excerpt for path, excerpt in new.items())
            row["revision_recompute"] = {
                "v2_nodes_recomputed": len(tree.nodes), "new_or_changed_summary_input_nodes": changed,
                "removed_nodes": len(old.keys() - new.keys()),
                "node_recompute_amplification": len(new) / changed if changed else None,
                "v1_nodes": len(old), "root_recomputed": True,
            }
        self._ingestion_row(key, row)

    def _ingestion_row(self, key: str, row: dict) -> None:
        cache_key = f"{self.meter.run_id}:ingestion:{key}"
        previous = self.meter.cache.get(cache_key)
        if previous is None:
            self.meter.cache.put(cache_key, row)
        self.ingestions.append(previous or row)

    def _historical(self, case: dict, target: str) -> tuple[Source, datetime, datetime]:
        valid = datetime.fromisoformat(case["at_valid_time"])
        known = datetime.fromisoformat(case["as_known_at"])
        sources = [self.sources[target, v] for v in (1, 2)]
        visible = visible_revision(sources, valid, known)
        # The fixture's knowledge dates describe replay, mapped to real transaction timestamps.
        last_known = max(x.version for x in sources if x.known_from <= known)
        receipt = self.receipts[COLLECTION, target, last_known]
        return visible, valid, receipt.committed_at

    async def _diff(self, arm: str, text: str, target: str) -> tuple[list[dict], dict]:
        if arm == LAB_TREE_DIFF:
            return await delta.retrieve_section_changes(self.svc, COLLECTION, text, target)
        if arm == PAGEINDEX:
            changes = await pi.compare(text, [self.trees[target, v] for v in (1, 2)], self.completion)
            return changes, {"visible_versions": [1, 2]}
        # Run the arm's retrieval on each side and rank the service's Merkle TOC comparison.
        pair = []
        diagnostics = []
        for version in (1, 2):
            source = self.sources[target, version]
            receipt = self.receipts[COLLECTION, target, version]
            cites, detail = await delta.retrieve(
                self.svc, COLLECTION, arm, text, self.meter, target=target,
                valid=source.valid_from, known=receipt.committed_at,
            )
            pair.append(cites)
            diagnostics.append(detail)
        diff = await self.svc.compare_versions(
            collection_name=COLLECTION, external_id=target, version_a=1, version_b=2,
        )
        return delta.changes_from_toc(diff.toc_diff, text, target, *pair), {
            "revision_retrieval": diagnostics, "unranked_evolution_counts": diff.summary,
        }

    async def _query(
        self, case: dict, arm: str, collection: str, available: list[Source], size: int | None,
    ) -> tuple[list[dict], list[dict], dict]:
        text, target = _citation_inputs(case)
        category = case["category"]
        if category == "cross_version_diff":
            changes, details = await self._diff(arm, text, target)
            return [], changes, details
        valid = known = None
        if category == "bitemporal_pit":
            visible, valid, known = self._historical(case, target)
            available = [visible]
        elif target is not None:
            available = [r for r in available if r.doc_id == target]
        if arm in delta.ARMS or arm == delta.INTENT_ARM:
            cites, detail = await delta.retrieve(
                self.svc, collection, arm, text, self.meter, target=target, valid=valid, known=known,
            )
            return cites, [], detail
        if arm == MIXED:
            # Present both versions and the true temporal request, with no application-side gate.
            available = [self.sources[target, v] for v in (1, 2)]
            if category == "bitemporal_pit":
                text += (
                    f" Use content effective at {case['at_valid_time']} "
                    f"as known at {case['as_known_at']}."
                )
            else:
                text += " Use the latest operative edition."
        trees = [self.trees[r.doc_id, r.version] for r in available]
        cites, selected = await pi.retrieve(
            text, trees, self.completion, route_documents=(target is None or size is not None),
        )
        return cites, [], {"visible_trees": [r.identifier for r in available], "selected_trees": selected}

    async def _record(
        self, case: dict, arm: str, collection: str, available: list[Source], size: int | None,
    ) -> None:
        scope_name = f"query:{size or 'main'}:{case['id']}:{arm}"
        key = f"{self.meter.run_id}:result:{scope_name}"
        previous = self.meter.cache.get(key)
        if previous is not None:
            self.rows.append(previous)
            return
        with operation(scope_name) as scope:
            start = perf_counter()
            cites, changes, details = await self._query(case, arm, collection, available, size)
            duration = (perf_counter() - start) * 1000
        self.meter.check()
        failed = {r["request_key"] for r in scope.requests} - {
            r["request_key"] for r in scope.requests if r["state"] == "metered"
        }
        if failed and (arm in delta.ARMS or arm == delta.INTENT_ARM):
            raise RuntimeError(f"Unreconciled retrieval HTTP failure in {scope_name}")
        stats = scope.stats()
        row = {
            **stats, "mode": self.mode, "query_id": case["id"], "category": case["category"],
            "arm": arm, "scale_n": size, "query": case["query"], "citations": cites,
            "changes": changes, "details": details, "observed_wall_ms": duration,
            "latency_ms": duration + stats["cached_provider_latency_ms"],
            "quality": score(case, cites, changes, self.sources),
        }
        self.meter.cache.put(key, row)
        self.rows.append(row)

    async def run(self, root: Path, settings: Path | None, cases: list[dict], sizes: list[int],
                  sample: list[dict]) -> None:
        self.svc, live_completion = await delta.open_service(root, self.meter, settings)
        self.svc.cfg.lab.tree_diff_change_routing = self.lab_tree_diff
        if live_completion:
            self.completion = live_completion
        try:
            for source in self.sources.values():
                await self._delta_ingest(source, COLLECTION, "main")
                await self._tree_ingest(source, "main")
            for i, case in enumerate(cases):
                arms = PRIMARY_ARMS
                if self.intent_routing and case["category"] != "cross_version_diff":
                    arms = (*arms, delta.INTENT_ARM)
                offset = i % len(arms)
                arms = arms[offset:] + arms[:offset]
                if case["category"] in {"anti_ghost_trap", "bitemporal_pit"}:
                    arms = (*arms, MIXED)
                if self.lab_tree_diff and case["category"] == "cross_version_diff":
                    arms = (*arms, LAB_TREE_DIFF)
                for arm in arms:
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
        singleton = set()
        for n in sizes:
            while n > 1 and ingested < n - len(self.latest):
                source = variants[ingested]
                await self._delta_ingest(source, COLLECTION, "scaling")
                await self._tree_ingest(source, "scaling")
                ingested += 1
            available = self.latest + variants[:ingested]
            self.levels[str(n)] = {
                "corpora": {}, "query_ids": [q["id"] for q in sample],
            }
            for i, case in enumerate(sample):
                collection = COLLECTION
                pool = available
                if n == 1:
                    source = self.sources[case["gold_doc_id"], 2]
                    pool, collection = [source], f"exp5-single-{source.doc_id}"
                    if collection not in singleton:
                        await self._delta_ingest(source, collection, "scaling-singleton")
                        singleton.add(collection)
                self.levels[str(n)]["corpora"][case["id"]] = [
                    {"doc_id": r.doc_id, "title": r.title, "source": r.origin,
                     "source_start": r.source_start, "pages": len(r.pages), "nodes": len(r.sections)}
                    for r in pool
                ]
                arms = ("deltarag_routed_auto", PAGEINDEX)
                for arm in arms if i % 2 == 0 else reversed(arms):
                    await self._record(case, arm, collection, pool, n)
