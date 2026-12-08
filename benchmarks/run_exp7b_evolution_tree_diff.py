"""Exp 7B: Evolution-Aware Merkle Tree Diff, Pagination-Reflow Guard & Calibrated Change Ranking.

Evaluates cleanly separated benchmarks with 0 LLM tokens and 0 paid API calls:
  Part 1 (Frozen Exp 5 cross_version_diff, 7 queries on LivingDocBench v1):
    Four-arm ablation isolating Evolution-Aware Merkle Tree Diff vs Score-Gap Calibration:
      - merkle_v1_uncalibrated (exact-Merkle + uncalibrated top-5, v0.3.0-rc.1 Lab baseline)
      - merkle_v1_calibrated   (exact-Merkle + subtree-indexed score-gap calibration)
      - evo_merkle_uncalibrated (Evolution-Aware Merkle + uncalibrated top-5)
      - evo_merkle_calibrated   (Full Evolution-Aware Merkle + Reflow Guard + Calibrated Ranking)
  Part 2 (Held-Out Large-Scale Official Intake Corpus, 4 families / 2,551 physical pages):
    Zero-tuning structural diff evaluation comparing Baseline Exact-Merkle vs Evolution-Aware Merkle:
      - NIST SP 800-63-3 -> SP 800-63-4 (76 -> 96 pp, section-number dropping)
      - NIST SP 800-53 Rev.4 -> Rev.5 (463 -> 492 pp, catalog reorganization & recasing)
      - RISC-V Unprivileged ISA 20240411 -> 20260120 (670 -> 696 pp, 42-chapter cascade renumbering)
      - ICH Q9(R1) 2023-01-26 -> 2025-01-15 (29 -> 29 pp, pagination-reflow regression guard)
    Includes explicit zero-false-positive audit checks on known genuinely removed/added chapters.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from unittest.mock import patch

import exp5_delta as delta
import exp5_metrics as metrics
from exp5_corpus import read_source
from exp5_ground_truth import load_fixture
from exp5_meter import Cache, Meter
from livingdocbench_acquired import DEFAULT_MANIFEST
from livingdocbench_registry import BENCHMARKS, DATASETS, digest
from run_livingdocbench_acquired import _write
from run_stage0 import config, measured_upsert

from deltarag.engine.change_retrieval import rank_section_changes, section_changes
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.tree_diff import diff_toc_trees

EXP5_COLLECTION = "exp5_7b"

# Ground-truth structural audit assertions derived directly from verified raw PDF TOCs
# (held-out from Exp 5; checks both genuine rename recovery AND zero false-positive renames
# on genuinely removed/added chapters).
HELD_OUT_AUDITS: dict[str, dict] = {
    "nist-sp800-63-digital-identity": {
        "valid_times": (datetime(2017, 6, 1, tzinfo=UTC), datetime(2025, 8, 1, tzinfo=UTC)),
        "expected_renamed_substrings": [
            ("Digital Identity Model", "Digital Identity Model"),
            ("Digital Identity Risk Management", "Digital Identity Risk Management"),
        ],
        "must_stay_added": [
            "Artificial Intelligence and Machine Learning in Identity Systems",
            "Appendix Change Log",
        ],
        "must_stay_removed": [
            "1 Purpose",
        ],
    },
    "nist-sp800-53-controls": {
        "valid_times": (datetime(2013, 4, 1, tzinfo=UTC), datetime(2020, 9, 1, tzinfo=UTC)),
        "expected_renamed_substrings": [
            ("Introduction", "INTRODUCTION"),
            ("Fundamentals", "FUNDAMENTALS"),
            ("Glossary", "GLOSSARY"),
            ("References", "REFERENCES"),
        ],
        "must_stay_added": [
            "CONTROL SUMMARIES",
        ],
        "must_stay_removed": [
            "3 The Process",
        ],
    },
    "riscv-isa-unprivileged": {
        "valid_times": (datetime(2024, 4, 11, tzinfo=UTC), datetime(2026, 1, 20, tzinfo=UTC)),
        "expected_renamed_substrings": [
            ("Zifencei", "Zifencei"),
            ("Zicsr", "Zicsr"),
            ("Zicntr", "Zicntr"),
            ("Zihintntl", "Zihintntl"),
            ("Zihintpause", "Zihintpause"),
            ("Zimop", "Zimop"),
            ("Zcmop", "Zcmop"),
        ],
        "must_stay_added": [
            "Zicfiss",
        ],
        "must_stay_removed": [
            "RV128I",
        ],
    },
    "ich-q9-r1-corrigenda": {
        "valid_times": (datetime(2023, 1, 26, tzinfo=UTC), datetime(2025, 1, 15, tzinfo=UTC)),
        "expected_renamed_substrings": [],
        "must_stay_added": [],
        "must_stay_removed": [],
    },
}


def _to_exp5_predictions(target: str, changes) -> list[dict]:
    def side(version: int, page: int | None, section: str) -> dict | None:
        if page is None:
            return None
        return {"doc_id": target, "version": version, "page": page, "section": section}

    return [
        {
            "kind": ch.change_type,
            "before": side(changes.version_a, ch.page_a, ch.previous_section_path or ch.section_path),
            "after": side(changes.version_b, ch.page_b, ch.section_path),
        }
        for ch in changes.changes
    ]


async def run_exp5_ablation(datasets: Path) -> dict:
    """Run 4-arm zero-LLM ablation on Exp 5's 7 frozen cross_version_diff queries."""
    print("\n>>> Part 1: Exp 5 frozen cross_version_diff 4-arm ablation (7 queries)...", file=sys.stderr, flush=True)
    fixture = load_fixture(BENCHMARKS / "fixtures/exp5-livingdoc-queries.json")
    sources = [
        read_source(datasets, doc, revision)
        for doc in fixture["documents"]
        for revision in doc["versions"]
    ]
    cases = [c for c in fixture["queries"] if c["category"] == "cross_version_diff"]
    source_map = {(r.doc_id, r.version): r for r in sources}

    with TemporaryDirectory(prefix="exp7b-exp5-") as tmp:
        root = Path(tmp)
        meter = Meter(Cache(root / "cache.db"), "exp7b-offline", 0.0)
        svc, _ = await delta.open_service(root / "svc", meter, settings=None)
        svc.cfg.lab.tree_diff_change_routing = True
        try:
            for src in sources:
                await delta.ingest(svc, EXP5_COLLECTION, src, meter)

            arms = {
                "merkle_v1_uncalibrated": (False, 0.0),
                "merkle_v1_calibrated": (False, 0.72),
                "evo_merkle_uncalibrated": (True, 0.0),
                "evo_merkle_calibrated": (True, 0.72),
            }
            arm_reports: dict[str, dict] = {}
            per_doc_cache: dict[str, tuple] = {}

            for case in cases:
                target = case["target_doc_id"]
                if target not in per_doc_cache:
                    lineage = await svc.get_document_by_external_id(EXP5_COLLECTION, target)
                    assert lineage is not None
                    doc_v1 = await svc.storage.get_version(lineage.lineage_id, 1)
                    doc_v2 = await svc.storage.get_version(lineage.lineage_id, 2)
                    chunks_a = await svc.storage.get_chunks_for_version(lineage.lineage_id, 1)
                    chunks_b = await svc.storage.get_chunks_for_version(lineage.lineage_id, 2)
                    edges = await svc.storage.list_lineage_edges(
                        lineage.lineage_id, from_version_exclusive=1, to_version_inclusive=2,
                    )
                    assert doc_v1 is not None and doc_v2 is not None
                    per_doc_cache[target] = (lineage, doc_v1, doc_v2, chunks_a, chunks_b, edges)

            for arm_name, (use_evo, gap_ratio) in arms.items():
                rows = []
                for case in cases:
                    target = case["target_doc_id"]
                    lineage, doc_v1, doc_v2, chunks_a, chunks_b, edges = per_doc_cache[target]
                    t0 = time.perf_counter()
                    if use_evo:
                        raw_changes = section_changes(
                            lineage.lineage_id, target, 1, 2,
                            doc_v1.toc_tree, doc_v2.toc_tree,
                            chunks_a=chunks_a, chunks_b=chunks_b, lineage_edges=edges,
                        )
                    else:
                        raw_changes = section_changes(
                            lineage.lineage_id, target, 1, 2,
                            doc_v1.toc_tree, doc_v2.toc_tree,
                        )
                    ranked = rank_section_changes(
                        raw_changes, case["query"], delta.TOP_K, chunks_a, chunks_b,
                        score_gap_ratio=gap_ratio,
                    )
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    preds = _to_exp5_predictions(target, ranked)
                    scored = metrics.score(case, [], preds, source_map)
                    rows.append({
                        "query_id": case["id"],
                        "doc_id": target,
                        "gold_kind": case["gold_changes"][0]["kind"],
                        "gold_before": case["gold_changes"][0]["before"],
                        "gold_after": case["gold_changes"][0]["after"],
                        "predicted_count": len(preds),
                        "predictions": preds,
                        "f1": round(scored["cross_version_diff_f1"], 4),
                        "hit": scored["cross_version_diff_f1"] > 0.0,
                        "exact_match": scored["cross_version_diff_f1"] == 1.0,
                        "latency_ms": elapsed_ms,
                    })
                macro_f1 = round(mean(r["f1"] for r in rows), 4)
                hits = sum(r["hit"] for r in rows)
                exact = sum(r["exact_match"] for r in rows)
                avg_preds = round(mean(r["predicted_count"] for r in rows), 2)
                avg_ms = round(mean(r["latency_ms"] for r in rows), 2)
                arm_reports[arm_name] = {
                    "use_evolution_tree_diff": use_evo,
                    "score_gap_ratio": gap_ratio,
                    "llm_tokens_used": 0,
                    "macro_f1": macro_f1,
                    "queries_hit": hits,
                    "queries_exact_f1_1": exact,
                    "queries_total": len(rows),
                    "avg_predictions_per_query": avg_preds,
                    "mean_latency_ms": avg_ms,
                    "per_query": rows,
                }
                print(
                    f"    {arm_name:26s} | Macro F1={100*macro_f1:6.2f}% | "
                    f"hit={hits}/{len(rows)} exact={exact}/{len(rows)} | "
                    f"avg_preds={avg_preds:.2f} | mean_ms={avg_ms:.2f}",
                    file=sys.stderr,
                    flush=True,
                )
        finally:
            await svc.stop()

    return {
        "queries_total": len(cases),
        "frozen_pageindex_reference": {
            "arm": "pageindex_llm_tree",
            "macro_f1": 0.5714,
            "mean_llm_tokens_per_query": 14292,
            "source": "docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md",
        },
        "arms": arm_reports,
    }


