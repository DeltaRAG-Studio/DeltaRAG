import json

import pytest

from benchmarks.prepare_exp10_lifecycle import REPORT, ROOT, SOURCE, digest, prepare


def test_holdout_inventory():
    manifest = json.loads(SOURCE.read_bytes())
    report = json.loads((REPORT / "audit.json").read_bytes())
    queries = (REPORT / "questions.json").read_bytes()
    assert report["source_sha256"] == digest(SOURCE.read_bytes())
    assert report["query_sha256"] == digest(queries)
    assert len({f["path"] for f in manifest["families"]}) == 8
    assert len({q["id"] for q in json.loads(queries)}) == 96
    assert len(report["changes"]) == 12
    assert report["status"] == "awaiting_independent_review"


@pytest.mark.skipif(not ROOT.exists(), reason="local source archive required")
def test_raw_evidence_and_packets():
    manifest = json.loads(SOURCE.read_bytes())
    questions, audit, files = prepare(manifest, ROOT)
    report = json.loads((REPORT / "audit.json").read_bytes())
    assert audit == report["changes"]
    assert questions == json.loads((REPORT / "questions.json").read_bytes())
    blobs = {v["ref"]: v["blob"] for f in manifest["families"] for v in f["versions"]}
    for change in audit:
        for loc in change["source_lines"]:
            lines = files[blobs[loc["ref"]] + ".md"].decode().splitlines()
            for key in ("releaseCycle", "releaseDate", "eol"):
                assert key + ":" in lines[loc[key] - 1]
    for role in ("A", "B"):
        for name, checksum in report[role].items():
            assert digest((ROOT / role / name).read_bytes()) == checksum
        rows = [json.loads(s) for s in (ROOT / role / "blank.jsonl").read_text().splitlines()]
        assert sorted(r["id"] for r in rows) == sorted(q["id"] for q in questions)
        assert all(r["visible"] is None and r["version"] is None for r in rows)
    manifest["families"][0]["parent_blob"] = "0" * 40
    with pytest.raises(ValueError, match="revision mismatch"):
        prepare(manifest, ROOT)


def test_ai_agreement_is_not_admission():
    from benchmarks.exp10_review import agreement, validate

    loc = {"ref": "v", "section": "s", "lines": [1, 2, 3]}
    item = {
        "visible": True,
        "before": loc,
        "after": loc,
        "version": "v",
        "change_type": "modified",
        "forbidden": {},
    }
    a = {"one": item, "two": dict(item, visible=False)}
    b = {"one": item, "two": dict(item, after=dict(loc, section="other"))}
    assert agreement(a, a)["visibility_kappa"] == 1
    assert agreement(b, b)["visibility_kappa"] is None
    result = agreement(a, b)
    assert result["visibility_kappa"] == 0
    assert result["citation_macro_f1"] == 0.75
    assert not result["formal_evaluation_allowed"]
    with pytest.raises(ValueError, match="missing questions"):
        validate(b"", [{"id": "one"}])
    with pytest.raises(ValueError, match="missing rationale"):
        validate(b'{"id":"one"}', [{"id": "one"}])
