"""Split Exp 7A's reuse and citation-drift headline into a per-family cost budget.

Exp 7A reports one aggregate pair (21.32% exact chunk reuse, 96.44% citation drift among
reused chunks). That pair hides two things worth knowing before designing a decoupling
experiment: whether the drift rate is a proportion or a near-binary outcome of how the
revision re-paginates, and what relocating those citations actually costs relative to the
embedding work it saves. This module recomputes both from the recorded per-arm timings and
emits the break-even embedding price at which decoupling stops losing.

Analysis only: it reads committed evidence, runs no ingestion and spends no API budget.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/exp7a_livingdocbench_scale.json"
OUT = ROOT / "benchmarks/evidence/exp9-citation-budget-2026-12-12"
ARMS = ("rebuild", "parse_cache", "incremental")


def _latest(evidence: dict, family: dict, arm: str) -> dict:
    steps = family["arms"][arm]["ingest"]
    if not steps:
        raise ValueError(f"{family['family']}: {arm} recorded no ingest step")
    return steps[-1]


def _timings(step: dict) -> dict:
    return step["diff"]["timings"]


def _budget(family: dict) -> dict:
    summary = family["proposition3_summary"]
    rebuild, incremental = _latest({}, family, "rebuild"), _latest({}, family, "incremental")
    rebuild_t, incremental_t = _timings(rebuild), _timings(incremental)
    reused = summary["exact_reused_chunks"]
    shifted = summary["reused_shifted_location"]
    same = summary["reused_same_location"]
    if reused != shifted + same:
        raise ValueError(f"{family['family']}: reuse split does not add up")

    saved_items = rebuild["embedded_items"] - incremental["embedded_items"]
    per_item_ms = incremental_t["embed_ms"] / incremental["embedded_items"]
    relocation_ms = incremental_t["diff_ms"] + incremental_t["align_ms"]
    # What an incremental pass spends that a rebuild never has to: reading the previous
    # edition to know what changed, and relocating the citations of reused chunks.
    extra_parse_ms = incremental_t["parse_ms"] - rebuild_t["parse_ms"]
    saved_embed_ms = rebuild_t["embed_ms"] - incremental_t["embed_ms"]
    # Everything outside embedding, incremental minus rebuild.
    overhead_ms = ((incremental["wall_ms"] - incremental_t["embed_ms"])
                   - (rebuild["wall_ms"] - rebuild_t["embed_ms"]))
    # How many times the *measured mock* per-item embedding time has to be paid before the two
    # walls meet. This is a dimensionless time ratio, not a price: a provider bills per token and
    # batches requests, so the economic question is answered in `exp9_cost_model.py` instead.
    # A non-positive overhead means incremental is already cheaper before embedding is priced in,
    # so no multiplier is needed; record it as 0 rather than a negative ratio.
    always_wins = overhead_ms <= 0
    mock_time_multiplier = (0.0 if always_wins
                            else overhead_ms / (per_item_ms * saved_items)
                            if saved_items > 0 and per_item_ms > 0 else None)
    return {
        "family": family["family"],
        "publisher": family["publisher"],
        "pages": {"v1": summary["v1_pages"], "v2": summary["v2_pages"]},
        "v2_chunks": summary["v2_total_chunks"],
        "reused_chunks": reused,
        "reused_same_location": same,
        "reused_shifted_location": shifted,
        "reuse_pct": round(summary["exact_chunk_reuse_rate_pct"], 3),
        "citation_drift_pct": round(summary["reused_citation_drift_rate_pct"], 3),
        "page_skip_pct": round(summary["page_skip_rate_pct"], 3),
        "embedded_items": {"rebuild": rebuild["embedded_items"],
                           "incremental": incremental["embedded_items"],
                           "saved": saved_items},
        "timings_ms": {
            "rebuild": {name: round(rebuild_t[name], 1) for name in
                        ("parse_ms", "diff_ms", "align_ms", "embed_ms", "commit_ms")},
            "incremental": {name: round(incremental_t[name], 1) for name in
                            ("parse_ms", "diff_ms", "align_ms", "embed_ms", "commit_ms")},
            "relocation": round(relocation_ms, 1),
            "extra_parse": round(extra_parse_ms, 1),
            "saved_embed": round(saved_embed_ms, 1),
            "non_embedding_overhead": round(overhead_ms, 1),
            "commit_delta": round(incremental_t["commit_ms"] - rebuild_t["commit_ms"], 1),
            "wall_delta": round(incremental["wall_ms"] - rebuild["wall_ms"], 1),
        },
        "embed_ms_per_item": round(per_item_ms, 4),
        "break_even_mock_time_multiplier": (round(mock_time_multiplier, 2)
                                            if mock_time_multiplier is not None else None),
        "parse_delta_attribution": {
            "status": "not established",
            "reason": ("parse_ms times only the new file, and the incremental arm takes the old "
                       "structure from stored lineage, so it never re-reads the previous edition; "
                       "see exp9_timing_repeats.py for order-controlled repeats"),
            "observed_parse_delta_ms": round(extra_parse_ms, 1),
        },
        "incremental_cheaper_without_embed_pricing": always_wins,
        "all_arms_parity": bool(family["parity_ok"]),
        "safety_checks": [family["safety_checks_passed"], family["safety_checks_total"]],
    }


def analyse(evidence: dict) -> dict:
    families = [_budget(family) for family in evidence["families"]]
    reused = sum(row["reused_chunks"] for row in families)
    shifted = sum(row["reused_shifted_location"] for row in families)
    chunks = sum(row["v2_chunks"] for row in families)
    largest = max(families, key=lambda row: row["reused_chunks"])
    if reused != evidence["aggregate"]["total_exact_reused_chunks"]:
        raise ValueError("Recorded aggregate reuse does not match the family rows")
    break_evens = [row["break_even_mock_time_multiplier"] for row in families
                   if row["break_even_mock_time_multiplier"] is not None]
    return {
        "schema_version": 1,
        "experiment": "exp9-citation-budget (analysis of Exp 7A)",
        "status": evidence["status"],
        "formal_truth": False,
        "source": str(SOURCE.relative_to(ROOT)),
        "parser": evidence["parser"],
        "storage": evidence["storage"],
        "embedding": evidence["embedding"],
        "families": families,
        "aggregate": {
            "total_physical_pages": evidence["total_physical_pages"],
            "v2_chunks": chunks,
            "reused_chunks": reused,
            "reused_shifted_location": shifted,
            "reuse_pct": round(100 * reused / chunks, 3),
            "citation_drift_pct": round(100 * shifted / reused, 3),
            "unweighted_mean_drift_pct": round(
                sum(row["citation_drift_pct"] for row in families) / len(families), 3),
            "largest_family": largest["family"],
            "largest_family_share_pct": round(100 * largest["reused_chunks"] / reused, 3),
            "families_at_full_drift": [row["family"] for row in families
                                       if row["citation_drift_pct"] >= 99.9],
            "total_relocation_ms": round(sum(row["timings_ms"]["relocation"] for row in families), 1),
            "total_extra_parse_ms": round(sum(row["timings_ms"]["extra_parse"] for row in families), 1),
            "total_saved_embed_ms": round(sum(row["timings_ms"]["saved_embed"] for row in families), 1),
            "total_wall_delta_ms": round(sum(row["timings_ms"]["wall_delta"] for row in families), 1),
            "mock_time_multiplier_range": [min(break_evens), max(break_evens)]
            if break_evens else None,
            "all_arms_parity": all(row["all_arms_parity"] for row in families),
        },
        "reading": [
            ("Citation drift is near-binary rather than proportional: three families renumber at "
             ">=99.9%, while the corrigendum that kept its pagination lands at 26.55%."),
            ("The 96.44% aggregate is carried by one manual: the 696-page RISC-V revision holds "
             "82% of all reused chunks, so the headline is a weighted average over one topology."),
            ("No page was skipped in any family (0 / 1,313), because layout fingerprints never "
             "matched across editions. Every reuse decision therefore sits at chunk level, which "
             "is why relocation rather than page skipping sets the cost."),
            ("Relocation is small in absolute terms (14.0 s over 2,551 pages, 6.0 s of it on the "
             "696-page manual), and it is the only non-embedding cost with an established cause."),
            ("The recorded parse delta is not evidence that the incremental path re-reads the "
             "previous edition. parse_ms times one parse of the new file, the old structure comes "
             "from stored lineage, and the same PDF parses 35.9 s and 61.8 s in two arms of one "
             "run. Only order-randomised repeats can price that term, which is what "
             "exp9_timing_repeats.py does."),
            ("The mock embedder cannot show the saving in wall time at all (-2.7 s net across the "
             "batch). The multiplier recorded here is a ratio of measured mock time per item, not "
             "a price; exp9_cost_model.py converts it into a per-million-token break-even."),
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    payload = analyse(json.loads(SOURCE.read_text()))
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / "budget.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    aggregate = payload["aggregate"]
    print(f"reuse {aggregate['reuse_pct']}% of v2 chunks, drift {aggregate['citation_drift_pct']}% "
          f"of reused (unweighted mean {aggregate['unweighted_mean_drift_pct']}%)")
    print(f"largest family {aggregate['largest_family']} holds "
          f"{aggregate['largest_family_share_pct']}% of reused chunks")
    for row in payload["families"]:
        print(f"  {row['family']:<36} reuse {row['reuse_pct']:>6}%  drift {row['citation_drift_pct']:>7}%"
              f"  relocation {row['timings_ms']['relocation']:>8} ms  parse delta "
              f"{row['parse_delta_attribution']['observed_parse_delta_ms']:>9} ms (not attributed)"
              f"  mock-time x{row['break_even_mock_time_multiplier']}")
    print(f"written {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
