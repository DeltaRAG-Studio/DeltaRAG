"""Intake candidates stay metadata-only and never become formal truth."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from pydantic import ValidationError

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
sys.path.insert(0, str(BENCH))

from livingdocbench_intake import (
    DATASETS,
    draft_page_diff,
    run_intake,
)
from livingdocbench_intake_schema import IntakeEvidence, StatedTime, load_intake_catalog
from livingdocbench_registry import Catalog, digest, load_catalog, verify_local

INTAKE_CATALOG = BENCH / "fixtures/livingdocbench-intake-catalog.json"
INTAKE_EVIDENCE = BENCH / "fixtures/livingdocbench-intake-evidence.json"
INTAKE_OBSERVATION = BENCH / "fixtures/livingdocbench-intake-observation.json"
FORMAL_CATALOG = BENCH / "fixtures/livingdocbench-v1-catalog.json"
EXP5 = BENCH / "fixtures/exp5-livingdoc-queries.json"
PDF_A = DATASETS / "livingdocbench-intake/nist-sp800-63-3.pdf"
PDF_B = DATASETS / "livingdocbench-intake/nist-sp800-63-4.pdf"


def _pdf(path: Path, lines: list[str]) -> None:
    with pymupdf.open() as pdf:
        for line in lines:
            page = pdf.new_page()
            page.insert_text((72, 72), line)
        pdf.save(path)


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _process_bundle(tmp_path: Path) -> dict[str, Path]:
    before = tmp_path / "before.pdf"
    after = tmp_path / "after.pdf"
    _pdf(before, ["Effective marker 2024-01-02 Disclosure marker 2024-01-01", "alpha stable"])
    _pdf(after, ["Publication marker 2024-05", "alpha stable", "gamma added"])
    catalog = {
        "schema_version": 1,
        "benchmark": "LivingDocBench v1",
        "documents": [
            {
                "doc_id": "intake-process-fixture",
                "title": "Process fixture",
                "domain": "engineering_standards",
                "tier": 1,
                "status": "catalog_candidate",
                "versions": [
                    {
                        "version": 1,
                        "revision": "v1",
                        "source_url": "https://example.com/v1",
                        "license": {
                            "identifier": "process-fixture",
                            "evidence_url": "https://example.com/license",
                            "redistribution": "source_link_only",
                            "review": "Synthetic process fixture.",
                        },
                        "metadata": {"kind": "synthetic"},
                    },
                    {
                        "version": 2,
                        "revision": "v2",
                        "source_url": "https://example.com/v2",
                        "license": {
                            "identifier": "process-fixture",
                            "evidence_url": "https://example.com/license",
                            "redistribution": "source_link_only",
                            "review": "Synthetic process fixture.",
                        },
                        "metadata": {
                            "stated_publication": "2024-05",
                            "stated_publication_precision": "month",
                        },
                    },
                ],
            }
        ],
    }
    evidence = {
        "schema_version": 1,
        "kind": "stated_time_evidence",
        "formal_truth": False,
        "blind_review_admission": False,
        "human_review": {
            "admitted": False,
            "qualification": "insufficient_for_blind_review",
            "reasons": ["process_fixture"],
        },
        "groups": [
            {
                "group_id": "cover",
                "doc_id": "intake-process-fixture",
                "version": 1,
                "same_source": "same_pdf_page",
                "contrast": "effective_vs_notice_updated",
                "points": [
                    {
                        "role": "withdrawal_date",
                        "clock": "effective",
                        "precision": "day",
                        "stated": "2024-01-02",
                        "locator": "physical_page:1",
                        "anchor": "2024-01-02",
                    },
                    {
                        "role": "notice_date_updated",
                        "clock": "notice_updated",
                        "precision": "day",
                        "stated": "2024-01-01",
                        "locator": "physical_page:1",
                        "anchor": "2024-01-01",
                    },
                ],
            },
            {
                "group_id": "publication",
                "doc_id": "intake-process-fixture",
                "version": 2,
                "same_source": "same_pdf",
                "contrast": "none",
                "points": [
                    {
                        "role": "stated_publication",
                        "clock": "publication_statement",
                        "precision": "month",
                        "stated": "2024-05",
                        "locator": "physical_page:1",
                        "anchor": "2024-05",
                    }
                ],
            },
        ],
        "text_checks": [],
    }
    observation = {
        "schema_version": 1,
        "kind": "local_byte_observation",
        "formal_truth": False,
        "files": [
            {
                "doc_id": "intake-process-fixture",
                "version": 1,
                "path": "before.pdf",
                "pages": 2,
                "sha256": digest(before),
            },
            {
                "doc_id": "intake-process-fixture",
                "version": 2,
                "path": "after.pdf",
                "pages": 3,
                "sha256": digest(after),
            },
        ],
        "official_fetch": [
            {
                "doc_id": "intake-process-fixture",
                "version": 1,
                "source_url": "https://example.com/v1",
                "file_url": "https://example.com/v1.pdf",
                "file_url_status": "conventional_unconfirmed",
                "filename": "v1.pdf",
            },
            {
                "doc_id": "intake-process-fixture",
                "version": 2,
                "source_url": "https://example.com/v2",
                "file_url": "https://example.com/v2.pdf",
                "file_url_status": "conventional_unconfirmed",
                "filename": "v2.pdf",
            },
        ],
    }
    paths = {
        "catalog": tmp_path / "catalog.json",
        "evidence": tmp_path / "evidence.json",
        "observation": tmp_path / "observation.json",
        "datasets": tmp_path,
    }
    _write(paths["catalog"], catalog)
    _write(paths["evidence"], evidence)
    _write(paths["observation"], observation)
    return paths


def test_intake_catalog_is_metadata_only_and_outside_formal_truth():
    catalog = load_intake_catalog(INTAKE_CATALOG)
    assert [document.doc_id for document in catalog.documents] == ["nist-sp800-63"]
    document = catalog.documents[0]
    assert document.status == "catalog_candidate"
    assert document.versions[0].metadata["stated_publication"] == "2017-06"
    assert document.versions[0].metadata["stated_publication_precision"] == "month"
    assert document.versions[1].metadata["stated_publication"] == "2025-07"
    formal = load_catalog(FORMAL_CATALOG)
    assert "nist-sp800-63" not in {row.doc_id for row in formal.documents}
    fixture = json.loads(EXP5.read_text(encoding="utf-8"))
    assert "nist-sp800-63" not in {row["doc_id"] for row in fixture["documents"]}
    checked = verify_local(catalog, DATASETS)
    assert checked["verified_pairs"] == 0
    assert checked["checked_files"] == 0
    assert checked["catalog_candidates"] == ["nist-sp800-63"]
    assert checked["ok"] is False


def test_candidate_cannot_carry_hash_or_collapse_same_source_times():
    payload = json.loads(INTAKE_CATALOG.read_text(encoding="utf-8"))
    payload["documents"][0]["versions"][0]["sha256"] = "ab" * 32
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Catalog.model_validate(payload)
    with pytest.raises(ValidationError, match="precision or locator"):
        StatedTime.model_validate(
            {
                "role": "stated_publication",
                "clock": "publication_statement",
                "precision": "month",
                "stated": "2017-06-01",
                "locator": "physical_page:3",
                "anchor": "June 2017",
            }
        )
    evidence = json.loads(INTAKE_EVIDENCE.read_text(encoding="utf-8"))
    evidence["groups"][0]["points"][1]["stated"] = evidence["groups"][0]["points"][0]["stated"]
    with pytest.raises(ValidationError, match="must stay distinct"):
        IntakeEvidence.model_validate(evidence)


def test_month_precision_rejects_a_promoted_day_and_review_cannot_be_admitted():
    evidence = json.loads(INTAKE_EVIDENCE.read_text(encoding="utf-8"))
    evidence["human_review"]["admitted"] = True
    with pytest.raises(ValidationError):
        IntakeEvidence.model_validate(evidence)
    evidence = json.loads(INTAKE_EVIDENCE.read_text(encoding="utf-8"))
    evidence["blind_review_admission"] = True
    with pytest.raises(ValidationError):
        IntakeEvidence.model_validate(evidence)


def test_diff_emits_only_unmatched_page_drafts():
    report = draft_page_diff(["aa", "bb", "aa"], ["aa", "cc"])
    assert report["gold"] is False
    assert report["unchanged_pages"] == 1
    assert report["withheld_change_types"] == ["modified", "moved", "renamed"]
    assert [(row["change_type"], row["physical_page"]) for row in report["candidates"]] == [
        ("removed", 2),
        ("removed", 3),
        ("added", 2),
    ]
    assert all(
        row["label_status"] == "draft_candidate" and row["gold"] is False
        for row in report["candidates"]
    )


def test_offline_process_fixture_does_not_enter_formal_files(tmp_path: Path):
    paths = _process_bundle(tmp_path)
    before = {path: digest(path) for path in (FORMAL_CATALOG, EXP5, INTAKE_CATALOG)}
    report = run_intake(
        catalog_path=paths["catalog"],
        evidence_path=paths["evidence"],
        observation_path=paths["observation"],
        datasets=paths["datasets"],
        formal_catalog=FORMAL_CATALOG,
        exp5_fixture=EXP5,
    )
    assert report["status"] == "draft_only"
    assert report["formal_truth_admission"] is False
    assert report["blind_review_admission"] is False
    assert report["admitted_doc_ids"] == []
    assert report["gold_records"] == []
    assert report["documents"][0]["status"] == "catalog_candidate"
    assert "sha256" not in report["documents"][0]["versions"][0]
    contrast = report["temporal"]["same_source_contrasts"][0]
    assert [point["stated"] for point in contrast["points"]] == ["2024-01-02", "2024-01-01"]
    assert {point["clock"] for point in contrast["points"]} == {"effective", "notice_updated"}
    assert all(point["promoted_to_valid_from"] is False for point in contrast["points"])
    assert all(point["promoted_to_known_from"] is False for point in contrast["points"])
    assert report["diff_first"]["unchanged_pages"] == 1
    assert {row["change_type"] for row in report["diff_first"]["candidates"]} == {
        "added",
        "removed",
    }
    assert {path: digest(path) for path in before} == before
    output = tmp_path / "nested/intake.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(BENCH / "run_livingdocbench_intake.py"),
            "--mode",
            "offline",
            "--catalog",
            str(paths["catalog"]),
            "--evidence",
            str(paths["evidence"]),
            "--observation",
            str(paths["observation"]),
            "--datasets",
            str(paths["datasets"]),
            "--formal-catalog",
            str(FORMAL_CATALOG),
            "--exp5-fixture",
            str(EXP5),
            "--output",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["status"] == "draft_only"
    assert written["gold_records"] == []


def test_missing_bytes_exit_without_diff(tmp_path: Path):
    paths = _process_bundle(tmp_path)
    (paths["datasets"] / "before.pdf").unlink()
    (paths["datasets"] / "after.pdf").unlink()
    report = run_intake(
        catalog_path=paths["catalog"],
        evidence_path=paths["evidence"],
        observation_path=paths["observation"],
        datasets=paths["datasets"],
        formal_catalog=FORMAL_CATALOG,
        exp5_fixture=EXP5,
    )
    assert report["status"] == "bytes_absent"
    assert report["diff_first"] is None
    assert report["formal_truth_admission"] is False
    assert report["official_fetch"][0]["bytes_match_file_url"] == "unconfirmed"
    assert "shasum -a 256" in report["official_fetch"][0]["command"]
    completed = subprocess.run(
        [
            sys.executable,
            str(BENCH / "run_livingdocbench_intake.py"),
            "--mode",
            "offline",
            "--catalog",
            str(paths["catalog"]),
            "--evidence",
            str(paths["evidence"]),
            "--observation",
            str(paths["observation"]),
            "--datasets",
            str(paths["datasets"]),
            "--formal-catalog",
            str(FORMAL_CATALOG),
            "--exp5-fixture",
            str(EXP5),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 2
    assert "bytes are absent" in completed.stderr
    assert "curl -fsSL" in completed.stderr


def test_formal_id_collision_is_rejected(tmp_path: Path):
    paths = _process_bundle(tmp_path)
    catalog = json.loads(paths["catalog"].read_text(encoding="utf-8"))
    catalog["documents"][0]["doc_id"] = "fips203"
    for group_name in ("groups",):
        payload = json.loads(paths["evidence"].read_text(encoding="utf-8"))
        for group in payload[group_name]:
            group["doc_id"] = "fips203"
        _write(paths["evidence"], payload)
    observation = json.loads(paths["observation"].read_text(encoding="utf-8"))
    for row in observation["files"] + observation["official_fetch"]:
        row["doc_id"] = "fips203"
    _write(paths["catalog"], catalog)
    _write(paths["observation"], observation)
    with pytest.raises(ValueError, match="formal truth"):
        run_intake(
            catalog_path=paths["catalog"],
            evidence_path=paths["evidence"],
            observation_path=paths["observation"],
            datasets=paths["datasets"],
            formal_catalog=FORMAL_CATALOG,
            exp5_fixture=EXP5,
        )


@pytest.mark.skipif(
    not (PDF_A.is_file() and PDF_B.is_file()), reason="NIST intake PDFs are local-only"
)
def test_real_nist_pair_stays_a_draft_observation():
    report = run_intake(
        catalog_path=INTAKE_CATALOG,
        evidence_path=INTAKE_EVIDENCE,
        observation_path=INTAKE_OBSERVATION,
        datasets=DATASETS,
    )
    assert report["status"] == "draft_only"
    assert report["formal_truth_admission"] is False
    assert report["blind_review_admission"] is False
    assert report["human_review"]["qualification"] == "insufficient_for_blind_review"
    assert report["admitted_doc_ids"] == []
    assert report["gold_records"] == []
    assert report["anchors_checked"] is True
    accounting = {row["version"]: row for row in report["page_accounting"]}
    assert accounting[1]["printed_pages"] == 75
    assert accounting[1]["physical_pages"] == 76
    assert accounting[2]["physical_pages"] == 96
    contrasts = {row["group_id"]: row for row in report["temporal"]["same_source_contrasts"]}
    cover = contrasts["sp800-63-3-withdrawal-cover"]
    assert [(point["clock"], point["stated"], point["precision"]) for point in cover["points"]] == [
        ("effective", "2025-08-01", "day"),
        ("notice_updated", "2025-07-24", "day"),
    ]
    body = contrasts["sp800-63-3-body-dates"]
    assert [(point["clock"], point["stated"], point["precision"]) for point in body["points"]] == [
        ("publication_statement", "2017-06", "month"),
        ("content_as_of", "2020-03-02", "day"),
    ]
    publication = contrasts["sp800-63-4-publication-and-approval"]
    assert [(point["clock"], point["stated"]) for point in publication["points"]] == [
        ("publication_statement", "2025-07"),
        ("approval", "2025-04-28"),
    ]
    assert report["temporal"]["registry_valid_from_written"] is False
    assert report["temporal"]["registry_known_from_written"] is False
    collisions = report["temporal"]["calendar_day_collisions"]
    assert collisions == [
        {
            "doc_id": "nist-sp800-63",
            "version": 1,
            "stated_role": "withdrawal_date",
            "stated_clock": "effective",
            "stated": "2025-08-01",
            "stated_precision": "day",
            "file_role": "pdf_mod_date",
            "file_clock": "file_metadata",
            "file_instant": "2025-08-01T13:28:54-04:00",
            "equated": False,
        }
    ]
    file_meta = report["bytes"][1]["file_metadata"]
    assert file_meta[0]["iso"] == "2025-07-15T21:27:57Z"
    assert file_meta[0]["promoted_to_valid_from"] is False
    diff = report["diff_first"]
    assert diff["gold"] is False
    assert diff["doc_id"] == "nist-sp800-63"
    assert set(diff["emitted_change_types"]) == {"added", "removed"}
    assert "modified" in diff["withheld_change_types"]
    assert all(row["gold"] is False for row in diff["candidates"])
    assert report["official_fetch"][0]["bytes_match_file_url"] == "unconfirmed"
    assert report["official_fetch"][0]["file_url"].endswith("NIST.SP.800-63-3.pdf")
