import json

import pytest

from benchmarks.exp10b import GUIDE, MANIFEST, OUT, ROOT, build
from benchmarks.exp10b_review import compare, index, metric
from benchmarks.prepare_exp10_lifecycle import digest, encode


def test_independent_cycles_and_protocol():
    hashes = json.loads((OUT / "freeze.json").read_bytes())
    assert digest(GUIDE.read_bytes()) == hashes["instructions.md"]
    assert digest(MANIFEST.read_bytes()) == hashes["sources.json"]
    qs = json.loads((OUT / "questions.json").read_bytes())
    assert len({(q["path"], q["cycle"]) for q in qs}) == len(qs) == 66
    assert len({q["path"] for q in qs}) == 10
    assert len({q["id"] for q in qs}) == 66
    with pytest.raises(ValueError, match="missing answers"):
        index(b"[]", {q["id"]: q for q in qs})


@pytest.mark.skipif(not ROOT.exists(), reason="local-only sources")
def test_frozen_bytes():
    qs, files = build()
    assert encode(qs) == (OUT / "questions.json").read_bytes()
    assert len(files) == 22


def test_absence_and_exact_citations():
    assert metric([(None, None), (False, False), (True, True)])["kappa"] == 1
    assert metric([(None, None)])["kappa"] is None
    assert metric([(None, False), (True, True)])["matches"] == 1
    s = {"section": 'releases[releaseCycle="1.40"].eol', "ref": "new", "lines": [1, 2, 3]}
    x = {"before": None, "after": s, "change_type": "added", "visible": None, "version": "old"}
    y = dict(x, after=dict(s, section="releases[releaseCycle=1.40].eol"))
    assert compare({"q": x}, {"q": y})["citation_macro_f1"] == 0


def test_ai_only_comparison_covers_frozen_ids():
    report = json.loads((OUT / "agreement.json").read_bytes())
    qs = json.loads((OUT / "questions.json").read_bytes())
    assert sorted(r["id"] for r in report["items"]) == sorted(q["id"] for q in qs)
    assert report["change_type"]["n"] == report["visible"]["n"] == len(qs)
    assert report["citation_macro_f1"] == sum(r["citation_f1"] for r in report["items"]) / len(qs)


@pytest.mark.skipif(not (ROOT / "locked/decisions.json").exists(), reason="local AI trial")
def test_shared_commits_resolve_to_distinct_documents():
    from benchmarks.exp10b_review import check, index

    qs, files = build()
    data = (ROOT / "locked/decisions.json").read_bytes()
    assert digest(data) == json.loads((OUT / "result.json").read_bytes())["sha256"]["decisions"]
    rows = index(data, {q["id"]: q for q in qs})
    check(rows, files)
    rows["482951a0543d9b77"]["after"] = None
    with pytest.raises(ValueError, match="disagrees"):
        check(rows, files)
