import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

from lightrag_livingdoc import NOT_APPLICABLE, contains_anchor, phase_delta, verified_pairs


def test_only_verified_local_pairs_are_selected():
    catalog = json.loads((ROOT / "benchmarks/fixtures/livingdocbench-v1-catalog.json").read_text())
    docs = verified_pairs(catalog)
    assert [doc["doc_id"] for doc in docs] == [
        "fips203", "fips204", "fips205", "rag-survey", "colpali",
    ]
    assert sum(rev["pages"] for doc in docs for rev in doc["versions"]) == 441


def test_ghost_anchor_ignores_case_and_spacing_and_pit_is_unscored():
    assert contains_anchor("Provided  solely\nfor historical purposes.", "provided solely for historical purposes")
    assert not contains_anchor("the operative issue allows equivalent steps", "provided solely for historical purposes")
    assert set(NOT_APPLICABLE) == {"bitemporal_pit", "cross_version_diff"}


def test_phase_delta_is_the_increment_between_snapshots():
    before = {"call_count": 2, "prompt_tokens": 10, "completion_tokens": 4, "cny": 0.2}
    after = {"call_count": 5, "prompt_tokens": 30, "completion_tokens": 9, "cny": 0.55}
    assert phase_delta(before, after, 1.236) == {
        "calls": 3, "prompt_tokens": 20, "completion_tokens": 5, "cny": 0.35, "wall_seconds": 1.236,
    }


def test_runner_keeps_the_frozen_files_read_only():
    source = (ROOT / "benchmarks/run_lightrag_livingdoc.py").read_text()
    assert "rc-" not in source
    assert "developer.amd.com" not in source
    assert "catalog.write" not in source
    assert "QUERIES.write" not in source
