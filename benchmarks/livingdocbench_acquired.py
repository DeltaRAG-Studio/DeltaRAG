"""Verify acquired LivingDocBench version pairs and build draft page diffs."""

from __future__ import annotations

import json
import re
from hashlib import sha256
from pathlib import Path, PurePosixPath

from livingdocbench_intake import draft_page_diff, page_records
from livingdocbench_registry import BENCHMARKS, digest

DEFAULT_MANIFEST = BENCHMARKS / "fixtures/livingdocbench-acquired-batch-2026-12-08.json"
HEX64 = re.compile(r"[0-9a-f]{64}")
HTTP = ("https://", "http://")


def _bad_pdf_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        pure.is_absolute()
        or ".." in pure.parts
        or "\\" in path
        or pure.suffix != ".pdf"
        or pure.as_posix() != path
    )


def _locate(root: Path, rel: str) -> tuple[Path | None, str | None]:
    lexical = root.joinpath(*PurePosixPath(rel).parts).resolve()
    if not lexical.is_relative_to(root):
        return None, "path_outside_dataset_root"
    return (lexical, None) if lexical.is_file() else (None, "missing_file")


def _put_url(record: dict, source: dict, key: str) -> None:
    value = source.get(key)
    if isinstance(value, str) and value.startswith(HTTP) and len(value) <= 300:
        record[key] = value
    else:
        record["errors"].append(f"invalid_{key}")


def _verify_snapshot(root: Path, row: object) -> dict:
    record: dict = {"present": False, "errors": [], "formal_truth": False}
    if not isinstance(row, dict):
        record["errors"].append("invalid_snapshot")
        return record
    edition, path = row.get("edition"), row.get("path")
    record["edition"] = edition if isinstance(edition, str) else None
    record["path"] = path if isinstance(path, str) else None
    _put_url(record, row, "source_url")
    _put_url(record, row, "provenance_url")
    if not isinstance(edition, str) or not edition.strip() or len(edition) > 80:
        record["errors"].append("invalid_edition")
    expected_hash, expected_pages = row.get("sha256"), row.get("physical_pages")
    hash_ok = isinstance(expected_hash, str) and HEX64.fullmatch(expected_hash) is not None
    pages_claimed = (
        isinstance(expected_pages, int)
        and not isinstance(expected_pages, bool)
        and expected_pages > 0
    )
    if hash_ok:
        record["expected_sha256"] = expected_hash
    else:
        record["errors"].append("invalid_sha256")
    if pages_claimed:
        record["expected_pages"] = expected_pages
    else:
        record["errors"].append("invalid_physical_pages")
    if not isinstance(path, str) or _bad_pdf_path(path):
        record["errors"].append("invalid_dataset_path")
        return record
    located, error = _locate(root, path)
    if error:
        record["errors"].append(error)
        return record
    record["present"] = True
    try:
        actual = digest(located)
    except OSError:
        record["errors"].append("unreadable_file")
        return record
    record["sha256"] = actual
    record["sha256_ok"] = bool(hash_ok and actual == expected_hash)
    if hash_ok and not record["sha256_ok"]:
        record["errors"].append("sha256_mismatch")
    try:
        count, texts, created, modified = page_records(located)
    except (OSError, RuntimeError, ValueError):
        record["errors"].append("invalid_pdf_or_unreadable")
        return record
    record["physical_pages"] = count
    record["pages_ok"] = bool(pages_claimed and count == expected_pages)
    if pages_claimed and not record["pages_ok"]:
        record["errors"].append("pdf_page_count_mismatch")
    for label, stamp in (("pdf_creation_date", created), ("pdf_mod_date", modified)):
        if stamp and len(stamp) <= 64:
            record[label] = stamp
    if not record["errors"]:
        record["page_text_sha256"] = [sha256(text.encode()).hexdigest() for text in texts]
    return record


def _drop_hashes(sides: list[dict]) -> None:
    for side in sides:
        side.pop("page_text_sha256", None)


