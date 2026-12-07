"""Offline, draft-only candidate intake for LivingDocBench."""

from __future__ import annotations

import itertools
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pymupdf
from livingdocbench_intake_report import (
    _byte_row,
    _page_accounting,
    _report_shell,
    _temporal_report,
)
from livingdocbench_intake_schema import (
    IntakeEvidence,
    ObservedFile,
    assert_not_formal_truth,
    assert_observation_covers,
    bind_evidence,
    formal_doc_ids,
    load_evidence,
    load_intake_catalog,
    load_observation,
)
from livingdocbench_registry import BENCHMARKS, CATALOG, DATASETS, Catalog, digest

EXP5_FIXTURE = BENCHMARKS / "fixtures/exp5-livingdoc-queries.json"
INTAKE_CATALOG = BENCHMARKS / "fixtures/livingdocbench-intake-catalog.json"
INTAKE_EVIDENCE = BENCHMARKS / "fixtures/livingdocbench-intake-evidence.json"
INTAKE_OBSERVATION = BENCHMARKS / "fixtures/livingdocbench-intake-observation.json"


def normalize_text(value: str) -> str:
    for dash in ("\u2010", "\u2011", "\u2013", "\u2014"):
        value = value.replace(dash, "-")
    return " ".join(value.split())


def draft_page_diff(before: list[str], after: list[str]) -> dict:
    before_counts = Counter(before)
    after_counts = Counter(after)
    consumed_after = Counter(after)
    removed = []
    for index, page_hash in enumerate(before, start=1):
        if consumed_after[page_hash]:
            consumed_after[page_hash] -= 1
            continue
        removed.append(_draft("removed", index, page_hash))
    consumed_before = Counter(before)
    added = []
    for index, page_hash in enumerate(after, start=1):
        if consumed_before[page_hash]:
            consumed_before[page_hash] -= 1
            continue
        added.append(_draft("added", index, page_hash))
    return {
        "label_status": "draft_candidate",
        "gold": False,
        "human_review": "not_admitted",
        "match_basis": "exact_normalized_page_text_sha256",
        "section_alignment": False,
        "unchanged_pages": sum((before_counts & after_counts).values()),
        "duplicate_hash_pages": {
            "before": sum(count for count in before_counts.values() if count > 1),
            "after": sum(count for count in after_counts.values() if count > 1),
        },
        "emitted_change_types": ["added", "removed"],
        "withheld_change_types": ["modified", "moved", "renamed"],
        "candidates": removed + added,
    }


def _draft(change_type: str, physical_page: int, page_hash: str) -> dict:
    return {
        "label_status": "draft_candidate",
        "gold": False,
        "human_review": "not_admitted",
        "change_type": change_type,
        "physical_page": physical_page,
        "page_text_sha256": page_hash,
    }


def page_records(path: Path) -> tuple[int, list[str], str, str]:
    with pymupdf.open(path) as pdf:
        if not pdf.is_pdf:
            raise ValueError(f"Invalid PDF: {path}")
        texts = [normalize_text(page.get_text("text")) for page in pdf]
        meta = pdf.metadata or {}
        created = str(meta.get("creationDate") or "")
        modified = str(meta.get("modDate") or "")
        return pdf.page_count, texts, created, modified


def run_intake(
    *,
    catalog_path: Path,
    evidence_path: Path,
    observation_path: Path,
    datasets: Path = DATASETS,
    formal_catalog: Path = CATALOG,
    exp5_fixture: Path = EXP5_FIXTURE,
) -> dict:
    catalog = load_intake_catalog(catalog_path)
    evidence = load_evidence(evidence_path)
    observation = load_observation(observation_path)
    formal_ids = formal_doc_ids(formal_catalog, exp5_fixture)
    assert_not_formal_truth(catalog, formal_ids)
    bind_evidence(catalog, evidence)
    assert_observation_covers(catalog, observation)
    root = datasets.resolve()
    present: list[tuple[ObservedFile, Path]] = []
    missing = []
    for observed in observation.files:
        path = (root / observed.path).resolve()
        if not path.is_relative_to(root):
            raise ValueError("path_outside_dataset_root")
        if path.is_file():
            present.append((observed, path))
        else:
            missing.append(observed.path)
    byte_rows = []
    page_text: dict[tuple[str, int], list[str]] = {}
    for observed, path in present:
        file_hash = digest(path)
        count, pages, created, modified = page_records(path)
        errors = []
        if file_hash != observed.sha256:
            errors.append("sha256_mismatch")
        if count != observed.pages:
            errors.append("pdf_page_count_mismatch")
        if observed.pdf_creation_date is not None and created != observed.pdf_creation_date:
            errors.append("pdf_creation_date_mismatch")
        if observed.pdf_mod_date is not None and modified != observed.pdf_mod_date:
            errors.append("pdf_mod_date_mismatch")
        if errors:
            raise ValueError(f"{observed.path}: {', '.join(errors)}")
        page_text[(observed.doc_id, observed.version)] = pages
        byte_rows.append(_byte_row(observed, file_hash, count))
    for path in missing:
        byte_rows.append({"path": path, "present": False})
    report = _report_shell(catalog, evidence, observation, formal_catalog, exp5_fixture, formal_ids)
    report["bytes"] = byte_rows
    report["temporal"] = _temporal_report(evidence, observation)
    report["page_accounting"] = _page_accounting(catalog, observation, missing)
    if missing:
        report["status"] = "bytes_absent"
        report["diff_first"] = None
        report["anchors_checked"] = False
        return report
    _check_anchors(evidence, page_text)
    report["anchors_checked"] = True
    pairs = _version_pairs(catalog)
    if len(pairs) != 1:
        raise ValueError("This intake runner diffs one adjacent version pair")
    before_key, after_key = pairs[0]
    before_hashes = [sha256(text.encode()).hexdigest() for text in page_text[before_key]]
    after_hashes = [sha256(text.encode()).hexdigest() for text in page_text[after_key]]
    report["diff_first"] = draft_page_diff(before_hashes, after_hashes)
    report["diff_first"]["doc_id"] = before_key[0]
    report["diff_first"]["from_version"] = before_key[1]
    report["diff_first"]["to_version"] = after_key[1]
    report["status"] = "draft_only"
    return report


def _version_pairs(catalog: Catalog) -> list[tuple[tuple[str, int], tuple[str, int]]]:
    pairs = []
    for document in catalog.documents:
        versions = [revision.version for revision in document.versions]
        for left, right in itertools.pairwise(versions):
            pairs.append(((document.doc_id, left), (document.doc_id, right)))
    return pairs


def _check_anchors(evidence: IntakeEvidence, cache: dict[tuple[str, int], list[str]]) -> None:
    checks = [
        (check.doc_id, check.version, check.physical_page, check.anchor)
        for check in evidence.text_checks
    ]
    for group in evidence.groups:
        for point in group.points:
            page = int(point.locator.split(":", 1)[1])
            checks.append((group.doc_id, group.version, page, point.anchor))
    for doc_id, version, page, anchor in checks:
        pages = cache[(doc_id, version)]
        if page > len(pages) or normalize_text(anchor) not in pages[page - 1]:
            raise ValueError(f"Anchor not on {doc_id} v{version} physical page {page}: {anchor}")
