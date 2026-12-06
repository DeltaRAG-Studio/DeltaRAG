"""Report Exp 3 quality, paired document-cluster intervals and failure examples."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from multimodal_e2e_run import MODES, specs
from summarize_full_retrieval import bootstrap_differences

from deltarag.engine.benchmark_metrics import ndcg_at_k

SEED = 20261206
DRAWS = 10_000


def overlap(box: dict | None, gold: list[float]) -> float:
    if box is None:
        return 0.0
    l, t, r, b = gold
    a = (r - l) * (b - t)
    b_area = max(0.0, box["r"] - box["l"]) * max(0.0, box["b"] - box["t"])
    intersection = max(0.0, min(r, box["r"]) - max(l, box["l"])) * max(
        0.0, min(b, box["b"]) - max(t, box["t"])
    )
    return intersection / (a + b_area - intersection)


def query_scores(row: dict, gold: dict) -> list[float]:
    labels = [gold]
    if row["mode"] == "image_to_image":
        labels += [gold | extra for extra in gold.get("image_additional_relevance", [])]
    pages = list(dict.fromkeys((g["document"], g.get("version", 1), g["page"]) for g in labels))
    hit_pages = []
    hit_regions = []
    for position, hit in enumerate(row["hits"][:4]):
        location = hit["document"], hit["version"], hit["page"]
        page_id = pages.index(location) if location in pages else len(pages) + position
        hit_pages.append(page_id)
        hit_regions.append(
            next(
                (
                    i
                    for i, g in enumerate(labels)
                    if location == (g["document"], g.get("version", 1), g["page"])
                    and overlap(hit["bbox"], g["bbox"]) >= 0.5
                ),
                len(labels) + position,
            )
        )

    def unique_ranking(ranking: list[int], relevant: int) -> list[int]:
        seen = set()
        output = []
        for position, value in enumerate(ranking):
            output.append(value if value not in seen else relevant + 4 + position)
            seen.add(value)
        return output

    return [
        len({page for page in hit_pages if page < len(pages)}) / len(pages),
        float(bool(hit_pages and hit_pages[0] < len(pages))),
        float(any(region < len(labels) for region in hit_regions)),
        ndcg_at_k(
            unique_ranking(hit_regions, len(labels)), dict.fromkeys(range(len(labels)), 1), 4
        ),
        ndcg_at_k(unique_ranking(hit_pages, len(pages)), dict.fromkeys(range(len(pages)), 1), 4),
        len({region for region in hit_regions if region < len(labels)}) / len(labels),
        row["wall_ms_shared_recall"] + row["wall_ms_arm_stage"],
    ]


def cost_rows(directory: Path) -> dict:
    billing = json.loads((directory / "billing.json").read_text())
    by_scope = defaultdict(lambda: [0, 0, 0.0, 0])
    for row in billing["requests"]:
        scope = by_scope[row["scope"]]
        scope[0] += 1
        usage = row.get("usage") or {}
        tokens = usage.get("total_tokens")
        if tokens is None:
            scope[3] += 1
            continue
        scope[1] += tokens
        image = usage.get("image_tokens", 0)
        scope[2] += (
            tokens * 0.5
            if row["model"] == "qwen3-vl-rerank"
            else 1.8 * image + 0.7 * max(0, tokens - image)
        ) / 1_000_000
    return by_scope


def independent_latency(directory: Path, queries: dict, families: dict) -> dict:
    path = directory / "timed_queries.jsonl"
    if not path.exists():
        return {}
    arms = defaultdict(dict)
    for line in path.read_text().splitlines():
        row = json.loads(line)
        query, arm = row["query_id"], row["arm"]
        if query not in queries or query in arms[arm]:
            raise ValueError(f"Unexpected or duplicate independent query {query}/{arm}")
        arms[arm][query] = row["wall_ms_independent_query"]
    baseline = "region:n20:1:1"
    ordered = sorted(arms[baseline])
    expected = {f"{view}:n{n}:1:1" for view in ("page", "region") for n in (4, 8, 12, 20)}
    if (
        len(ordered) != 54
        or set(arms) != expected
        or any(set(rows) != set(ordered) for rows in arms.values())
    ):
        raise ValueError("Independent timing sweep does not match the fixed document sample")
    document_groups = defaultdict(list)
    for index, query in enumerate(ordered):
        document_groups[families[queries[query]["document"]]].append(index)
    clusters = list(document_groups.values())
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, len(clusters), size=(DRAWS, len(clusters)))
    arrays = {arm: np.array([rows[key] for key in ordered]) for arm, rows in arms.items()}

    def intervals(array):
        return np.array(
            [
                np.quantile(
                    array[np.concatenate([clusters[cluster] for cluster in draw])], [0.5, 0.95]
                )
                for draw in draws
            ]
        )

    reference = intervals(arrays[baseline])
    return {
        "queries_per_arm": len(ordered),
        "paired_control": baseline,
        "arms": {
            arm: {
                "p50_ms": float(np.quantile(array, 0.5)),
                "p95_ms": float(np.quantile(array, 0.95)),
                "paired_ci95_difference_ms": {
                    name: band.tolist()
                    for name, band in zip(
                        ("p50", "p95"),
                        np.quantile(intervals(array) - reference, [0.025, 0.975], axis=0).T,
                        strict=True,
                    )
                },
            }
            for arm, array in arrays.items()
        },
    }


def summarize(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text())
    queries = {f"{group['id']}:{mode}": group for group in manifest["groups"] for mode in MODES}
    families = {doc["id"]: doc["family"] for doc in manifest["documents"]}
    categories = {doc["id"]: doc["category"] for doc in manifest["documents"]}
    expected = {
        f"{variant}:n{budget}:{int(stratified)}:{int(on)}"
        for variant in ("text", "page", "region")
        for budget, stratified, on in specs(variant)
    }
    raw_path = directory / "per_query.jsonl"
    archive_path = directory / "per_query.jsonl.gz"
    all_rows = (
        raw_path.read_bytes() if raw_path.exists() else gzip.decompress(archive_path.read_bytes())
    )
    arms: dict[str, dict[str, list[float]]] = defaultdict(dict)
    failures = []
    for raw in all_rows.splitlines():
        row = json.loads(raw)
        query, arm = row["query_id"], row["arm"]
        if query not in queries or arm not in expected or query in arms[arm]:
            raise ValueError(f"Unexpected or duplicate experiment row: {query}/{arm}")
        scores = query_scores(row, queries[query])
        arms[arm][query] = scores
        if row["failure"] or not scores[2]:
            failures.append(
                {
                    "query_id": query,
                    "arm": arm,
                    "failure": row["failure"],
                    "gold": {key: queries[query][key] for key in ("document", "page", "bbox")},
                    "first_results": row["hits"][:2],
                }
            )
    if set(arms) != expected or any(set(group) != set(queries) for group in arms.values()):
        raise ValueError("No paired statistics for incomplete or mismatched arms")

    ordered = sorted(queries)
    _, groups = np.unique(
        [families[queries[key]["document"]] for key in ordered], return_inverse=True
    )
    by_arm = {arm: np.array([rows[key] for key in ordered]) for arm, rows in arms.items()}
    metrics = (
        "page_recall_at_4",
        "page_recall_at_1",
        "region_citation_hit_at_4",
        "region_ndcg_at_4",
        "page_ndcg_at_4",
        "region_recall_at_4",
    )
    primary = ("region:n8:1:1", "page:n8:1:1")
    pairs = [primary, ("region:n8:1:0", "region:n8:0:0")]
    pairs.append(("region:n8:1:0", "text:n8:0:0"))
    pairs.extend(
        (f"{variant}:n{n}:1:1", f"{variant}:n{n}:1:0")
        for variant in ("page", "region")
        for n in (4, 8, 12, 20)
    )
    pairs.extend((f"region:n{n}:1:1", "region:n20:1:1") for n in (4, 8, 12))
    diff = np.stack([by_arm[t][:, :-1] - by_arm[c][:, :-1] for t, c in pairs], axis=1)
    low, high = bootstrap_differences(diff, groups, draws=DRAWS)
    comparisons = [
        {
            "treatment": t,
            "control": c,
            "metrics": {
                name: {
                    "difference": float(diff[:, i, j].mean()),
                    "ci95": [float(low[i, j]), float(high[i, j])],
                }
                for j, name in enumerate(metrics)
            },
        }
        for i, (t, c) in enumerate(pairs)
    ]
    gate = comparisons[0]["metrics"]
    prices = {}
    usage = cost_rows(directory)
    for arm in by_arm:
        variant = arm.split(":", 1)[0]
        rows = np.array(
            [np.add(usage[f"{q}:{arm}"], usage[f"{q}:{variant}:recall"]) for q in ordered]
        )
        prices[arm] = {
            "http_requests_per_query": float(rows[:, 0].mean()),
            "input_tokens_per_query_reported": float(rows[:, 1].mean()),
            "estimated_cny_per_1000_queries": float(rows[:, 2].mean() * 1000),
            "requests_with_missing_usage": int(rows[:, 3].sum()),
        }
    report = {
        "queries": len(queries),
        "bootstrap_groups": int(groups.max() + 1),
        "bootstrap_seed": SEED,
        "bootstrap_draws": DRAWS,
        "arms": {
            arm: {
                **{name: float(array[:, i].mean()) for i, name in enumerate(metrics)},
                "stage_sum_p50_ms": float(np.median(array[:, -1])),
                "stage_sum_p95_ms": float(np.quantile(array[:, -1], 0.95)),
                **prices[arm],
            }
            for arm, array in by_arm.items()
        },
        "by_mode": {
            mode: {
                arm: {name: float(array[mask, i].mean()) for i, name in enumerate(metrics)}
                for arm, array in by_arm.items()
            }
            for mode in MODES
            if (mask := np.array([query.endswith(f":{mode}") for query in ordered])).any()
        },
        "by_category": {
            category: {
                arm: {name: float(array[mask, i].mean()) for i, name in enumerate(metrics)}
                for arm, array in by_arm.items()
            }
            for category in sorted(set(categories.values()))
            if (
                mask := np.array(
                    [categories[queries[query]["document"]] == category for query in ordered]
                )
            ).any()
        },
        "paired": comparisons if manifest.get("frozen") else [],
        "primary_gate_passed": None
        if not manifest.get("frozen")
        else (
            gate["region_citation_hit_at_4"]["difference"] >= 0.05
            and gate["region_citation_hit_at_4"]["ci95"][0] > 0
            and gate["page_recall_at_4"]["ci95"][0] > -0.03
        ),
        "failure_rows": len(failures),
        "independent_latency": independent_latency(directory, queries, families),
    }
    archive_path.write_bytes(gzip.compress(all_rows, mtime=0))
    (directory / "failure_samples.json").write_text(json.dumps(failures[:30], indent=2) + "\n")
    return report


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run_directory", type=Path)
    args = cli.parse_args()
    report = summarize(args.run_directory)
    (args.run_directory / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                key: report[key]
                for key in ("queries", "bootstrap_groups", "primary_gate_passed", "failure_rows")
            }
        )
    )


if __name__ == "__main__":
    main()
