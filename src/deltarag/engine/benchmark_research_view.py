"""Project checked-in research JSON into metrics and replay rows."""

from __future__ import annotations

import statistics
from typing import Any


def _mismatch(message: str) -> None:
    from deltarag.engine.benchmark_research import EvidenceMismatch

    raise EvidenceMismatch(message)


def _metric(en: str, zh: str, value: object, comparable: bool = False) -> dict[str, Any]:
    return {"label": en, "label_zh": zh, "value": str(value), "comparable": comparable}


def _cols(*pairs: tuple[str, str, str]) -> list[dict[str, str]]:
    return [{"key": key, "label": en, "label_zh": zh} for key, en, zh in pairs]


def _payload(loaded: list[tuple[dict[str, Any], Any]], report_id: str) -> Any:
    for report, payload in loaded:
        if report["id"] == report_id:
            return payload
    _mismatch(f"Missing {report_id} evidence.")
    raise AssertionError


def project_study(
    kind: str, loaded: list[tuple[dict[str, Any], Any]]
) -> tuple[list, list, list, list]:
    if kind == "scorecard":
        return _scorecard(_payload(loaded, "scorecard"))
    if kind == "pairs":
        return _pairs(_payload(loaded, "diff-first"), _payload(loaded, "identity"))
    if kind == "parser":
        return _parser(_payload(loaded, "parser"))
    if kind == "minilm":
        return _minilm(_payload(loaded, "budget-8"), _payload(loaded, "budget-20"))
    if kind == "mock":
        return _mock(_payload(loaded, "mock-window"))
    _mismatch("Unknown research projection.")
    raise AssertionError


def _scorecard(payload: dict[str, Any]) -> tuple[list, list, list, list]:
    stage0, exp5, exp6 = (
        payload["evidence"]["stage0"],
        payload["evidence"]["exp5"],
        payload["evidence"]["exp6"],
    )
    truth = exp5["ground_truth"]
    metrics = [
        _metric(
            "Stage-0 assertions",
            "Stage-0 断言",
            f"{stage0['checks'] - len(stage0['failures'])}/{stage0['checks']}",
            True,
        ),
        _metric(
            "Verified files",
            "核验文件",
            f"{payload['verification']['passed_files']}/{payload['verification']['checked_files']}",
            True,
        ),
        _metric(
            "Pairs / pages",
            "版本对 / 页",
            f"{payload['verification']['verified_pairs']} / {payload['verification']['physical_pages']}",
            True,
        ),
        _metric(
            "Exp 5 anchors",
            "Exp 5 锚点",
            f"{truth['verified_query_anchors']} query, {truth['verified_forbidden_anchors']} forbidden, {truth['verified_change_locations']} changes",
        ),
        _metric("Exp 5 rows", "Exp 5 结果行", exp5["result_rows"]),
        _metric("Exp 6 evidence", "Exp 6 证据", exp6["mode"]),
        _metric("Stage-0 embedding", "Stage-0 嵌入", stage0["environment"]["embedding"]),
    ]
    rows = [
        {
            "doc_id": item["doc_id"],
            "version": str(item["version"]),
            "pages": str(item["pages"]),
            "passed": "true" if item["passed"] else "false",
            "sha256": item["sha256"],
        }
        for item in payload["verification"]["files"]
    ]
    columns = _cols(
        ("doc_id", "Document", "文档"),
        ("version", "Version", "版本"),
        ("pages", "Pages", "页数"),
        ("passed", "Passed", "通过"),
        ("sha256", "SHA-256", "SHA-256"),
    )
    return metrics, columns, rows, []