async def run_held_out_intake_eval(manifest_path: Path, datasets: Path, families_filter: set[str] | None) -> dict:
    """Evaluate Baseline Exact-Merkle vs Evolution-Aware Merkle on the 4 held-out official intake PDFs."""
    print("\n>>> Part 2: Held-out large-scale intake structural diff (4 families, 2,551 pages)...", file=sys.stderr, flush=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    family_reports = []

    for fam in manifest["families"]:
        fid = fam["family"]
        if families_filter and fid not in families_filter:
            continue
        audit = HELD_OUT_AUDITS[fid]
        snaps = fam["snapshots"]
        paths = [datasets / s["path"] for s in snaps]
        for path, snap in zip(paths, snaps, strict=True):
            if not path.is_file() or digest(path) != snap["sha256"]:
                raise FileNotFoundError(f"Missing or mismatched PDF: {path}")

        print(f"    Processing {fid} ({snaps[0]['physical_pages']} -> {snaps[1]['physical_pages']} pp)...", file=sys.stderr, flush=True)
        with TemporaryDirectory(prefix=f"exp7b-intake-{fid}-") as tmp:
            svc = DeltaRAGService(config(Path(tmp) / "run", "incremental"))
            await svc.start()
            try:
                with (
                    patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
                    patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""),
                ):
                    r1, _, _ = await measured_upsert(
                        svc, "incremental", paths[0], audit["valid_times"][0], fam["title"],
                    )
                    await measured_upsert(
                        svc, "incremental", paths[1], audit["valid_times"][1], fam["title"],
                    )
                doc_v1 = await svc.storage.get_version(r1.lineage_id, 1)
                doc_v2 = await svc.storage.get_version(r1.lineage_id, 2)
                chunks_a = await svc.storage.get_chunks_for_version(r1.lineage_id, 1)
                chunks_b = await svc.storage.get_chunks_for_version(r1.lineage_id, 2)
                edges = await svc.storage.list_lineage_edges(
                    r1.lineage_id, from_version_exclusive=1, to_version_inclusive=2,
                )
                assert doc_v1 is not None and doc_v2 is not None

                # Arm A: Baseline Exact-Merkle (Stage 1 only)
                t0 = time.perf_counter()
                base_diff = diff_toc_trees(doc_v1.toc_tree, doc_v2.toc_tree)
                base_sc = section_changes(
                    r1.lineage_id, r1.external_id, 1, 2,
                    doc_v1.toc_tree, doc_v2.toc_tree, diff=base_diff,
                )
                base_ms = round((time.perf_counter() - t0) * 1000, 2)

                # Arm B: Evolution-Aware Merkle + Pagination-Reflow Guard (Stage 1 + Stage 2)
                t1 = time.perf_counter()
                evo_diff = diff_toc_trees(
                    doc_v1.toc_tree, doc_v2.toc_tree,
                    chunks_a=chunks_a, chunks_b=chunks_b, lineage_edges=edges,
                )
                evo_sc = section_changes(
                    r1.lineage_id, r1.external_id, 1, 2,
                    doc_v1.toc_tree, doc_v2.toc_tree, diff=evo_diff,
                    chunks_a=chunks_a, chunks_b=chunks_b,
                )
                evo_ms = round((time.perf_counter() - t1) * 1000, 2)

                base_counts = Counter(ch.change_type for ch in base_sc.changes)
                evo_counts = Counter(ch.change_type for ch in evo_sc.changes)
                base_add_rem = base_counts["added"] + base_counts["removed"]
                evo_add_rem = evo_counts["added"] + evo_counts["removed"]
                spurious_eliminated = base_add_rem - evo_add_rem
                spurious_reduction_pct = (
                    round(100.0 * spurious_eliminated / base_add_rem, 2) if base_add_rem else 0.0
                )

                # Audit checks on Evo-Aware output
                renamed_pairs = [
                    (ch.previous_section_path or "", ch.section_path, ch.content_changed)
                    for ch in evo_sc.changes if ch.change_type == "renamed"
                ]
                added_paths = [ch.section_path for ch in evo_sc.changes if ch.change_type == "added"]
                removed_paths = [ch.section_path for ch in evo_sc.changes if ch.change_type == "removed"]

                rename_hits = []
                for old_sub, new_sub in audit["expected_renamed_substrings"]:
                    found = any(
                        old_sub.casefold() in prev.casefold() and new_sub.casefold() in curr.casefold()
                        for prev, curr, _ in renamed_pairs
                    )
                    rename_hits.append({"old_contains": old_sub, "new_contains": new_sub, "matched": found})

                # Zero false-positive checks: genuinely added/removed items MUST NOT be falsely renamed
                fp_added_checks = []
                for sub in audit["must_stay_added"]:
                    stayed_added = any(sub.casefold() in p.casefold() for p in added_paths)
                    falsely_renamed = any(sub.casefold() in curr.casefold() for _, curr, _ in renamed_pairs)
                    fp_added_checks.append({
                        "section_contains": sub,
                        "stayed_added": stayed_added,
                        "falsely_renamed": falsely_renamed,
                        "zero_fp_pass": not falsely_renamed,
                        "present_and_added": stayed_added and not falsely_renamed,
                    })

                fp_removed_checks = []
                for sub in audit["must_stay_removed"]:
                    stayed_removed = any(sub.casefold() in p.casefold() for p in removed_paths)
                    falsely_renamed = any(sub.casefold() in prev.casefold() for prev, _, _ in renamed_pairs)
                    fp_removed_checks.append({
                        "section_contains": sub,
                        "stayed_removed": stayed_removed,
                        "falsely_renamed": falsely_renamed,
                        "zero_fp_pass": not falsely_renamed,
                        "present_and_removed": stayed_removed and not falsely_renamed,
                    })

                evo_renamed_pure = sum(1 for _, _, cc in renamed_pairs if not cc)
                evo_renamed_edited = sum(1 for _, _, cc in renamed_pairs if cc)
                base_content_changed = sum(1 for ch in base_sc.changes if ch.content_changed)
                evo_content_changed = sum(1 for ch in evo_sc.changes if ch.content_changed)

                sample_renames = [
                    {
                        "from": prev,
                        "to": curr,
                        "content_changed": cc,
                    }
                    for prev, curr, cc in renamed_pairs[:12]
                ]

                rep = {
                    "family": fid,
                    "physical_pages": [s["physical_pages"] for s in snaps],
                    "baseline_merkle": {
                        "total_changes": base_sc.total_changes,
                        "by_type": dict(sorted(base_counts.items())),
                        "added_plus_removed": base_add_rem,
                        "content_changed_count": base_content_changed,
                        "latency_ms": base_ms,
                    },
                    "evolution_aware_merkle": {
                        "total_changes": evo_sc.total_changes,
                        "by_type": dict(sorted(evo_counts.items())),
                        "added_plus_removed": evo_add_rem,
                        "renamed_pure": evo_renamed_pure,
                        "renamed_with_content_edit": evo_renamed_edited,
                        "content_changed_count": evo_content_changed,
                        "latency_ms": evo_ms,
                    },
                    "spurious_add_remove_eliminated": spurious_eliminated,
                    "spurious_add_remove_reduction_pct": spurious_reduction_pct,
                    "audit": {
                        "expected_renames_matched": sum(r["matched"] for r in rename_hits),
                        "expected_renames_total": len(rename_hits),
                        "expected_renames": rename_hits,
                        "zero_fp_added_passed": sum(r["zero_fp_pass"] for r in fp_added_checks),
                        "zero_fp_added_total": len(fp_added_checks),
                        "zero_fp_added": fp_added_checks,
                        "zero_fp_removed_passed": sum(r["zero_fp_pass"] for r in fp_removed_checks),
                        "zero_fp_removed_total": len(fp_removed_checks),
                        "zero_fp_removed": fp_removed_checks,
                    },
                    "sample_recovered_renames": sample_renames,
                }
                family_reports.append(rep)
                print(
                    f"      {fid}: base(add+rem={base_add_rem}, ren={base_counts['renamed']}, mod={base_counts['modified']}) -> "
                    f"evo(add+rem={evo_add_rem}, ren={evo_counts['renamed']} [pure={evo_renamed_pure}, edit={evo_renamed_edited}], "
                    f"mod={evo_counts['modified']}) | spurious_cut={spurious_reduction_pct}% | "
                    f"audit_ren={rep['audit']['expected_renames_matched']}/{rep['audit']['expected_renames_total']} "
                    f"zero_fp={rep['audit']['zero_fp_added_passed']+rep['audit']['zero_fp_removed_passed']}/"
                    f"{rep['audit']['zero_fp_added_total']+rep['audit']['zero_fp_removed_total']} | evo_ms={evo_ms}",
                    file=sys.stderr,
                    flush=True,
                )
            finally:
                await svc.stop()

    total_base_ar = sum(r["baseline_merkle"]["added_plus_removed"] for r in family_reports)
    total_evo_ar = sum(r["evolution_aware_merkle"]["added_plus_removed"] for r in family_reports)
    total_base_ren = sum(r["baseline_merkle"]["by_type"].get("renamed", 0) for r in family_reports)
    total_evo_ren = sum(r["evolution_aware_merkle"]["by_type"].get("renamed", 0) for r in family_reports)
    return {
        "total_families": len(family_reports),
        "total_physical_pages": sum(sum(r["physical_pages"]) for r in family_reports),
        "aggregate": {
            "baseline_renamed_total": total_base_ren,
            "evo_renamed_total": total_evo_ren,
            "baseline_added_plus_removed": total_base_ar,
            "evo_added_plus_removed": total_evo_ar,
            "spurious_add_remove_eliminated": total_base_ar - total_evo_ar,
            "spurious_add_remove_reduction_pct": round(100.0 * (total_base_ar - total_evo_ar) / total_base_ar, 2)
            if total_base_ar
            else 0.0,
            "audit_renames_matched": sum(r["audit"]["expected_renames_matched"] for r in family_reports),
            "audit_renames_total": sum(r["audit"]["expected_renames_total"] for r in family_reports),
            "audit_zero_fp_passed": sum(
                r["audit"]["zero_fp_added_passed"] + r["audit"]["zero_fp_removed_passed"]
                for r in family_reports
            ),
            "audit_zero_fp_total": sum(
                r["audit"]["zero_fp_added_total"] + r["audit"]["zero_fp_removed_total"]
                for r in family_reports
            ),
        },
        "families": family_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--families", nargs="*", default=None)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fam_filter = set(args.families) if args.families else None

    async def _run():
        part1 = await run_exp5_ablation(args.datasets)
        part2 = await run_held_out_intake_eval(args.manifest, args.datasets, fam_filter)
        return part1, part2

    part1, part2 = asyncio.run(_run())
    report = {
        "schema_version": 1,
        "experiment": "Exp 7B: Evolution-Aware Merkle Tree Diff & Calibrated Change Retrieval",
        "llm_tokens_used": 0,
        "paid_api_calls": 0,
        "part1_exp5_frozen_ablation": part1,
        "part2_held_out_intake_2551pp": part2,
    }
    _write(args.output, report, args.manifest, args.datasets)
    p1_full = part1["arms"]["evo_merkle_calibrated"]
    p2_agg = part2["aggregate"]
    print(
        f"\nExp 7B COMPLETE (0 LLM tokens): "
        f"Exp5 cross_version_diff Macro F1 = {100*p1_full['macro_f1']:.2f}% "
        f"(vs baseline {100*part1['arms']['merkle_v1_uncalibrated']['macro_f1']:.2f}%, PageIndex LLM 57.14%) | "
        f"Held-out 2,551pp: renames {p2_agg['baseline_renamed_total']} -> {p2_agg['evo_renamed_total']}, "
        f"spurious add+rem cut {p2_agg['spurious_add_remove_reduction_pct']}%, "
        f"audit renames={p2_agg['audit_renames_matched']}/{p2_agg['audit_renames_total']}, "
        f"zero-FP={p2_agg['audit_zero_fp_passed']}/{p2_agg['audit_zero_fp_total']} -> {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
