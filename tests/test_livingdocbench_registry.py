"""Exercise the corpus pins, offline preflight and all six scorecard dimensions."""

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

from livingdocbench_registry import Catalog, digest, load_catalog, verify_local
from livingdocbench_scorecard import EXP6, EXP6_REPORTS, compile_dimensions, read_exp6
from run_livingdocbench import _validate_exp5_subset


def _make_pdf(path: Path, text: str) -> None:
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 50), text)
        pdf.save(path)


@pytest.fixture
def local_corpus(tmp_path: Path) -> tuple[Path, Path, dict]:
    dataset = tmp_path / "data"
    dataset.mkdir()
    registry = load_catalog().model_dump(mode="json")
    registry["documents"] = [
        registry["documents"][0],
        next(doc for doc in registry["documents"] if doc["status"] == "catalog_candidate"),
    ]
    for revision in registry["documents"][0]["versions"]:
        revision["path"] = Path(revision["path"]).name
        path = dataset / revision["path"]
        _make_pdf(path, path.name)
        revision["pages"] = 1
        revision["sha256"] = digest(path)
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(registry))
    return catalog, dataset, registry


def test_catalog_pins_five_real_pairs_and_keeps_license_scopes():
    catalog = load_catalog()
    frozen = {doc.doc_id: doc for doc in catalog.documents if doc.status == "verified_local"}
    assert set(frozen) == {"fips203", "fips204", "fips205", "colpali", "rag-survey"}
    assert all(len(doc.versions) == 2 for doc in frozen.values())
    assert all(r.license.identifier == "CC0-1.0" for r in frozen["colpali"].versions)
    assert all(
        r.license.redistribution == "source_link_only" for r in frozen["rag-survey"].versions
    )
    assert {doc.doc_id for doc in catalog.documents if doc.status == "catalog_candidate"} == {
        "nist-sp800-53",
        "ietf-http-semantics",
        "edgar-nuburu-fy2023",
        "fda-q9",
    }
    fixture = json.loads((BENCH / "fixtures/exp5-livingdoc-queries.json").read_text())
    _validate_exp5_subset(catalog, fixture)
    fixture["documents"][0]["versions"][0]["sha256"] = "a" * 64
    with pytest.raises(ValueError, match="not pinned"):
        _validate_exp5_subset(catalog, fixture)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("missing", "missing_file"),
        ("hash", "sha256_mismatch"),
        ("pages", "pdf_page_count_mismatch"),
        ("symlink", "path_outside_dataset_root"),
    ],
)
def test_local_verification_reports_exact_failure(local_corpus, tmp_path, change, error):
    path, datasets, payload = local_corpus
    catalog = load_catalog(path)
    assert verify_local(catalog, datasets)["verified_pairs"] == 1
    revision = payload["documents"][0]["versions"][0]
    pdf = datasets / revision["path"]
    if change == "missing":
        pdf.unlink()
    elif change == "hash":
        pdf.write_bytes(pdf.read_bytes() + b"changed")
    elif change == "pages":
        catalog.documents[0].versions[0].pages += 1
    else:
        outside = tmp_path / "outside.pdf"
        pdf.rename(outside)
        pdf.symlink_to(outside)
    result = verify_local(catalog, datasets)
    assert result["checked_files"] == 2
    assert result["failed_files"] == 1
    assert result["ok"] is False
    assert result["files"][0]["error"] == error


def test_schema_rejects_candidate_hash_path_traversal_and_duplicate_ids(local_corpus):
    _, _, payload = local_corpus
    frozen, candidate = payload["documents"]
    candidate["versions"][0]["sha256"] = "c" * 64
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Catalog.model_validate(payload)
    candidate["versions"][0].pop("sha256")
    original = frozen["versions"][0]["path"]
    frozen["versions"][0]["path"] = "../escape.pdf"
    with pytest.raises(ValidationError, match="relative PDF path"):
        Catalog.model_validate(payload)
    frozen["versions"][0]["path"] = original
    candidate["doc_id"] = frozen["doc_id"]
    with pytest.raises(ValidationError, match="Duplicate document ID"):
        Catalog.model_validate(payload)


