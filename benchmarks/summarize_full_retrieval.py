"""Validate complete paired runs, archive per-query rankings, and compute bootstrap intervals."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

import numpy as np

from deltarag.engine.benchmark_metrics import mrr_at_k, ndcg_at_k, recall_at_k

BEIR_ARMS = ("bm25", "dense", "rrf", "potas", "potas_rerank")
VISUAL_ARMS = ("potas", "potas_rerank")
BEIR_COMPARISONS = tuple(
    (treatment, control)
    for index, treatment in enumerate(BEIR_ARMS)
    for control in BEIR_ARMS[:index]
)
DATASETS = ("scifact", "nfcorpus", "tatdqa")
BOOTSTRAP_DRAWS = 10_000
SEED = 20261206


def bootstrap_differences(
    differences: np.ndarray, groups: np.ndarray, *, draws: int = BOOTSTRAP_DRAWS
) -> np.ndarray:
    """Sample paired clusters and weight query rows equally within each draw."""
    n_groups = int(groups.max()) + 1
    counts = np.bincount(groups, minlength=n_groups)
    sums = np.zeros((n_groups, *differences.shape[1:]), dtype=np.float64)
    np.add.at(sums, groups, differences)
    rng = np.random.default_rng(SEED)
    estimates = np.empty((draws, *differences.shape[1:]), dtype=np.float64)
    flat_sums = sums.reshape(n_groups, -1)
    for start in range(0, draws, 256):
        stop = min(draws, start + 256)
        sample = rng.multinomial(n_groups, np.full(n_groups, 1 / n_groups), size=stop - start)
        means = (sample @ flat_sums) / (sample @ counts)[:, None]
        estimates[start:stop] = means.reshape((stop - start, *differences.shape[1:]))
    return np.quantile(estimates, [0.025, 0.975], axis=0)


def read_run(path: Path) -> tuple[dict, list[dict]]:
    meta = json.loads((path / "protocol.json").read_text())
    plain = path / "per_query.jsonl"
    contents = (
        plain.read_bytes()
        if plain.is_file()
        else gzip.decompress((path / "per_query.jsonl.gz").read_bytes())
    )
    rows = sorted(
        (json.loads(line) for line in contents.splitlines()), key=lambda row: row["query_id"]
    )
    if len(rows) != meta["queries"] or len({row["query_id"] for row in rows}) != len(rows):
        raise ValueError(f"{path}: query coverage mismatch")
    return meta, rows


def summarize(meta: dict, rows: list[dict]) -> dict:
    visual = meta["dataset"] == "tatdqa"
    arms = VISUAL_ARMS if visual else BEIR_ARMS
    comparisons = (("potas_rerank", "potas"),) if visual else BEIR_COMPARISONS
    cutoff = 5 if visual else 10
    metrics = (ndcg_at_k, recall_at_k, mrr_at_k)
    metric_names = [f"{name}@{cutoff}" for name in ("nDCG", "Recall", "MRR")]
    values = np.empty((len(rows), len(arms), len(metrics)))
    timings = np.empty((len(rows), len(arms)))
    clusters = []
    top_k = meta["top_k"]
    pool_budget = meta["rerank_candidates"]

    for q_idx, row in enumerate(rows):
        qrels = row["qrels"]
        pool = row["shared_potas_candidates"]
        if not qrels or not pool or len(set(pool)) != len(pool) or len(pool) > pool_budget:
            raise ValueError(f"{row['query_id']}: invalid relevance judgments or candidate pool")
        if set(row["arms"]) != set(arms):
            raise ValueError(f"{row['query_id']}: missing or unexpected retrieval arm")
        if visual and (len(qrels) != 1 or next(iter(qrels.values())) != 1):
            raise ValueError(f"{row['query_id']}: invalid TAT-DQA labeled page")
        if row["arms"]["potas"]["ranking"] != pool[:top_k]:
            raise ValueError(f"{row['query_id']}: PoTAS ranking does not match shared candidates")
        reranked = row["arms"]["potas_rerank"]["ranking"]
        if len(reranked) != min(top_k, len(pool)) or not set(reranked) <= set(pool):
            raise ValueError(f"{row['query_id']}: incomplete rerank on shared candidates")
        clusters.append(next(iter(qrels)) if visual else row["query_id"])
        for arm_idx, arm in enumerate(arms):
            result = row["arms"][arm]
            ranked = result["ranking"]
            if len(ranked) != len(set(ranked)) or len(ranked) > top_k:
                raise ValueError(f"{row['query_id']}: malformed ranking for {arm}")
            values[q_idx, arm_idx] = [metric(ranked, qrels, cutoff) for metric in metrics]
            timings[q_idx, arm_idx] = result["ms"]
    if not np.isfinite(timings).all() or (timings < 0).any():
        raise ValueError("Invalid latency measurement")
    unique_groups, groups = np.unique(clusters, return_inverse=True)
    diff = np.stack(
        [
            values[:, arms.index(treatment)] - values[:, arms.index(control)]
            for treatment, control in comparisons
        ],
        axis=1,
    )
    low, high = bootstrap_differences(diff, groups) * 100
    point = diff.mean(axis=0) * 100
    mean = values.mean(axis=0) * 100
    median, p95 = np.quantile(timings, [0.5, 0.95], axis=0)
    return {
        "protocol": meta,
        "bootstrap_unit": "labeled_page" if visual else "query",
        "bootstrap_groups": len(unique_groups),
        "arms": {
            arm: {
                **{metric: float(mean[i, j]) for j, metric in enumerate(metric_names)},
                "p50_ms": float(median[i]),
                "p95_ms": float(p95[i]),
            }
            for i, arm in enumerate(arms)
        },
        "paired": [
            {
                "treatment": treatment,
                "control": control,
                "metrics": {
                    metric: {
                        "difference_pp": float(point[i, j]),
                        "ci95_pp": [float(low[i, j]), float(high[i, j])],
                    }
                    for j, metric in enumerate(metric_names)
                },
            }
            for i, (treatment, control) in enumerate(comparisons)
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="Run or evidence directory containing three datasets"
    )
    parser.add_argument("--archive", type=Path, help="Save compressed raw rankings and summary")
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=DATASETS,
        default=DATASETS,
        help="Summarize selected completed datasets. Defaults to the full three-dataset report.",
    )
    args = parser.parse_args()
    snapshots = {}
    result = {"bootstrap_draws": BOOTSTRAP_DRAWS, "seed": SEED, "datasets": {}}
    selected = tuple(name for name in DATASETS if name in args.datasets)
    for name in selected:
        meta, rows = read_run(args.source / name)
        if meta["dataset"] != name:
            raise ValueError(f"Protocol dataset mismatch for {name}")
        result["datasets"][name] = summarize(meta, rows)
        snapshots[name] = (meta, rows)
    if args.archive:
        for name, (meta, rows) in snapshots.items():
            target = args.archive / name
            target.mkdir(parents=True, exist_ok=True)
            (target / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n")
            data = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
            (target / "per_query.jsonl.gz").write_bytes(gzip.compress(data.encode(), mtime=0))
        filename = "summary.json" if selected == DATASETS else f"summary-{'-'.join(selected)}.json"
        (args.archive / filename).write_text(json.dumps(result, indent=2) + "\n")
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
