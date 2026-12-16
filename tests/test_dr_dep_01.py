"""Contract checks for the paired evidence, not production quality targets."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_storage_contract

from benchmarks.run_dr_dep_01 import Case, cases, inspect_hits, measure, summarize

storage_service = test_storage_contract.service
EVIDENCE = Path(__file__).resolve().parents[1] / "benchmarks/evidence/dr-dep-01/pairs.jsonl"


def rows():
    return [json.loads(line) for line in EVIDENCE.read_text().splitlines()]


def test_distinct_pairs_and_denominators():
    assert len({(c.source(), c.target(1)[0], c.target(2)[0]) for c in cases()}) == 120
    stats = summarize(rows())
    assert [stats[key] for key in ("00", "01", "10", "11")] == [30] * 4
    for arm in ("Q1", "Q2"):
        assert stats[f"{arm}.located"] + stats[f"{arm}.failed"] == 360
    for arm in ("I0", "I2"):
        assert sum(stats[f"{arm}.{k}"] for k in ("TP", "FP", "FN", "TN", "abstain")) == 120


def test_reject_duplicate_wrong_clock_and_silent_empty():
    data = rows()
    with pytest.raises(ValueError, match="Duplicate"):
        summarize(data[:-1] + data[:1])
    data[0]["Q1"][1] = data[0]["Q1"][2]
    with pytest.raises(ValueError, match="snapshot"):
        summarize(data)
    data[0]["Q1"][1] = "empty"
    with pytest.raises(ValueError, match="Unresolved"):
        summarize(data)
    data[0]["I0"] = data[0]["I2"] = "abstain"
    stats = summarize(data)
    assert stats["Q1.failed"] == stats["I2.abstain"] == 1


def test_wrong_lineage_and_wrong_visible_edition_are_not_evidence():
    case = Case("zh", False, True, "retention", "definition")
    source = SimpleNamespace(
        lineage_id="a", version=1, chunk_id="first", text_content=case.source().split("\n\n")[1]
    )
    first = SimpleNamespace(chunk=source)
    target = SimpleNamespace(lineage_id="b")
    clause = SimpleNamespace(
        lineage_id="decoy",
        version=1,
        chunk_id="clause",
        text_content=case.target(1)[2],
        section_path=case.target(1)[1],
    )
    second = SimpleNamespace(chunk=clause, hop_index=2, expanded_from_chunk_id="first")
    old = SimpleNamespace(lineage_id="b", chunk_id="marker", version=1, text_content="版次1。")
    facts = [clause, old]
    assert inspect_hits(case, [first], source, target, 2, facts) == "empty"
    assert inspect_hits(case, [first, second], source, target, 2, facts) == "wrong_target"
    clause.lineage_id = "b"
    assert inspect_hits(case, [first, second], source, target, 2, facts) == "wrong_snapshot"


SAMPLE = [
    Case("zh", False, True, "retention", "definition"),
    Case("en", True, False, "role", "direct"),
    Case("zh", False, False, "threshold", "sibling"),
    Case("en", True, True, "threshold", "definition_sibling"),
]


@pytest.mark.parametrize(
    "case", cases() if os.getenv("DR_DEP_01_FULL") == "1" else SAMPLE, ids=lambda c: c.key
)
async def test_snapshot_replay(storage_service, case):
    expected = next(r for r in rows() if r["id"] == case.key)
    assert await measure(storage_service, case) == expected