@pytest.mark.parametrize("mode", [("--verify-local",), ("--mode", "offline")])
def test_cli_preflight_json_and_nonzero_status(local_corpus, tmp_path, mode):
    catalog, datasets, payload = local_corpus
    output = tmp_path / "nested/check.json"
    cmd = [
        sys.executable,
        str(BENCH / "run_livingdocbench.py"),
        *mode,
        "--catalog",
        str(catalog),
        "--datasets",
        str(datasets),
        "--output",
        str(output),
    ]
    if mode == ("--verify-local",):
        subprocess.run(cmd, check=True)
        verified = json.loads(output.read_text())
        assert verified["report"] == "LivingDocBench v1 Scorecard"
        assert verified["status"] == "verified"
        assert verified["verification"]["passed_files"] == 2
    (datasets / payload["documents"][0]["versions"][1]["path"]).unlink()
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 1
    rejected = json.loads(output.read_text())
    assert rejected["status"] == "invalid_local_corpus"
    assert rejected["verification"]["failed_files"] == 1
    assert "dimensions" not in rejected


def test_exp6_requires_manifest_integrity(tmp_path):
    for name in ("manifest.json", *EXP6_REPORTS):
        (tmp_path / name).write_bytes((EXP6 / name).read_bytes())
    reports, evidence = read_exp6(tmp_path)
    assert set(reports) == set(evidence["artifact_sha256"]) == set(EXP6_REPORTS)
    (tmp_path / EXP6_REPORTS[0]).write_text("{}")
    with pytest.raises(ValueError, match="artifact hash mismatch"):
        read_exp6(tmp_path)


def test_scorecard_preserves_matched_revision_units_and_evidence_modes():
    stage0 = {
        "measurements": [
            {
                "case": "initial",
                "workload": "controlled",
                "strategy": "rebuild",
                "repeat": 1,
                "embed_items": 50,
            },
            {
                "case": "changed",
                "workload": "controlled",
                "strategy": "rebuild",
                "repeat": 1,
                "embed_items": 20,
                "pages_parsed": 4,
                "pages_total": 4,
                "wall_ms": 50,
            },
            {
                "case": "changed",
                "workload": "controlled",
                "strategy": "incremental",
                "repeat": 1,
                "embed_items": 5,
                "pages_parsed": 1,
                "pages_total": 4,
                "wall_ms": 10,
            },
        ],
        "checks": [
            {
                "case": "latest: staged content absent",
                "workload": "controlled",
                "strategy": "incremental",
                "passed": True,
            },
            {
                "case": "latest: draft notice absent",
                "workload": "public",
                "strategy": "incremental",
                "passed": False,
            },
        ],
    }
    exp5 = {
        "arms": {
            "deltarag_routed_blended": {
                "by_category": {
                    "anti_ghost_trap": {
                        "ghost_recall_rate": 0.0,
                        "metric_counts": {"ghost_recall_rate": 10},
                    },
                    "bitemporal_pit": {
                        "pit_exact_citation_accuracy": 0.6,
                        "metric_counts": {"pit_exact_citation_accuracy": 10},
                    },
                    "cross_version_diff": {
                        "cross_version_diff_f1": 0.0,
                        "metric_counts": {"cross_version_diff_f1": 5},
                    },
                }
            }
        }
    }
    exp6, _ = read_exp6()
    score = compile_dimensions(stage0, exp5, exp6)
    assert set(score) == {
        "write_amplification_and_reuse",
        "zero_ghost_staleness",
        "future_staged_isolation",
        "bitemporal_pit_citation",
        "cross_version_diff_f1",
        "high_churn_stability",
    }
    incremental = score["write_amplification_and_reuse"]["stage0_revision_writes"][0]
    assert incremental["relative_embedding_write_amplification"] == 0.25
    assert incremental["pages_parsed"] == 1
    assert score["zero_ghost_staleness"]["stage0_assertions"][0]["failures"]
    assert score["zero_ghost_staleness"]["exp5_offline"][0]["queries"] == 10
    assert score["future_staged_isolation"]["stage0_assertions"][0]["passed"] == 1
    assert score["bitemporal_pit_citation"]["exp5_offline"][0]["value"] == 0.6
    assert score["cross_version_diff_f1"]["exp5_offline"][0]["value"] == 0
    assert score["high_churn_stability"]["exp6_frozen"]["sample_rounds"][-1] == 100
    stage0["measurements"].pop(1)
    with pytest.raises(ValueError, match="Unpaired Stage-0 revisions"):
        compile_dimensions(stage0, exp5, exp6)