def _family(family: object, root: Path, duplicates: set[str]) -> dict:
    if not isinstance(family, dict):
        return {
            "family": None,
            "status": "verification_failed",
            "errors": ["invalid_family"],
            "snapshots": [],
            "diff_first": None,
            "formal_truth": False,
        }
    name = family.get("family")
    report: dict = {
        "family": name if isinstance(name, str) else None,
        "formal_truth": False,
        "errors": [],
        "snapshots": [],
        "diff_first": None,
    }
    for key, limit in (("publisher", 120), ("title", 200)):
        value = family.get(key)
        if isinstance(value, str) and value.strip() and len(value) <= limit:
            report[key] = value
        else:
            report["errors"].append(f"invalid_{key}")
    _put_url(report, family, "license_evidence_url")
    snaps = family.get("snapshots")
    if not isinstance(snaps, list) or len(snaps) != 2:
        report["errors"].append("expected_one_version_pair")
        snaps = snaps[:8] if isinstance(snaps, list) else []
    sides = [_verify_snapshot(root, row) for row in snaps]
    for side in sides:
        if side.get("path") in duplicates:
            side["errors"].append("duplicate_dataset_path")
    if len(sides) == 2:
        report["from_edition"], report["to_edition"] = (side.get("edition") for side in sides)
        if report["from_edition"] and report["from_edition"] == report["to_edition"]:
            report["errors"].append("edition_pair_not_distinct")
    report["snapshots"] = sides
    ready = (
        len(sides) == 2
        and not report["errors"]
        and all(not side["errors"] and "page_text_sha256" in side for side in sides)
    )
    if ready:
        diff = draft_page_diff(sides[0]["page_text_sha256"], sides[1]["page_text_sha256"])
        diff.update(
            family=report["family"],
            from_edition=sides[0]["edition"],
            to_edition=sides[1]["edition"],
            from_sha256=sides[0]["sha256"],
            to_sha256=sides[1]["sha256"],
            formal_truth=False,
        )
        report["diff_first"] = diff
        report["status"] = "draft_only"
    elif any("missing_file" in side["errors"] for side in sides):
        report["status"] = "bytes_absent"
    else:
        report["status"] = "verification_failed"
    _drop_hashes(sides)
    return report


def build_report(manifest_path: Path, datasets: Path) -> dict:
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("manifest must be a JSON object")
    if payload.get("schema_version") != 1:
        raise ValueError("unsupported manifest schema_version")
    if payload.get("formal_truth") is not False:
        raise ValueError("manifest formal_truth must be false")
    families = payload.get("families")
    if not isinstance(families, list) or not families:
        raise ValueError("manifest has no families")
    root = datasets.resolve()
    counts: dict[str, int] = {}
    for family in families:
        snaps = family.get("snapshots") if isinstance(family, dict) else None
        for snap in snaps if isinstance(snaps, list) else []:
            path = snap.get("path") if isinstance(snap, dict) else None
            if isinstance(path, str):
                counts[path] = counts.get(path, 0) + 1
    duplicates = {path for path, count in counts.items() if count > 1}
    pairs = [_family(family, root, duplicates) for family in families]
    missing = [
        side["path"]
        for pair in pairs
        for side in pair["snapshots"]
        if "missing_file" in side["errors"] and side.get("path")
    ]
    failures = [
        {"family": pair["family"], "path": side.get("path"), "errors": list(side["errors"])}
        for pair in pairs
        for side in pair["snapshots"]
        if side["errors"]
    ]
    if any(pair["errors"] for pair in pairs) or any(
        error != "missing_file" for row in failures for error in row["errors"]
    ):
        status = "verification_failed"
    elif missing:
        status = "bytes_absent"
    else:
        status = "draft_only"
    report = {
        "schema_version": 1,
        "report": "LivingDocBench acquired Diff-First candidates",
        "stage": payload.get("stage"),
        "acquired_at": payload.get("acquired_at"),
        "mode": "offline",
        "formal_truth": False,
        "formal_truth_admission": False,
        "blind_review_admission": False,
        "gold": False,
        "human_review": "not_admitted",
        "admitted_doc_ids": [],
        "gold_records": [],
        "raw_pdf_included": False,
        "anchors_copied": False,
        "raw_pdf_redistribution": payload.get("raw_pdf_redistribution"),
        "status": status,
        "manifest_sha256": digest(manifest_path),
        "missing": missing,
        "failures": failures,
        "pairs": pairs,
    }
    if not root.is_dir():
        report["datasets_error"] = "datasets_not_a_directory"
    return report
