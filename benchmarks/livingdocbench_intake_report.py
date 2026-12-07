"""Temporal evidence and physical page accounting for candidate reports."""

from __future__ import annotations

import shlex
from pathlib import Path

from livingdocbench_intake_schema import (
    ByteObservation,
    IntakeEvidence,
    ObservedFile,
    parse_pdf_date,
)
from livingdocbench_registry import Catalog, digest


def fetch_command(url: str, filename: str) -> str:
    quoted_name = shlex.quote(filename)
    return (
        "curl -fsSL -A 'Mozilla/5.0' -o "
        + quoted_name
        + " "
        + shlex.quote(url)
        + " && shasum -a 256 "
        + quoted_name
    )


def _byte_row(observed: ObservedFile, file_hash: str, count: int) -> dict:
    row = {
        "doc_id": observed.doc_id,
        "version": observed.version,
        "path": observed.path,
        "present": True,
        "sha256": file_hash,
        "pages": count,
        "formal_truth": False,
    }
    if observed.pdf_creation_date is None or observed.pdf_mod_date is None:
        return row
    row["file_metadata"] = [
        _file_stamp("pdf_creation_date", observed.pdf_creation_date),
        _file_stamp("pdf_mod_date", observed.pdf_mod_date),
    ]
    return row


def _file_stamp(role: str, raw: str) -> dict:
    return {
        "role": role,
        "clock": "file_metadata",
        "precision": "instant",
        "raw": raw,
        "iso": parse_pdf_date(raw),
        "promoted_to_valid_from": False,
        "promoted_to_known_from": False,
    }


def _report_shell(
    catalog: Catalog,
    evidence: IntakeEvidence,
    observation: ByteObservation,
    formal_catalog: Path,
    exp5_fixture: Path,
    formal_ids: set[str],
) -> dict:
    return {
        "schema_version": 1,
        "benchmark": "LivingDocBench v1",
        "report": "LivingDocBench intake observation",
        "mode": "offline",
        "formal_truth_admission": False,
        "blind_review_admission": False,
        "admitted_doc_ids": [],
        "gold_records": [],
        "human_review": evidence.human_review.model_dump(mode="json"),
        "documents": [document.model_dump(mode="json") for document in catalog.documents],
        "excluded_formal_inputs": {
            "catalog_sha256": digest(formal_catalog),
            "exp5_fixture_sha256": digest(exp5_fixture),
            "formal_doc_ids_checked": len(formal_ids),
        },
        "official_fetch": [
            {
                **item.model_dump(mode="json"),
                "bytes_match_file_url": "unconfirmed",
                "command": fetch_command(str(item.file_url), item.filename),
            }
            for item in observation.official_fetch
        ],
    }


def _temporal_report(evidence: IntakeEvidence, observation: ByteObservation) -> dict:
    groups = []
    stated_points = []
    for group in evidence.groups:
        points = []
        for point in group.points:
            dumped = point.model_dump(mode="json")
            dumped["doc_id"] = group.doc_id
            dumped["version"] = group.version
            dumped["promoted_to_valid_from"] = False
            dumped["promoted_to_known_from"] = False
            points.append(dumped)
            stated_points.append(dumped)
        groups.append(
            {
                "group_id": group.group_id,
                "doc_id": group.doc_id,
                "version": group.version,
                "same_source": group.same_source,
                "contrast": group.contrast,
                "points": points,
                "promoted_to_registry": False,
            }
        )
    return {
        "groups": groups,
        "same_source_contrasts": [group for group in groups if group["contrast"] != "none"],
        "calendar_day_collisions": _calendar_collisions(stated_points, observation),
        "registry_valid_from_written": False,
        "registry_known_from_written": False,
    }


def _calendar_collisions(points: list[dict], observation: ByteObservation) -> list[dict]:
    collisions = []
    for observed in observation.files:
        stamps = (
            ("pdf_creation_date", observed.pdf_creation_date),
            ("pdf_mod_date", observed.pdf_mod_date),
        )
        for role, raw in stamps:
            if raw is None:
                continue
            instant = parse_pdf_date(raw)
            for point in points:
                if point["doc_id"] != observed.doc_id or point["version"] != observed.version:
                    continue
                if point["precision"] != "day" or point["stated"] != instant[:10]:
                    continue
                collisions.append(
                    {
                        "doc_id": observed.doc_id,
                        "version": observed.version,
                        "stated_role": point["role"],
                        "stated_clock": point["clock"],
                        "stated": point["stated"],
                        "stated_precision": point["precision"],
                        "file_role": role,
                        "file_clock": "file_metadata",
                        "file_instant": instant,
                        "equated": False,
                    }
                )
    return collisions


def _page_accounting(
    catalog: Catalog, observation: ByteObservation, missing: list[str]
) -> list[dict]:
    observed = {(row.doc_id, row.version): row for row in observation.files}
    rows = []
    for document in catalog.documents:
        for revision in document.versions:
            row = observed[(document.doc_id, revision.version)]
            printed = revision.metadata.get("printed_pages")
            rows.append(
                {
                    "doc_id": document.doc_id,
                    "version": revision.version,
                    "printed_pages": printed,
                    "physical_pages": None if row.path in missing else row.pages,
                    "bytes_present": row.path not in missing,
                }
            )
    return rows
