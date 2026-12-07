"""Project experiment reports onto LivingDocBench's metric schema."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from livingdocbench_registry import BENCHMARKS, digest

EXP6 = BENCHMARKS / "evidence/exp6-ablation-churn-2026-12-06"
EXP6_REPORTS = (
    "sub_a_engine_ablation.json",
    "sub_b_visual_dilution.json",
    "sub_c_churn_and_pg_scale.json",
)
STAGE0_CHECKS = {
    "zero_ghost_staleness": {
        "latest: amended clause",
        "latest: removed page absent",
        "archive: latest excludes document",
        "latest final: isolated version",
        "latest: draft notice absent",
    },
    "future_staged_isolation": {
        "latest: staged content absent",
        "valid time: staged effective boundary",
        "archive: future schedule cancelled",
    },
    "bitemporal_pit_citation": {
        "valid time: just before boundary",
        "valid time: at boundary",
        "history: original citation",
        "history: moved citation",
        "archive: audit retains original citation",
        "before correction: transaction time",
        "current belief: retroactive correction",
        "current belief: finite correction ends",
        "valid time before final: relocated source citation",
        "valid time at final: relocated source citation",
        "transaction time before final: relocated source citation",
    },
}
EXP5_METRICS = {
    "zero_ghost_staleness": ("anti_ghost_trap", "ghost_recall_rate"),
    "bitemporal_pit_citation": ("bitemporal_pit", "pit_exact_citation_accuracy"),
    "cross_version_diff_f1": ("cross_version_diff", "cross_version_diff_f1"),
}


def read_exp6(directory: Path = EXP6) -> tuple[dict, dict]:
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    pins = {row["file"]: row["sha256"] for row in manifest["artifacts"]}
    reports = {}
    for name in EXP6_REPORTS:
        path = directory / name
        if digest(path) != pins.get(name):
            raise ValueError(f"Exp 6 artifact hash mismatch: {path}")
        reports[name] = json.loads(path.read_bytes())
    evidence = {
        "mode": "frozen_evidence",
        "experiment": manifest["experiment"],
        "generated_at": manifest["generated_at"],
        "manifest_sha256": digest(manifest_path),
        "artifact_sha256": {name: pins[name] for name in EXP6_REPORTS},
    }
    return reports, evidence


def _stage0_writes(raw: dict) -> list[dict]:
    groups = defaultdict(list)
    for row in raw["measurements"]:
        if row["case"] not in {"initial", "nist-draft"}:
            groups[(row["workload"], row["strategy"])].append(row)
    summary = []
    for (workload, strategy), rows in sorted(groups.items()):
        rebuild = groups[(workload, "rebuild")]
        lhs = {(row["case"], row["repeat"]) for row in rows}
        rhs = {(row["case"], row["repeat"]) for row in rebuild}
        if lhs != rhs or len(rows) != len(lhs) or len(rebuild) != len(rhs):
            raise ValueError(f"Unpaired Stage-0 revisions in {workload}/{strategy}")
        embed_items = sum(row["embed_items"] for row in rows)
        rebuild_items = sum(row["embed_items"] for row in rebuild)
        summary.append(
            {
                "workload": workload,
                "arm": strategy,
                "revisions": len(rows),
                "embedding_items": embed_items,
                "rebuild_embedding_items": rebuild_items,
                "relative_embedding_write_amplification": (
                    embed_items / rebuild_items if rebuild_items else None
                ),
                "pages_parsed": sum(row["pages_parsed"] for row in rows),
                "pages_total": sum(row["pages_total"] for row in rows),
                "update_p50_ms": median(row["wall_ms"] for row in rows),
            }
        )
    return summary


def _stage0_checks(raw: dict, cases: set[str]) -> list[dict]:
    groups = defaultdict(list)
    for row in raw["checks"]:
        if row["case"] in cases:
            groups[(row["workload"], row["strategy"])].append(row)
    result = []
    for (workload, strategy), rows in sorted(groups.items()):
        passed = sum(row["passed"] for row in rows)
        result.append(
            {
                "workload": workload,
                "arm": strategy,
                "passed": passed,
                "checks": len(rows),
                "failures": [row for row in rows if not row["passed"]],
            }
        )
    return result


def _exp5_metric(raw: dict, category: str, metric: str) -> list[dict]:
    result = []
    for arm, report in raw["arms"].items():
        block = report["by_category"].get(category)
        if block is not None:
            result.append(
                {
                    "arm": arm,
                    "metric": metric,
                    "value": block[metric],
                    "queries": block["metric_counts"][metric],
                }
            )
    return sorted(result, key=lambda row: row["arm"])


def compile_dimensions(stage0: dict, exp5: dict, exp6: dict) -> dict[str, dict[str, Any]]:
    ablation, _, churn = (exp6[name] for name in EXP6_REPORTS)
    dimensions = {
        dimension: {"stage0_assertions": _stage0_checks(stage0, cases)}
        for dimension, cases in STAGE0_CHECKS.items()
    }
    for dimension, (category, metric) in EXP5_METRICS.items():
        dimensions.setdefault(dimension, {})["exp5_offline"] = _exp5_metric(exp5, category, metric)

    series = {
        backend: churn[f"{backend}_churn"]["series"] for backend in ("postgres", "qdrant", "sqlite")
    }
    dimensions["write_amplification_and_reuse"] = {
        "stage0_revision_writes": _stage0_writes(stage0),
        "exp6_frozen_fastcdc": ablation["fastcdc_ablation"]["real_pdf_stream_summary"],
    }
    dimensions["future_staged_isolation"]["exp6_frozen_rate_field"] = "future_leak_rate"
    dimensions["zero_ghost_staleness"]["exp6_frozen_rate_field"] = "ghost_recall_rate"
    dimensions["bitemporal_pit_citation"]["exp6_frozen_postgres_checks"] = churn["postgres_churn"][
        "bitemporal_audit"
    ]
    dimensions["high_churn_stability"] = {
        "exp6_frozen": {
            "sample_rounds": churn["sample_rounds"],
            "queries_per_round": 100,
            "top_k": 10,
            "hnsw_params": churn["hnsw_params"],
            "vector_source": churn["vector_source"],
            "series": series,
            "postgres_fixed_revision_scale": churn["postgres_exp1_scale"]["scale_summary"],
        },
        "exp6_frozen_csr_ablation": ablation["csr_ablation"],
    }
    return dimensions
