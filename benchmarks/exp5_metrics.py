"""Compare the same ordered, physical citations and paired questions across arms."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Any

import numpy as np
from exp5_corpus import Source, normalize, section_matches

SEED = 20261207
DRAWS = 10_000
PAGEINDEX = "pageindex_llm_tree"
MIXED = "pageindex_unversioned_mixed"
CONTRASTS = (
    ("deltarag_routed_auto", "flat_hybrid"),
    ("deltarag_routed_auto", PAGEINDEX),
    ("deltarag_toc_hybrid", "flat_hybrid"),
)
INTENT_CONTRAST = ("deltarag_intent_routing", "deltarag_routed_auto")
QUALITY = (
    "section_hit_at_1", "section_hit_at_5", "page_recall_at_5", "mrr_at_5",
    "ghost_recall_rate", "pit_exact_citation_accuracy", "cross_version_diff_f1",
)


def _matches_change(gold: dict, candidate: dict, doc: str) -> bool:
    if candidate["kind"] != gold["kind"]:
        return False
    for version, side in enumerate(("before", "after"), 1):
        expected, actual = gold[side], candidate[side]
        if expected is None or actual is None:
            if expected is not actual:
                return False
        elif not (
            doc == actual["doc_id"] and version == actual["version"]
            and expected["page"] == actual["page"]
            and section_matches(actual["section"], expected["section"])
        ):
            return False
    return True


def score(
    case: dict, cites: list[dict], changes: list[dict], sources: dict[tuple[str, int], Source],
) -> dict:
    category = case["category"]
    if category == "cross_version_diff":
        remaining = list(case["gold_changes"])
        matches = 0
        for predicted in changes:
            index = next((
                i for i, gold in enumerate(remaining)
                if _matches_change(gold, predicted, case["gold_doc_id"])
            ), None)
            if index is not None:
                remaining.pop(index)
                matches += 1
        return {"cross_version_diff_f1": 2 * matches / (len(case["gold_changes"]) + len(changes))}
    cites = cites[:5]

    def correct_revision(cite: dict) -> bool:
        return (cite["doc_id"], cite["version"]) == (case["gold_doc_id"], case["gold_version"])

    def section(cite: dict) -> bool:
        return correct_revision(cite) and section_matches(cite["section"], case["gold_section_prefix"])

    gold_pages = set(case["gold_pages"])
    pages_retrieved = {cite["page"] for cite in cites if correct_revision(cite)}
    first = next((i for i, cite in enumerate(cites, 1) if section(cite)), 0)
    result = {
        "section_hit_at_1": float(first == 1), "section_hit_at_5": float(first > 0),
        "page_recall_at_5": len(pages_retrieved & gold_pages) / len(gold_pages),
        "mrr_at_5": 1 / first if first else 0.0,
    }
    if category == "bitemporal_pit":
        result["pit_exact_citation_accuracy"] = float(bool(
            cites and section(cites[0]) and cites[0]["page"] in gold_pages
        ))
        result["pit_wrong_revision_at_5"] = float(any(not correct_revision(c) for c in cites))
    if category == "anti_ghost_trap":
        forbidden = normalize(case["forbidden_v1_anchor"])
        result["ghost_recall_rate"] = float(any(
            c["doc_id"] == case["gold_doc_id"] and c["version"] == 1 and
            forbidden in normalize(sources[c["doc_id"], 1].pages[c["page"] - 1])
            for c in cites
        ))
        result["stale_version_at_5"] = float(any(not correct_revision(c) for c in cites))
        result["current_guidance_at_5"] = float(any(
            section(c) and c["page"] in gold_pages for c in cites
        ))
    return result


def aggregate(rows: list[dict]) -> dict:
    if not rows:
        return {"queries": 0}
    values: dict[str, list] = defaultdict(list)
    for row in rows:
        for name, value in row["quality"].items():
            values[name].append(value)
    reports = {name: mean(series) for name, series in values.items()}
    token_key = "llm" if rows[0]["mode"] == "live" else "simulated"
    tokens = [
        row[f"{token_key}_prompt_tokens"] + row[f"{token_key}_completion_tokens"] for row in rows
    ]
    elapsed = [row["latency_ms"] for row in rows]
    reports.update(
        queries=len(rows), metric_counts={name: len(series) for name, series in values.items()},
        query_llm_tokens_mean=mean(tokens), query_llm_tokens_p95=float(np.quantile(tokens, .95)),
        query_latency_p50_ms=float(np.quantile(elapsed, .50)),
        query_latency_p95_ms=float(np.quantile(elapsed, .95)),
        observed_wall_p50_ms=float(np.quantile([r["observed_wall_ms"] for r in rows], .50)),
        observed_wall_p95_ms=float(np.quantile([r["observed_wall_ms"] for r in rows], .95)),
        cost_per_1k_queries_cny=1000 * mean(row["estimated_cny"] for row in rows),
        llm_tokens_kind="provider_reported" if token_key == "llm" else "offline_token_proxy",
    )
    return reports


def _paired_interval(pairs: list[tuple[str, float]]) -> dict:
    groups = defaultdict(list)
    for category, diff in pairs:
        groups[category].append(diff)
    rng = np.random.default_rng(SEED)
    sampled = np.zeros(DRAWS)
    for group in groups.values():
        series = np.asarray(group)
        indices = rng.integers(0, len(series), size=(DRAWS, len(series)))
        sampled += series[indices].sum(axis=1)
    sampled /= len(pairs)
    low, high = np.quantile(sampled, (.025, .975))
    return {
        "paired_queries": len(pairs), "point_delta": mean(diff for _, diff in pairs),
        "ci95_low": float(low), "ci95_high": float(high),
    }


def summarize(rows: list[dict], ingestions: list[dict]) -> dict[str, Any]:
    main: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in rows:
        if row["scale_n"] is None:
            main[row["arm"]][row["query_id"]] = row
    summary = {}
    for arm, indexed in main.items():
        arm_rows = list(indexed.values())
        groups: dict[str, list[dict]] = defaultdict(list)
        for row in arm_rows:
            groups[row["category"]].append(row)
        summary[arm] = {
            **aggregate(arm_rows),
            "by_category": {category: aggregate(group) for category, group in groups.items()},
            "ingestion_llm_tokens": sum(
                r["llm_prompt_tokens"] + r["llm_completion_tokens"] for r in ingestions
                if r["stage"] == "main" and r["system"] == "pageindex" and arm in {PAGEINDEX, MIXED}
            ),
        }
    contrasts = {}
    contrasts_to_run = (*CONTRASTS, INTENT_CONTRAST) if INTENT_CONTRAST[0] in main else CONTRASTS
    for arm, other in contrasts_to_run:
        metrics = {}
        for metric in QUALITY:
            pairs = []
            left, right = main.get(arm, {}), main.get(other, {})
            for qid in sorted(left.keys() & right.keys()):
                a, b = left[qid], right[qid]
                if metric in a["quality"] and metric in b["quality"]:
                    pairs.append((a["category"], a["quality"][metric] - b["quality"][metric]))
            if pairs:
                metrics[metric] = _paired_interval(pairs)
        contrasts[f"{arm} - {other}"] = metrics
    return {
        "arms": summary, "ingestion": ingestions, "bootstrap": {
            "draws": DRAWS, "seed": SEED, "unit": "paired query, stratified by category",
            "contrasts": contrasts,
        },
    }


def scaling_summary(rows: list[dict], sizes: list[int]) -> dict:
    results = {}
    for size in sizes:
        level = [r for r in rows if r["scale_n"] == size]
        results[str(size)] = {
            arm: aggregate([row for row in level if row["arm"] == arm])
            for arm in ("deltarag_routed_auto", PAGEINDEX)
        }
    return {"levels": results}
