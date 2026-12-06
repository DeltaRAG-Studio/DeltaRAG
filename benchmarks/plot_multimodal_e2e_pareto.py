"""Plot the held-out quality, latency and estimated DashScope cost across candidate budgets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt


def run_points(summary: dict) -> list[dict]:
    if summary["primary_gate_passed"] is None or not summary["independent_latency"]:
        raise ValueError("Pareto plots require a complete held-out quality and timing run")
    timing = summary["independent_latency"]["arms"]
    points = []
    for view in ("page", "region"):
        for budget in (4, 8, 12, 20):
            key = f"{view}:n{budget}:1:1"
            arm = summary["arms"][key]
            points.append(
                {
                    "view": view,
                    "budget": budget,
                    "page_ndcg_at_4": arm["page_ndcg_at_4"],
                    "page_recall_at_4": arm["page_recall_at_4"],
                    "region_citation_hit_at_4": arm["region_citation_hit_at_4"],
                    "region_ndcg_at_4": arm["region_ndcg_at_4"],
                    "cost": arm["estimated_cny_per_1000_queries"],
                    "http_requests_per_query": arm["http_requests_per_query"],
                    "p50_ms": timing[key]["p50_ms"],
                    "p95_ms": timing[key]["p95_ms"],
                }
            )
    return points


def plot(points: list[dict], output: Path) -> None:
    fig, panels = plt.subplots(2, 2, figsize=(8.8, 6.2), sharey="row", layout="constrained")
    costs = {"cost": "Estimated CNY per 1,000 queries", "p95_ms": "Independent P95 (ms)"}
    styles = {"page": ("Whole page", "#285b98", "o"), "region": ("Region crop", "#ac541e", "^")}
    quality = {
        "page_ndcg_at_4": "Page nDCG@4",
        "region_citation_hit_at_4": "Region citation hit@4",
    }
    for axes, (metric, ylabel) in zip(panels, quality.items(), strict=True):
        for ax, (key, xlabel) in zip(axes, costs.items(), strict=True):
            draw_panel(ax, points, styles, key, metric)
            ax.set_xlabel(xlabel)
        axes[0].set_ylabel(ylabel)
    panels[0, 0].legend(loc="best", frameon=False, fontsize=8)
    fig.savefig(output)
    plt.close(fig)


def draw_panel(ax, points, styles, key, metric):
    for view, (label, color, marker) in styles.items():
        series = [row for row in points if row["view"] == view]
        ax.plot(
            [row[key] for row in series],
            [row[metric] for row in series],
            color=color,
            marker=marker,
            label=label,
            linewidth=1.1,
        )
        for row in series:
            ax.annotate(
                str(row["budget"]),
                (row[key], row[metric]),
                xytext=(4, 5),
                textcoords="offset points",
                fontsize=8,
                color=color,
            )
    front = []
    for row in sorted(points, key=lambda point: (point[key], -point[metric])):
        if not front or row[metric] > front[-1][metric]:
            front.append(row)
    ax.plot(
        [row[key] for row in front],
        [row[metric] for row in front],
        color="#505050",
        linestyle=":",
        linewidth=1.1,
        label="Pareto frontier",
    )
    ax.grid(axis="y", color="#cccccc", linewidth=0.5)
    ax.margins(x=0.1, y=0.16)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("summary", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    points = run_points(json.loads(args.summary.read_text()))
    plot(points, args.output)
    args.output.with_name("pareto_points.json").write_text(json.dumps(points, indent=2) + "\n")


if __name__ == "__main__":
    main()
