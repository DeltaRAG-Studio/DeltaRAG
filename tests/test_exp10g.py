import json
from types import SimpleNamespace

import pytest

from benchmarks.exp10g_score import OUT, paired
from benchmarks.exp10h_score import evaluate


def test_router_rejects_duplicates_and_partial_cycle(monkeypatch):
    monkeypatch.syspath_prepend(str(OUT.parents[1]))
    from benchmarks.run_exp10g import route

    c = SimpleNamespace(
        section_path="Cycle 3+", text_content='Record: ["3+", "2018-01-01", "2019-01-01"]'
    )
    assert route("Cycle 3+ Record", [], ["Cycle 3+"], [c]) == ("rescue", c)
    for query in ("Cycle 3 Record", "3+", "Is Cycle 3+ supported?"):
        assert route(query, [], ["Cycle 3+"], [c]) == ("rerank", None)
    assert route("Cycle 3+ Record", [], ["Cycle 3+"] * 2, [c]) == ("rerank", None)
    assert route("Cycle 3+ Record", [], ["Cycle 3+"], [c, c]) == ("rerank", None)


def test_rebuild_evidence():
    reports = json.loads((OUT / "repeats.json").read_bytes())
    assert len(reports) == 6
    for rep in reports:
        path = OUT / ("{}-{}.json".format(rep["provider"], rep["repeat"]))
        arms = json.loads(path.read_bytes())
        assert paired(arms["tree"], arms["plain"]) == rep["tree_delta"]
        assert len({r["id"] for r in arms["adaptive"]}) == 162
        metrics = rep["metrics"]["adaptive"]
        assert metrics["top1"] == [143, 143]
        assert metrics["future"] == [0, 79]
        assert metrics["stale"] == [0, 60]
        assert metrics["wrong_version_any"] == [0, 162]
        assert metrics["missing_clean"] == [19, 19]


def test_targeted_removal_requires_precise_before_line():
    q = {"case": {"path": "sample"}}
    g = {"case": {"kind": "removed", "before": {"line": 3}, "after": None}}
    r = {"id": "case", "kind": "removed", "before_line": 2, "after_line": None}
    assert not evaluate(q, g, [r])[0]["strict_hit"]
    with pytest.raises(ValueError, match="coverage"):
        evaluate(q, g, [r, r])


def test_structural_frozen_predictions():
    from benchmarks.exp10h_score import OUT as structure
    from benchmarks.prepare_exp10_lifecycle import digest

    result = json.loads((structure / "result.json").read_bytes())
    assert digest((structure / "predictions.json").read_bytes()) == result["prediction_sha256"]
    rows = json.loads((structure / "items.json").read_bytes())
    assert len({r["id"] for r in rows}) == result["n"] == 21
    assert sum(r["expected"] == r["actual"] for r in rows) == result["strict_hits"]


def test_stable_heading_is_not_a_move():
    from benchmarks.run_exp10h import compare

    assert compare(["Alpha", "====="], ["preface", "", "Alpha", "====="], 1) == ("unchanged", 3)
