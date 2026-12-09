"""SEC restatement clock, look-ahead isolation, and catalog isolation."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"
sys.path.insert(0, str(BENCH))

from livingdocbench_sec_restatement import (
    acceptance,
    filing_paragraphs,
    probe_versions,
    report_day,
    run_arm,
)

from deltarag.models import ChunkRecord

CATALOG = (BENCH / "fixtures/livingdocbench-v1-catalog.json").read_bytes()


def test_runner_does_not_name_the_v1_catalog():
    text = (BENCH / "run_livingdocbench_sec_restatement.py").read_text()
    module = (BENCH / "livingdocbench_sec_restatement.py").read_text()
    assert "livingdocbench-v1-catalog" not in text
    assert "livingdocbench-v1-catalog" not in module
    assert "exp5-livingdoc-queries" not in text
    assert CATALOG == (BENCH / "fixtures/livingdocbench-v1-catalog.json").read_bytes()


def test_paragraphs_keep_a_table_row_together():
    raw = "<table><tr><td>Operating revenues</td><td>$</td><td>10,915</td></tr></table>"
    text = filing_paragraphs(raw)
    assert "Operating revenues $ 10,915" in text


def test_probe_hides_the_amendment_until_its_acceptance():
    valid = report_day("2024-12-31")
    first = acceptance("2025-03-14T00:07:44.000Z")
    second = acceptance("2025-08-12T00:08:31.000Z")

    def chunk(version: int, text: str, tx_from: datetime, tx_to: datetime | None) -> ChunkRecord:
        return ChunkRecord(
            chunk_id=f"c-{version}-{text[:8]}",
            collection_id="col",
            lineage_id="lin",
            anchor_id="a",
            version=version,
            modality="text",
            exact_hash=f"h-{version}-{text}",
            text_content=text,
            valid_from=valid,
            tx_from=tx_from,
            tx_to=tx_to,
        )

    old = chunk(1, "Prepaid 1,729,079", first, second)
    new = chunk(2, "Prepaid $ 1,787,994", second, None)
    probed = probe_versions(
        [old, new],
        {old.exact_hash},
        {new.exact_hash},
        {"previous": "1,729,079", "restated": "$ 1,787,994"},
        valid, first, second,
    )
    assert probed["look_ahead"]["previous_visible"] is True
    assert probed["look_ahead"]["restated_visible"] is False
    assert probed["current"]["restated_visible"] is True
    assert probed["current"]["superseded_v1_hashes_visible"] == 0


async def test_frozen_acceptance_is_the_commit_clock(tmp_path):
    original = "<p>Prepaid expenses were 1,729,079.</p>"
    amended = "<p>Prepaid expenses were $ 1,787,994.</p>"
    pair = {
        "doc_id": "synthetic-restatement",
        "registrant": "Synthetic Registrant",
        "report_date": "2024-12-31",
        "fact": {"previous": "1,729,079", "restated": "$ 1,787,994"},
        "original": {"acceptance_utc": "2025-03-14T00:07:44.000Z"},
        "amendment": {"acceptance_utc": "2025-08-12T00:08:31.000Z"},
    }
    result = await run_arm(
        tmp_path / "arm", "incremental", [pair],
        {"synthetic-restatement": {
            "original": filing_paragraphs(original),
            "amendment": filing_paragraphs(amended),
        }},
    )
    row = result["pairs"][0]
    assert row["clock_matches_acceptance"] == {"original": True, "amendment": True}
    assert row["look_ahead"]["restated_visible"] is False
    assert row["look_ahead"]["previous_visible"] is True
    assert row["current"]["restated_visible"] is True
    assert row["current"]["superseded_v1_hashes_visible"] == 0
    assert row["v1"]["llm_tokens_used"] == 0
    assert row["v2"]["llm_tokens_used"] == 0
    assert row["committed_at"]["original"].startswith("2025-03-14T00:07:44")
    assert row["valid_from"].startswith("2024-12-31T00:00:00")
    assert datetime.now(UTC).year >= 2026
