"""Render the Exp 8B figure with the Exp 8 vector primitives."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import plot_exp8_figures as fig
from exp8b_hybrid import BLENDED, OUTLINE, PAGEINDEX


def render(summary: dict, scaling: dict, dest: Path) -> None:
    saved = (fig.ARMS, fig.HYBRID)
    fig.HYBRID = OUTLINE
    fig.ARMS = (
        (BLENDED, "Blended", fig.BLUE),
        (OUTLINE, "Outline", fig.GREEN),
        (PAGEINDEX, "PageIndex", fig.ORANGE),
    )
    try:
        fig.render(
            summary, scaling, dest,
            title="Exp 8B outline rerank on the frozen Exp 5 questions",
            series_name="Outline",
        )
    finally:
        fig.ARMS, fig.HYBRID = saved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads((args.evidence / "summary.json").read_text())
    scaling = json.loads((args.evidence / "scaling.json").read_text())
    render(summary, scaling, args.evidence / "exp8b_pareto.pdf")


if __name__ == "__main__":
    main()