def _pairs(payload: dict[str, Any], identity: dict[str, Any]) -> tuple[list, list, list, list]:
    if (
        payload.get("gold")
        or payload.get("formal_truth")
        or payload.get("gold_records")
        or payload.get("status") != "draft_only"
    ):
        _mismatch("Acquired evidence was marked gold.")
    review = identity.get("human_review") or {}
    if (
        identity.get("formal_truth_admission")
        or identity.get("blind_review_admission")
        or review.get("admitted")
        or identity.get("gold_records")
        or identity.get("admitted_doc_ids")
    ):
        _mismatch("Identity precheck was admitted as gold.")
    rows, sources, pages = [], [], 0
    for pair in payload["pairs"]:
        diff = pair["diff_first"]
        if (
            diff.get("gold")
            or pair.get("formal_truth")
            or diff.get("label_status") != "draft_candidate"
        ):
            _mismatch("A candidate pair was marked gold.")
        counts: dict[str, int] = {}
        for item in diff["candidates"]:
            if item.get("gold"):
                _mismatch("A page candidate was marked gold.")
            counts[item["change_type"]] = counts.get(item["change_type"], 0) + 1
        editions = []
        for snap in pair["snapshots"]:
            pages += int(snap["physical_pages"])
            editions.append(f"{snap['edition']} ({snap['physical_pages']})")
            sources.append(
                {"label": snap["edition"], "label_zh": snap["edition"], "href": snap["source_url"]}
            )
        rows.append(
            {
                "family": pair["family"],
                "editions": " → ".join(editions),
                "unchanged": str(diff["unchanged_pages"]),
                "removed": str(counts.get("removed", 0)),
                "added": str(counts.get("added", 0)),
                "gold": "false",
                "label": diff["label_status"],
            }
        )
    metrics = [
        _metric("Pairs / pages", "版本对 / 页", f"{len(rows)} / {pages}"),
        _metric("Gold records", "金标准记录", len(payload.get("gold_records") or [])),
        _metric("Identity admission", "身份预检准入", "false"),
        _metric("Label status", "标注状态", "draft_candidate"),
    ]
    columns = _cols(
        ("family", "Family", "文档族"),
        ("editions", "Editions", "版本"),
        ("unchanged", "Unchanged pages", "未改页"),
        ("removed", "Draft removed", "草拟删除"),
        ("added", "Draft added", "草拟新增"),
        ("gold", "Gold", "金标准"),
        ("label", "Label", "标签"),
    )
    return metrics, columns, rows, sources


def _stage_count(arm: dict[str, Any], stage: str) -> int:
    return sum(bool(case["stages"][stage]) for case in arm["cases"])


def _parser(payload: dict[str, Any]) -> tuple[list, list, list, list]:
    if payload.get("embedder") != "mock-hash-384":
        _mismatch("Parser diagnostic is not the recorded mock embedder.")
    paired = payload["comparison"]["top5_paired_difference"]
    lo, hi = paired["ci95"]
    metrics = [
        _metric(
            "PyMuPDF top 5",
            "PyMuPDF 前五",
            f"{_stage_count(payload['pymupdf'], 'top5_anchor')}/36",
            True,
        ),
        _metric(
            "Docling top 5",
            "Docling 前五",
            f"{_stage_count(payload['docling'], 'top5_anchor')}/36",
            True,
        ),
        _metric("Docling version", "Docling 版本", payload["docling_version"]),
        _metric(
            "Rank-input pool",
            "排序前候选",
            f"{_stage_count(payload['pymupdf'], 'rank_input_anchor')}/36 vs {_stage_count(payload['docling'], 'rank_input_anchor')}/36",
            True,
        ),
        _metric(
            "Fused pool",
            "融合候选",
            f"{_stage_count(payload['pymupdf'], 'fused_pool_anchor')}/36 vs {_stage_count(payload['docling'], 'fused_pool_anchor')}/36",
            True,
        ),
        _metric(
            "Top-5 paired difference",
            "前五配对差",
            f"{paired['estimate'] * 100:.2f} pp ({lo * 100:.2f}–{hi * 100:.2f})",
            True,
        ),
        _metric("Embedder", "嵌入", "mock-hash-384"),
    ]
    rows = [
        {
            "query": item["query"],
            "document": item["document"],
            "pymupdf_top5": "true" if item["pymupdf_top5"] else "false",
            "docling_top5": "true" if item["docling_top5"] else "false",
            "relation": item["relation"],
        }
        for item in payload["comparison"]["items"]
    ]
    columns = _cols(
        ("query", "Query", "问题"),
        ("document", "Document", "文档"),
        ("pymupdf_top5", "PyMuPDF top 5", "PyMuPDF 前五"),
        ("docling_top5", "Docling top 5", "Docling 前五"),
        ("relation", "Earliest-loss relation", "最早丢失关系"),
    )
    return metrics, columns, rows, []


