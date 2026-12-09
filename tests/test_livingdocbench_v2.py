import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from livingdocbench_v2 import (
    archive_url,
    classify_amendment,
    edgar_clock,
    pair_filings,
    restated_figure,
    verify_pair,
)

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
V1 = BENCH / "fixtures/livingdocbench-v1-catalog.json"


def test_admin_cover_is_not_admitted_and_a_restatement_is():
    admin = "This Amendment is being filed solely to include Exhibit 23.1, the consent."
    restated = (
        "The audited consolidated financial statements should no longer be relied upon. "
        "The 2024 statements have been restated to correct inventory."
    )
    assert classify_amendment(admin) == "not_admitted"
    assert classify_amendment(f"<p>{restated}</p>") == "financial_restatement"


def test_pair_uses_the_same_report_date_and_keeps_the_later_amendment():
    rows = [
        _row("10-K", "2024-03-01", "2023-12-31", "2024-03-01T21:00:00.000Z", "0000000001-24-000001"),
        _row("10-K/A", "2024-11-08", "2023-12-31", "2024-11-08T17:00:00.000Z", "0000000001-24-000002"),
        _row("10-K/A", "2024-06-01", "2023-12-31", "2024-06-01T17:00:00.000Z", "0000000001-24-000003"),
        _row("10-K/A", "2024-05-01", "2022-12-31", "2024-05-01T17:00:00.000Z", "0000000001-24-000004"),
    ]
    pairs = pair_filings(rows)
    assert len(pairs) == 1
    assert pairs[0]["report_date"] == "2023-12-31"
    assert [row["accessionNumber"] for row in pairs[0]["amendments"]] == [
        "0000000001-24-000003",
        "0000000001-24-000002",
    ]


def test_clock_keeps_the_published_utc_stamp_and_rejects_a_bare_day_as_acceptance():
    clock = edgar_clock("2025-05-20", "2025-05-20T21:19:54.000Z")
    assert clock["clock"] == "edgar_acceptance_utc"
    assert clock["pdf_moddate_used"] is False
    with pytest.raises(ValueError, match="UTC"):
        edgar_clock("2025-05-20", "2025-05-20")


def test_as_restated_column_header_alone_is_not_admitted():
    text = "This Amendment amends and restates certain items. Cost of sales (as restated) decreased."
    assert classify_amendment(text) == "not_admitted"


def test_restated_figure_must_be_new_and_numeric():
    original = "Inventory reserve was $12.4 million at year end."
    amended = "Inventory reserve was $18.1 million after the correction."
    assert restated_figure(original, amended, "$12.4 million", "$18.1 million")
    assert not restated_figure(original, amended, "$12.4 million", "$12.4 million")
    assert not restated_figure(original, amended, "inventory reserve", "$18.1 million")


def test_archive_url_uses_the_unpadded_cik_and_the_compact_accession():
    assert archive_url("0000926282", "0000950170-25-075366", "adtn-20241231.htm") == (
        "https://www.sec.gov/Archives/edgar/data/926282/000095017025075366/adtn-20241231.htm"
    )


def test_verify_pair_checks_hash_clock_and_the_new_figure(tmp_path: Path):
    original = tmp_path / "original.htm"
    amended = tmp_path / "amendment.htm"
    original.write_text("<p>Prepaid expenses 1,729,079 should no longer be relied upon later.</p>")
    amended.write_text(
        "<p>The statements have been restated. Prepaid expenses $ 1,787,994.</p>"
    )
    pair = {
        "fact": {"previous": "1,729,079", "restated": "$ 1,787,994"},
        "original": _filing(original, "2025-03-14", "2025-03-14T12:00:00.000Z"),
        "amendment": _filing(amended, "2025-08-12", "2025-08-12T12:00:00.000Z"),
    }
    assert verify_pair(tmp_path, pair) is None
    pair["fact"]["restated"] = "1,729,079"
    assert verify_pair(tmp_path, pair) == "figure_not_new"


def test_admitted_sec_pairs_match_local_bytes_when_present():
    fixture = BENCH / "fixtures/livingdocbench-v2-sec-admitted-2026-12-09.json"
    catalog = json.loads(fixture.read_text())
    assert catalog["formal_truth"] is False
    assert catalog["blind_review_admission"] is False
    assert len(catalog["pairs"]) == 5
    root = BENCH
    first = root / catalog["pairs"][0]["original"]["path"]
    if not first.is_file():
        pytest.skip("local SEC bytes are not in this checkout")
    errors = {pair["doc_id"]: verify_pair(root, pair) for pair in catalog["pairs"]}
    assert errors == {pair["doc_id"]: None for pair in catalog["pairs"]}


def test_sec_runner_does_not_touch_the_v1_catalog_path():
    source = (BENCH / "run_livingdocbench_v2_sec.py").read_text()
    assert "livingdocbench-v1-catalog.json" not in source


def test_v1_catalog_bytes_stay_unchanged_by_the_helper_module():
    before = V1.read_bytes()
    classify_amendment("restated to correct the $1 balance")
    pair_filings([])
    assert V1.read_bytes() == before
    catalog = json.loads(before)
    assert catalog["benchmark"] == "LivingDocBench v1"


def _filing(path: Path, filing_date: str, acceptance: str) -> dict:
    from livingdocbench_v2 import sha256_file

    return {
        "path": path.name,
        "sha256": sha256_file(path),
        "filing_date": filing_date,
        "acceptance_utc": acceptance,
        "pdf_moddate_used": False,
    }


def _row(form: str, filing: str, report: str, accepted: str, accession: str) -> dict[str, str]:
    return {
        "form": form,
        "filingDate": filing,
        "reportDate": report,
        "acceptanceDateTime": accepted,
        "accessionNumber": accession,
        "primaryDocument": "filing.htm",
    }
