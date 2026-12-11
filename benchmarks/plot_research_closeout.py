"""Generate vector PDFs from recorded recovery and visual retrieval results."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from colpali_baseline_data import EXP3, ROOT
from matplotlib.patches import Patch
from research_closeout_evidence import manifest, write_json
from run_colpali_baseline import metrics

EXP3_DELTA = ROOT / "benchmarks/evidence/multimodal-e2e-2026-12-06/formal-docling/per_query.jsonl.gz"


BACKEND_ORDER = ("sqlite", "postgres")


def _recovery_panel(axis, result: dict, *, legend: bool) -> None:
    rows = result["rounds"]
    colors = {"unclaimed": "#00877d", "claimed": "#364a81", "superseded": "#c96929"}
    axis.bar([row["round"] + 1 for row in rows], [row["ready_s"] for row in rows],
             color=[colors[row["kind"]] for row in rows])
    axis.axhline(result["p50_ready_s"], linestyle="--", color="#273443", label="P50")
    axis.axhline(result["p95_ready_s"], linestyle=":", color="#273443", label="P95")
    backend = "SQLite" if result["backend"] == "sqlite" else "PostgreSQL"
    paused = result.get("sqlite_load_paused_during_recovery")
    note = " | load paused" if paused else " | load kept active"
    axis.set(title=f"{backend} | Writer SIGKILL to READY{note}",
             xlabel="Fault round", ylabel="Wall time (s)", xticks=range(1, len(rows) + 1),
             ylim=(0, result["p95_ready_s"] * 1.2))
    axis.grid(axis="y", alpha=0.2)
    axis.set_axisbelow(True)
    if legend:
        handles, _ = axis.get_legend_handles_labels()
        handles += [Patch(color=color, label=name.title()) for name, color in colors.items()]
        axis.legend(handles=handles, ncols=5, loc="upper left", frameon=False, fontsize=8)


def recovery(directory: Path) -> None:
    available = [path for path in (directory / f"{name}.json" for name in BACKEND_ORDER)
                 if path.exists()]
    if not available:
        raise ValueError("Record at least one backend before plotting recovery")
    figure, axes = plt.subplots(len(available), 1, figsize=(8, 3.4 * len(available)),
                                layout="constrained", squeeze=False)
    for index, (axis, path) in enumerate(zip(axes[:, 0], available, strict=True)):
        _recovery_panel(axis, json.loads(path.read_text()), legend=index == 0)
    figure.savefig(directory / "recovery.pdf")
    plt.close(figure)
    manifest(directory, [ROOT / "benchmarks/run_exp2_pg_recovery.py",
                         ROOT / "benchmarks/exp2_recovery_worker.py", ROOT / "sql/001_init.sql",
                         Path(__file__).resolve()])


def comparison_exp3(result: dict) -> dict:
    mode = {"text": "text_to_image", "image": "image_to_image", "joint": "image_and_text"}
    expected = {row["id"].rsplit(":", 1)[0] + ":" + mode[row["mode"]]: row
                for row in result["queries"]}
    delta = defaultdict(list)
    seen = set()
    with gzip.open(EXP3_DELTA, "rt") as stream:
        for line in stream:
            row = json.loads(line)
            if row["arm"] != "page:n4:1:0":
                continue
            query = expected[row["query_id"]]
            ranked = list(dict.fromkeys(f"{hit['document']}:{hit['page']}" for hit in row["hits"]))
            measured = metrics(ranked, frozenset(query["relevant"]))
            delta[query["mode"]].append(measured["page_recall_at_4"])
            seen.add(row["query_id"])
    if seen != expected.keys() or sum(map(len, delta.values())) != len(seen):
        raise ValueError("DeltaRAG and ColQwen2 query ids do not match")
    return {"deltarag_recall_at_4": {mode: mean(scores) for mode, scores in delta.items()},
            "colqwen2": result["by_mode"], "deltarag_ndcg_at_5": None,
            "boundary": "DeltaRAG archived top four chunk hits, deduplicated by page; "
                        "no fifth rank available. ColQwen2 ranks pages directly."}


def visual(directory: Path) -> None:
    payload = json.loads((directory / "exp3.json").read_text())
    if not payload["executed"]:
        raise ValueError("The measured Exp 3 arm is required")
    result = comparison_exp3(payload["result"])
    write_json(directory / "comparison.json", result)
    figure, axis = plt.subplots(figsize=(8, 4.2), layout="constrained")
    modes = ["text", "image", "joint"]
    for series, color, offset, label in (
        ([result["deltarag_recall_at_4"][mode] for mode in modes], "#8a9aac", -0.18,
         "DeltaRAG | Docling page arm"),
        ([result["colqwen2"][mode]["page_recall_at_4"] for mode in modes], "#00877d", 0.18,
         "ColQwen2 | MaxSim"),
    ):
        bars = axis.bar([i + offset for i in range(3)], series, width=0.34,
                        color=color, label=label)
        axis.bar_label(bars, labels=[f"{value:.1%}" for value in series], fontsize=9, padding=3)
    axis.set(title="Exp 3 | Frozen 216 queries across 180 pages",
             ylabel="Page Recall@4", ylim=(0, 1.15), xticks=[0, 1, 2],
             xticklabels=["Text", "Image crop", "Text + image"])
    axis.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
    axis.grid(axis="y", alpha=0.2)
    axis.set_axisbelow(True)
    axis.legend(loc="upper center", ncols=2, frameon=False)
    figure.savefig(directory / "page_recall_comparison.pdf")
    plt.close(figure)
    manifest(directory, [EXP3, EXP3_DELTA, ROOT / "benchmarks/run_colpali_baseline.py",
                         ROOT / "benchmarks/colpali_baseline_data.py", Path(__file__).resolve()])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", choices=("recovery", "visual"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.experiment == "recovery":
        recovery(args.directory)
    else:
        visual(args.directory)


if __name__ == "__main__":
    main()