def _rank(value: int) -> str:
    return "miss" if not value else str(value)


def _minilm(left: dict[str, Any], right: dict[str, Any]) -> tuple[list, list, list, list]:
    rows = []
    for a, b in zip(left["cases"], right["cases"], strict=True):
        if (a["document"], a["query"], a["page"]) != (b["document"], b["query"], b["page"]):
            _mismatch("MiniLM runs are not the same frozen questions.")
        rows.append(
            {
                "query": a["query"],
                "document": a["document"],
                "page": str(a["page"]),
                "rank_8": _rank(a["evidence_rank"]),
                "rank_20": _rank(b["evidence_rank"]),
                "ms_8": f"{a['query_ms']:.1f}",
                "ms_20": f"{b['query_ms']:.1f}",
            }
        )
    metrics = [
        _metric(
            "Top 5",
            "前五",
            f"{left['metrics']['evidence_at_5']}/36 vs {right['metrics']['evidence_at_5']}/36",
            True,
        ),
        _metric(
            "First position",
            "首位",
            f"{left['metrics']['evidence_at_1']}/36 vs {right['metrics']['evidence_at_1']}/36",
            True,
        ),
        _metric(
            "Localized top 5",
            "章节定位前五",
            f"{left['metrics']['localized_evidence_at_5']}/36 vs {right['metrics']['localized_evidence_at_5']}/36",
            True,
        ),
        _metric(
            "Local P50",
            "本地 P50",
            f"{statistics.median(case['query_ms'] for case in left['cases']):.1f} ms vs {statistics.median(case['query_ms'] for case in right['cases']):.1f} ms",
            True,
        ),
        _metric("Embedder", "嵌入", "all-MiniLM-L6-v2"),
    ]
    columns = _cols(
        ("query", "Query", "问题"),
        ("document", "Document", "文档"),
        ("page", "Page", "页"),
        ("rank_8", "Budget 8 rank", "预算 8 名次"),
        ("rank_20", "Budget 20 rank", "预算 20 名次"),
        ("ms_8", "Budget 8 ms", "预算 8 毫秒"),
        ("ms_20", "Budget 20 ms", "预算 20 毫秒"),
    )
    return metrics, columns, rows, []


def _mock(payload: dict[str, Any]) -> tuple[list, list, list, list]:
    protocol, summary = payload["protocol"], payload["summary"]
    if protocol.get("embedder") != "mock-hash-384" or protocol.get("reranker") != "none":
        _mismatch("Mock diagnostic protocol does not match the recorded run.")
    rows = [
        {
            "query": case["query"],
            "document": case["document"],
            "page": str(case["page"]),
            "fused_rank": _rank(case["control"]["fused_rank"]),
            "window_8": "true" if case["control"]["in_window"] else "false",
            "window_20": "true" if case["treatment"]["in_window"] else "false",
            "top5": "true" if case["control"]["in_top5"] else "false",
        }
        for case in payload["cases"]
    ]
    metrics = [
        _metric(
            "Window hit",
            "窗口命中",
            f"{summary['window_hit']['8']}/36 vs {summary['window_hit']['20']}/36",
            True,
        ),
        _metric(
            "Unreranked top 5",
            "无重排前五",
            f"{summary['top5_hit']['8']}/36 vs {summary['top5_hit']['20']}/36",
            True,
        ),
        _metric(
            "Window gain / loss", "窗口增减", f"+{summary['gained']} / -{summary['lost']}", True
        ),
        _metric(
            "Adopt budget 20",
            "采纳预算 20",
            str(bool(summary["decision"]["adopt_product_default"])).lower(),
        ),
        _metric("Embedder", "嵌入", protocol["embedder"]),
    ]
    columns = _cols(
        ("query", "Query", "问题"),
        ("document", "Document", "文档"),
        ("page", "Page", "页"),
        ("fused_rank", "Fusion rank", "融合名次"),
        ("window_8", "Window 8", "窗口 8"),
        ("window_20", "Window 20", "窗口 20"),
        ("top5", "Top 5", "前五"),
    )
    return metrics, columns, rows, []
