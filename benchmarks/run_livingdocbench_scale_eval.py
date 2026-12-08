"""Scale-out incremental, bi-temporal, and Proposition 3 benchmark across the 4 acquired LivingDocBench intake families (2,551 physical pages).

Evaluates:
  1. Three controlled indexing arms (rebuild, parse_cache, incremental) per family;
  2. Proposition 3 decoupling: page-skip collapse vs exact chunk-level reuse & citation drift;
  3. CSR evolution alignment timings and Merkle TOC diff baseline counts up to 696 pp/PDF;
  4. Bit-for-bit snapshot index parity across arms;
  5. Verified raw-PDF bi-temporal (PIT), zero-ghost, and future-staged isolation probes.

All timestamps are explicit scenario clocks constructed from documented source dates/months
to test bi-temporal semantics without fabricating sub-day publication timestamps.
Status is strictly `draft_only` (non-formal intake evaluation, 0 paid API calls).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from livingdocbench_acquired import DEFAULT_MANIFEST
from livingdocbench_registry import DATASETS, digest
from run_livingdocbench_acquired import _write
from run_stage0 import config, measured_upsert
from stage0_checks import COLLECTION

from deltarag.engine.change_retrieval import section_changes
from deltarag.engine.service import DeltaRAGService
from deltarag.parsers.page_skip import compute_page_reuse_plan, compute_pdf_page_fingerprints

# Scenario clocks constructed solely from publication date/month precision in the PDFs
# (UTC midnight proxies for temporal-semantics testing; not official sub-day release timestamps).
FAMILY_SCENARIOS: dict[str, dict] = {
    "ich-q9-r1-corrigenda": {
        "title": "ICH Q9(R1)",
        "valid_times_utc": (
            datetime(2023, 1, 26, tzinfo=UTC),
            datetime(2025, 1, 15, tzinfo=UTC),
        ),
        "probes": {
            "v1_only_ghost": None,
            "v2_only_future": {
                "query": "Minor typographical correction on page 19",
                "anchor": "15 january 2025",
            },
            "shifted_both": {
                "query": "experience with manufacturing of a product",
                "anchor": "experience with manufacturing of a product",
            },
        },
    },
    "nist-sp800-63-digital-identity": {
        "title": "NIST SP 800-63 Digital Identity Guidelines",
        "valid_times_utc": (
            datetime(2017, 6, 1, tzinfo=UTC),
            datetime(2025, 8, 1, tzinfo=UTC),
        ),
        "probes": {
            "v1_only_ghost": {
                "query": "trust framework digital identity federation",
                "anchor": "trust framework",
            },
            "v2_only_future": {
                "query": "Artificial Intelligence and Machine Learning in Identity Systems",
                "anchor": "artificial intelligence and machine learning in identity systems",
            },
            "shifted_both": {
                "query": "biometric characteristic authentication",
                "anchor": "biometric characteristic",
            },
        },
    },
    "nist-sp800-53-controls": {
        "title": "NIST SP 800-53 Security and Privacy Controls",
        "valid_times_utc": (
            datetime(2013, 4, 1, tzinfo=UTC),
            datetime(2020, 9, 1, tzinfo=UTC),
        ),
        "probes": {
            "v1_only_ghost": {
                "query": "AU-2 Audit Events",
                "anchor": "au-2 audit events",
            },
            "v2_only_future": {
                "query": "SR-2 Supply Chain Risk Management Plan",
                "anchor": "sr-2 supply chain risk management plan",
            },
            "shifted_both": {
                "query": "SC-7 Boundary Protection",
                "anchor": "sc-7 boundary protection",
            },
        },
    },
    "riscv-isa-unprivileged": {
        "title": "RISC-V Unprivileged ISA Manual",
        "valid_times_utc": (
            datetime(2024, 4, 11, tzinfo=UTC),
            datetime(2026, 1, 20, tzinfo=UTC),
        ),
        "probes": {
            "v1_only_ghost": {
                "query": "Chapter 5 RV128I Base Integer Instruction Set Version 1.7",
                "anchor": "chapter 5. rv128i",
            },
            "v2_only_future": {
                "query": "Zicfiss shadow stack control flow integrity",
                "anchor": "zicfiss",
            },
            "shifted_both": {
                "query": "Zimop May-Be-Operations extension",
                "anchor": "may-be-operations",
            },
        },
    },
}


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _pdf_anchor_pages(path: Path, anchors: list[str]) -> dict[str, list[int]]:
    found = {a: [] for a in anchors}
    with pymupdf.open(path) as pdf:
        for i, page in enumerate(pdf, 1):
            body = _norm(page.get_text())
            for anchor in anchors:
                if anchor in body:
                    found[anchor].append(i)
    return found


def _norm_page_hashes(path: Path) -> list[str]:
    import hashlib

    hashes: list[str] = []
    with pymupdf.open(path) as pdf:
        for page in pdf:
            hashes.append(hashlib.sha256(_norm(page.get_text()).encode("utf-8")).hexdigest())
    return hashes


def _count_toc_nodes(nodes) -> int:
    total = 0
    for n in nodes:
        total += 1 + _count_toc_nodes(n.children)
    return total


def _chunk_anchor_pages(chunks: list[dict], anchor: str) -> list[int]:
    return sorted(
        {
            chunk["page_num"]
            for chunk in chunks
            if chunk["page_num"] is not None and anchor in _norm(chunk["text_content"])
        }
    )


async def _run_arm(
    root: Path,
    family: str,
    arm: str,
    paths: list[Path],
    scenario: dict,
    raw_anchors: list[dict[str, list[int]]],
    run_probes: bool,
) -> tuple[dict, dict[str, Counter]]:
    svc = DeltaRAGService(config(root / f"{family}_{arm}", arm))
    revisions: list[tuple] = []
    fingerprints: dict[str, Counter] = {}
    probe_report: dict = {}
    toc_diff_summary: dict | None = None

    valid_v1, valid_v2 = scenario["valid_times_utc"]
    # For future-staged isolation test, we commit v2 with valid_from in the future relative
    # to a synthetic "now" (valid_v1 + 1 day) on the incremental arm — actually DeltaRAG's
    # staging activates when valid_from > utc_now(). So we test future-staged explicitly
    # via a dedicated staging check on a future timestamp, while keeping main ingestion
    # on historical scenario valid_times for PIT verification!
    await svc.start()
    try:
        with (
            patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
            patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""),
        ):
            for idx, (path, valid_ts) in enumerate(zip(paths, (valid_v1, valid_v2), strict=True), 1):
                receipt, elapsed, batches = await measured_upsert(
                    svc, arm, path, valid_ts, scenario["title"],
                )
                t = receipt.summary.timings
                print(
                    f"      [{family}/{arm}] v{idx}: wall={elapsed:.0f}ms "
                    f"(parse={t.parse_ms:.0f} diff={t.diff_ms:.0f} align={t.align_ms:.0f} "
                    f"embed={t.embed_ms:.0f} commit={t.commit_ms:.0f}) "
                    f"units={receipt.summary.total_new_units} reused={receipt.summary.reused} "
                    f"shifted={receipt.summary.shifted} inserted={receipt.summary.inserted} "
                    f"expired={receipt.summary.expired} embed_items={sum(map(len, batches))}",
                    file=sys.stderr,
                    flush=True,
                )
                revisions.append(
                    (
                        receipt,
                        {
                            "version": receipt.version,
                            "wall_ms": round(elapsed, 2),
                            "embedded_items": sum(map(len, batches)),
                            "embed_calls": len(batches),
                            "diff": receipt.summary.model_dump(),
                        },
                    )
                )

        lineage_id = revisions[0][0].lineage_id
        tx_v1 = revisions[0][0].committed_at
        tx_v2 = revisions[1][0].committed_at

        # Capture v1 and v2 snapshot index fingerprints for bit-for-bit parity verification
        snap_specs = [
            ("v1_historical_valid", valid_v1, tx_v2, 1),
            ("v1_historical_tx", valid_v2, tx_v1, 1),
            ("v2_latest", valid_v2, tx_v2, 2),
        ]
        snapshot_checks = []
        snapshot_chunks: dict[str, list[dict]] = {}
        for label, at_valid, at_tx, expected_ver in snap_specs:
            tree = await svc.browse_doc_tree(
                collection_name=COLLECTION,
                lineage_id=lineage_id,
                at_time=at_valid,
                at_tx_time=at_tx,
            )
            chunks = tree["chunks"]
            snapshot_chunks[label] = chunks
            fingerprints[label] = Counter(
                (chunk["page_num"], chunk["modality"], chunk["section_path"], chunk["exact_hash"])
                for chunk in chunks
            )
            snapshot_checks.append(
                {
                    "case": label,
                    "version": tree["version"],
                    "expected_version": expected_ver,
                    "indexed_chunks": len(chunks),
                    "version_match": tree["version"] == expected_ver,
                }
            )

        # Compute baseline Merkle TOC diff stats once per arm (on incremental arm)
        if run_probes:
            doc_v1 = await svc.storage.get_version(lineage_id, 1)
            doc_v2 = await svc.storage.get_version(lineage_id, 2)
            assert doc_v1 is not None and doc_v2 is not None
            sec_diff = section_changes(
                lineage_id, revisions[0][0].external_id, 1, 2, doc_v1.toc_tree, doc_v2.toc_tree,
            )
            change_counts = Counter(ch.change_type for ch in sec_diff.changes)
            toc_diff_summary = {
                "v1_toc_nodes": _count_toc_nodes(doc_v1.toc_tree),
                "v2_toc_nodes": _count_toc_nodes(doc_v2.toc_tree),
                "total_changes": sec_diff.total_changes,
                "by_type": dict(sorted(change_counts.items())),
            }

            # Bi-temporal PIT & Anti-Ghost probes on the incremental arm
            probes = scenario["probes"]
            probe_results: dict[str, dict] = {}

            # 1. Anti-ghost trap (latest view MUST have 0 hits containing v1-only anchor)
            ghost_spec = probes.get("v1_only_ghost")
            if ghost_spec:
                anchor = ghost_spec["anchor"]
                latest_res = await svc.search(
                    collection_name=COLLECTION,
                    query=ghost_spec["query"],
                    temporal_mode="latest",
                    latency_mode="fast",
                    top_k=5,
                )
                ghost_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in latest_res.hits], anchor)
                # Also verify PIT at v1 DOES recover the v1 anchor!
                pit_v1_res = await svc.search(
                    collection_name=COLLECTION,
                    query=ghost_spec["query"],
                    temporal_mode="point_in_time",
                    at_time=valid_v1,
                    at_tx_time=tx_v2,
                    latency_mode="fast",
                    historical_tree_boost=False,
                    top_k=5,
                )
                pit_v1_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in pit_v1_res.hits], anchor)
                pit_v1_wrong_ver = sum(1 for h in pit_v1_res.hits if h.chunk.version != 1)
                probe_results["anti_ghost_and_pit_v1"] = {
                    "anchor": anchor,
                    "raw_v1_pages": raw_anchors[0][anchor],
                    "raw_v2_pages": raw_anchors[1][anchor],
                    "latest_ghost_anchor_pages": ghost_hits,
                    "zero_ghost_pass": len(ghost_hits) == 0,
                    "pit_v1_anchor_pages": pit_v1_hits,
                    "pit_v1_hit_pass": bool(pit_v1_hits)
                    and set(pit_v1_hits).issubset(set(raw_anchors[0][anchor]))
                    and pit_v1_wrong_ver == 0,
                    "pit_v1_wrong_version_hits": pit_v1_wrong_ver,
                }

            # 2. v2-only anchor: MUST NOT appear in historical_tx (before v2 committed) or historical_valid (v1 time),
            #    and MUST appear in latest view!
            fut_spec = probes["v2_only_future"]
            anchor = fut_spec["anchor"]
            hist_tx_res = await svc.search(
                collection_name=COLLECTION,
                query=fut_spec["query"],
                temporal_mode="point_in_time",
                at_time=valid_v2,
                at_tx_time=tx_v1,
                latency_mode="fast",
                historical_tree_boost=False,
                top_k=5,
            )
            hist_tx_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in hist_tx_res.hits], anchor)
            latest_v2_res = await svc.search(
                collection_name=COLLECTION,
                query=fut_spec["query"],
                temporal_mode="latest",
                latency_mode="fast",
                top_k=5,
            )
            latest_v2_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in latest_v2_res.hits], anchor)
            probe_results["v2_new_and_tx_isolation"] = {
                "anchor": anchor,
                "raw_v1_pages": raw_anchors[0][anchor],
                "raw_v2_pages": raw_anchors[1][anchor],
                "historical_tx_leak_pages": hist_tx_hits,
                "tx_isolation_pass": len(hist_tx_hits) == 0,
                "latest_v2_anchor_pages": latest_v2_hits,
                "latest_v2_hit_pass": bool(latest_v2_hits)
                and set(latest_v2_hits).issubset(set(raw_anchors[1][anchor])),
            }

            # 3. Shifted anchor across v1 -> v2: verify index visibility & PIT vs latest citations!
            shift_spec = probes["shifted_both"]
            anchor = shift_spec["anchor"]
            idx_v1_pages = _chunk_anchor_pages(snapshot_chunks["v1_historical_valid"], anchor)
            idx_v2_pages = _chunk_anchor_pages(snapshot_chunks["v2_latest"], anchor)
            pit_shift_res = await svc.search(
                collection_name=COLLECTION,
                query=shift_spec["query"],
                temporal_mode="point_in_time",
                at_time=valid_v1,
                at_tx_time=tx_v2,
                latency_mode="fast",
                historical_tree_boost=False,
                top_k=5,
            )
            pit_shift_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in pit_shift_res.hits], anchor)
            pit_shift_wrong_ver = sum(1 for h in pit_shift_res.hits if h.chunk.version != 1)
            latest_shift_res = await svc.search(
                collection_name=COLLECTION,
                query=shift_spec["query"],
                temporal_mode="latest",
                latency_mode="fast",
                top_k=5,
            )
            latest_shift_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in latest_shift_res.hits], anchor)
            probe_results["shifted_citation_pit_vs_latest"] = {
                "anchor": anchor,
                "raw_v1_pages": raw_anchors[0][anchor],
                "raw_v2_pages": raw_anchors[1][anchor],
                "indexed_v1_pages": idx_v1_pages,
                "indexed_v2_pages": idx_v2_pages,
                "index_visibility_pass": bool(idx_v1_pages)
                and bool(idx_v2_pages)
                and set(idx_v1_pages).issubset(set(raw_anchors[0][anchor]))
                and set(idx_v2_pages).issubset(set(raw_anchors[1][anchor])),
                "pit_v1_wrong_version_hits": pit_shift_wrong_ver,
                "pit_v1_anchor_pages": pit_shift_hits,
                "latest_v2_anchor_pages": latest_shift_hits,
                "pit_v1_valid_pages": bool(pit_shift_hits)
                and set(pit_shift_hits).issubset(set(raw_anchors[0][anchor])),
                "latest_v2_valid_pages": bool(latest_shift_hits)
                and set(latest_shift_hits).issubset(set(raw_anchors[1][anchor])),
            }

            probe_report = probe_results

    finally:
        await svc.stop()

    # 4. Dedicated Future-Staged Isolation check (ingest v1 active, v2 staged with valid_from = now + 30 days)
    if run_probes:
        staged_svc = DeltaRAGService(config(root / f"{family}_staged", "incremental"))
        await staged_svc.start()
        try:
            with (
                patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
                patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""),
            ):
                now = datetime.now(UTC)
                future_valid = now + timedelta(days=30)
                await measured_upsert(staged_svc, "incremental", paths[0], now - timedelta(days=30), scenario["title"])
                staged_receipt, _, _ = await measured_upsert(
                    staged_svc, "incremental", paths[1], future_valid, scenario["title"],
                )
            fut_spec = scenario["probes"]["v2_only_future"]
            anchor = fut_spec["anchor"]
            # Query BEFORE valid_from -> MUST leak 0 future chunks
            pre_res = await staged_svc.search(
                collection_name=COLLECTION,
                query=fut_spec["query"],
                temporal_mode="latest",
                latency_mode="fast",
                top_k=5,
            )
            pre_leaks = _chunk_anchor_pages([h.chunk.model_dump() for h in pre_res.hits], anchor)
            # Query AT/AFTER valid_from -> MUST become visible
            post_res = await staged_svc.search(
                collection_name=COLLECTION,
                query=fut_spec["query"],
                temporal_mode="point_in_time",
                at_time=future_valid + timedelta(seconds=1),
                at_tx_time=staged_receipt.committed_at + timedelta(seconds=1),
                latency_mode="fast",
                historical_tree_boost=False,
                top_k=5,
            )
            post_hits = _chunk_anchor_pages([h.chunk.model_dump() for h in post_res.hits], anchor)
            probe_report["future_staged_isolation"] = {
                "staged_flag": bool(staged_receipt.staged),
                "anchor": anchor,
                "pre_effective_leak_pages": pre_leaks,
                "zero_future_leak_pass": bool(staged_receipt.staged) and len(pre_leaks) == 0,
                "post_effective_anchor_pages": post_hits,
                "post_effective_visible_pass": bool(post_hits)
                and set(post_hits).issubset(set(raw_anchors[1][anchor])),
            }
        finally:
            await staged_svc.stop()

    return (
        {
            "ingest": [metrics for _, metrics in revisions],
            "snapshots": snapshot_checks,
            **({"toc_diff_baseline": toc_diff_summary} if toc_diff_summary is not None else {}),
            **({"probes": probe_report} if probe_report else {}),
        },
        fingerprints,
    )


async def evaluate_family(fam: dict, datasets: Path) -> dict:
    fid = fam["family"]
    scenario = FAMILY_SCENARIOS[fid]
    snaps = fam["snapshots"]
    paths = [datasets / s["path"] for s in snaps]
    for path, snap in zip(paths, snaps, strict=True):
        if not path.is_file() or digest(path) != snap["sha256"]:
            raise FileNotFoundError(f"Missing or mismatched PDF: {path}")

    print(f"\n>>> Evaluating family: {fid} ({snaps[0]['physical_pages']} -> {snaps[1]['physical_pages']} pages)...", file=sys.stderr, flush=True)
    t0 = time.perf_counter()

    # Raw-PDF anchor verification
    anchors = [
        spec["anchor"]
        for spec in scenario["probes"].values()
        if spec is not None
    ]
    raw_anchors = [_pdf_anchor_pages(p, anchors) for p in paths]

    # Page-level layout fingerprint & normalized-text page match counts
    old_fp, new_fp = (compute_pdf_page_fingerprints(p) for p in paths)
    _dirty_ranges, layout_matches, _ = compute_page_reuse_plan(new_fp, old_fp)
    old_norm = Counter(_norm_page_hashes(paths[0]))
    new_norm = Counter(_norm_page_hashes(paths[1]))
    norm_text_matched_pages = sum((old_norm & new_norm).values())

    with TemporaryDirectory(prefix=f"deltarag-scale-{fid}-") as tmp:
        root = Path(tmp)
        rebuild, fp_rebuild = await _run_arm(root, fid, "rebuild", paths, scenario, raw_anchors, run_probes=False)
        parse_cache, fp_cache = await _run_arm(root, fid, "parse_cache", paths, scenario, raw_anchors, run_probes=False)
        incremental, fp_inc = await _run_arm(root, fid, "incremental", paths, scenario, raw_anchors, run_probes=True)

    # Bit-for-bit snapshot parity across all 3 arms
    parity = {
        arm_name: {
            label: {
                "rebuild_only": sum((fp_rebuild[label] - fp_arm[label]).values()),
                "arm_only": sum((fp_arm[label] - fp_rebuild[label]).values()),
            }
            for label in fp_rebuild
        }
        for arm_name, fp_arm in (("parse_cache", fp_cache), ("incremental", fp_inc))
    }
    parity_ok = not any(
        count
        for arm_p in parity.values()
        for snap_p in arm_p.values()
        for count in snap_p.values()
    )

    # Compute Proposition 3 metrics on v2 incremental vs rebuild
    v2_reb = rebuild["ingest"][1]
    v2_inc = incremental["ingest"][1]
    v2_diff = v2_inc["diff"]
    v2_total_chunks = v2_diff["total_new_units"]
    exact_reused = v2_diff["reused"] + v2_diff["shifted"]
    reb_embed = v2_reb["embedded_items"]
    inc_embed = v2_inc["embedded_items"]
    wa = (inc_embed / reb_embed) if reb_embed else 0.0
    timings = v2_diff.get("timings", {})
    prop3 = {
        "v1_pages": snaps[0]["physical_pages"],
        "v2_pages": snaps[1]["physical_pages"],
        "norm_text_matched_pages": norm_text_matched_pages,
        "layout_fingerprint_matched_pages": len(layout_matches),
        "skipped_pages": v2_diff.get("pages_skipped", 0),
        "page_skip_rate_pct": round(100.0 * v2_diff.get("pages_skipped", 0) / snaps[1]["physical_pages"], 2),
        "v2_total_chunks": v2_total_chunks,
        "exact_reused_chunks": exact_reused,
        "reused_same_location": v2_diff["reused"],
        "reused_shifted_location": v2_diff["shifted"],
        "inserted_chunks": v2_diff["inserted"],
        "expired_chunks": v2_diff["expired"],
        "splits": v2_diff["splits"],
        "merges": v2_diff["merges"],
        "exact_chunk_reuse_rate_pct": round(100.0 * exact_reused / v2_total_chunks, 2) if v2_total_chunks else 0.0,
        "reused_citation_drift_rate_pct": round(100.0 * v2_diff["shifted"] / exact_reused, 2) if exact_reused else 0.0,
        "rebuild_v2_embedded_items": reb_embed,
        "incremental_v2_embedded_items": inc_embed,
        "parse_cache_v2_embedded_items": parse_cache["ingest"][1]["embedded_items"],
        "embedding_write_amplification": round(wa, 4),
        "embedding_reduction_pct": round((1.0 - wa) * 100.0, 2),
        "parse_ms": round(timings.get("parse_ms", 0.0), 2),
        "diff_ms": round(timings.get("diff_ms", 0.0), 2),
        "csr_align_ms": round(timings.get("align_ms", 0.0), 2),
        "embed_ms": round(timings.get("embed_ms", 0.0), 2),
        "commit_ms": round(timings.get("commit_ms", 0.0), 2),
        "v2_rebuild_wall_ms": v2_reb["wall_ms"],
        "v2_incremental_wall_ms": v2_inc["wall_ms"],
    }

    # Separate deterministic bi-temporal safety/visibility invariants from mock-embedding Top-5 recall
    probes = incremental["probes"]
    safety_checks: list[bool] = []
    recall_checks: list[bool] = []
    if "anti_ghost_and_pit_v1" in probes:
        safety_checks.append(probes["anti_ghost_and_pit_v1"]["zero_ghost_pass"])
        safety_checks.append(probes["anti_ghost_and_pit_v1"]["pit_v1_wrong_version_hits"] == 0)
        recall_checks.append(probes["anti_ghost_and_pit_v1"]["pit_v1_hit_pass"])
    safety_checks.append(probes["v2_new_and_tx_isolation"]["tx_isolation_pass"])
    recall_checks.append(probes["v2_new_and_tx_isolation"]["latest_v2_hit_pass"])
    safety_checks.append(probes["shifted_citation_pit_vs_latest"]["index_visibility_pass"])
    safety_checks.append(probes["shifted_citation_pit_vs_latest"]["pit_v1_wrong_version_hits"] == 0)
    recall_checks.append(probes["shifted_citation_pit_vs_latest"]["pit_v1_valid_pages"])
    recall_checks.append(probes["shifted_citation_pit_vs_latest"]["latest_v2_valid_pages"])
    safety_checks.append(probes["future_staged_isolation"]["zero_future_leak_pass"])
    recall_checks.append(probes["future_staged_isolation"]["post_effective_visible_pass"])

    snap_versions_ok = all(
        row["version_match"]
        for arm_d in (rebuild, parse_cache, incremental)
        for row in arm_d["snapshots"]
    )
    elapsed_s = round(time.perf_counter() - t0, 2)
    passed = parity_ok and snap_versions_ok and all(safety_checks)
    print(
        f"    DONE {fid} in {elapsed_s}s | parity={parity_ok} "
        f"safety={sum(safety_checks)}/{len(safety_checks)} "
        f"mock_top5={sum(recall_checks)}/{len(recall_checks)} "
        f"| page_skip={prop3['skipped_pages']}/{prop3['v2_pages']} "
        f"| chunk_reuse={prop3['exact_chunk_reuse_rate_pct']}% "
        f"| drift_among_reused={prop3['reused_citation_drift_rate_pct']}% "
        f"| embed_reduction={prop3['embedding_reduction_pct']}% "
        f"| align_ms={prop3['csr_align_ms']}",
        file=sys.stderr,
        flush=True,
    )
    return {
        "family": fid,
        "publisher": fam["publisher"],
        "title": fam["title"],
        "editions": [s["edition"] for s in snaps],
        "physical_pages": [s["physical_pages"] for s in snaps],
        "scenario_valid_times_utc": [ts.isoformat() for ts in scenario["valid_times_utc"]],
        "passed": passed,
        "parity_ok": parity_ok,
        "safety_checks_passed": sum(safety_checks),
        "safety_checks_total": len(safety_checks),
        "probe_checks_passed": sum(recall_checks),
        "probe_checks_total": len(recall_checks),
        "proposition3_summary": prop3,
        "toc_diff_baseline": incremental["toc_diff_baseline"],
        "probes": probes,
        "snapshot_index_parity": parity,
        "arms": {
            "rebuild": rebuild,
            "parse_cache": parse_cache,
            "incremental": {k: v for k, v in incremental.items() if k not in {"toc_diff_baseline", "probes"}},
        },
        "eval_wall_seconds": elapsed_s,
    }


async def run_all(manifest_path: Path, datasets: Path, families_filter: set[str] | None) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    results = []
    for fam in manifest["families"]:
        if families_filter and fam["family"] not in families_filter:
            continue
        results.append(await evaluate_family(fam, datasets))

    total_pages = sum(sum(r["physical_pages"]) for r in results)
    total_reb_emb = sum(r["proposition3_summary"]["rebuild_v2_embedded_items"] for r in results)
    total_inc_emb = sum(r["proposition3_summary"]["incremental_v2_embedded_items"] for r in results)
    total_exact_reused = sum(r["proposition3_summary"]["exact_reused_chunks"] for r in results)
    total_reused_shifted = sum(r["proposition3_summary"]["reused_shifted_location"] for r in results)
    total_v2_chunks = sum(r["proposition3_summary"]["v2_total_chunks"] for r in results)

    return {
        "schema_version": 1,
        "experiment": "Exp 7A: LivingDocBench Intake Scale-Out (Proposition 3 + Bi-Temporal Isolation)",
        "status": "draft_only",
        "formal_truth": False,
        "parser": "PyMuPDF",
        "storage": "SQLite",
        "embedding": "mock",
        "paid_api_calls": 0,
        "total_families": len(results),
        "total_pdfs": len(results) * 2,
        "total_physical_pages": total_pages,
        "aggregate": {
            "all_passed": all(r["passed"] for r in results),
            "all_parity_ok": all(r["parity_ok"] for r in results),
            "safety_checks_passed": sum(r["safety_checks_passed"] for r in results),
            "safety_checks_total": sum(r["safety_checks_total"] for r in results),
            "mock_top5_recall_passed": sum(r["probe_checks_passed"] for r in results),
            "mock_top5_recall_total": sum(r["probe_checks_total"] for r in results),
            "total_v2_chunks": total_v2_chunks,
            "total_exact_reused_chunks": total_exact_reused,
            "aggregate_exact_chunk_reuse_pct": round(100.0 * total_exact_reused / total_v2_chunks, 2)
            if total_v2_chunks
            else 0.0,
            "aggregate_reused_citation_drift_pct": round(
                100.0 * total_reused_shifted / total_exact_reused, 2
            )
            if total_exact_reused
            else 0.0,
            "total_rebuild_v2_embedded_items": total_reb_emb,
            "total_incremental_v2_embedded_items": total_inc_emb,
            "aggregate_embedding_reduction_pct": round((1.0 - total_inc_emb / total_reb_emb) * 100.0, 2)
            if total_reb_emb
            else 0.0,
        },
        "families": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--families", nargs="*", default=None)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fam_filter = set(args.families) if args.families else None
    report = asyncio.run(run_all(args.manifest, args.datasets, fam_filter))
    _write(args.output, report, args.manifest, args.datasets)
    agg = report["aggregate"]
    print(
        f"Exp 7A Scale-Out ({report['total_physical_pages']} pages, {report['total_families']} families): "
        f"{'PASS' if agg['all_passed'] else 'FAIL'} | "
        f"parity={agg['all_parity_ok']} | "
        f"safety={agg['safety_checks_passed']}/{agg['safety_checks_total']} | "
        f"mock_top5={agg['mock_top5_recall_passed']}/{agg['mock_top5_recall_total']} | "
        f"chunk_reuse={agg['aggregate_exact_chunk_reuse_pct']}% | "
        f"citation_drift={agg['aggregate_reused_citation_drift_pct']}% | "
        f"embed_reduction={agg['aggregate_embedding_reduction_pct']}% -> {args.output}"
    )
    return 0 if agg["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
