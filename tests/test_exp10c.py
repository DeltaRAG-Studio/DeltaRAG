import json

import pytest

from benchmarks.exp10c import GUIDE, OUT, ROOT, SOURCE, build
from benchmarks.exp10c_review import dated, read, verify_decision
from benchmarks.prepare_exp10_lifecycle import digest


def test_protocol_and_family_partition():
    frozen = json.loads((OUT / "freeze.json").read_bytes())
    assert frozen["instructions.md"] == digest(GUIDE.read_bytes())
    assert frozen["sources.json"] == digest(SOURCE.read_bytes())
    qs = json.loads((OUT / "questions.json").read_bytes())
    assert len({q["id"] for q in qs}) == len(qs) == 21
    agreement = json.loads((OUT / "agreement.json").read_bytes())
    assert not agreement["formal_evaluation_allowed"]
    assert sorted(i["id"] for i in agreement["items"]) == sorted(q["id"] for q in qs)


def test_resolution_is_not_effective():
    lines = ["Resolution: `21-Sep-2025 <https://example.org>`__"]
    pattern = "This PEP has been withdrawn as of "
    assert dated(lines, pattern) == (None, None)
    lines.append(pattern + "22-Sep-2025.")
    assert dated(lines, pattern) == ("2025-09-22", 2)


@pytest.mark.skipif(not (ROOT / "locked/decisions.json").exists(), reason="local AI decisions")
def test_structural_sources():
    qs, files = build()
    decisions = read((ROOT / "locked/decisions.json").read_bytes(), qs)
    for f in json.loads(SOURCE.read_bytes())["families"]:
        key = next(k for k, q in qs.items() if q["path"] == f["path"])
        row = decisions[key]
        verify_decision(row, f, files)
        if key == "pep-0763":
            with pytest.raises(ValueError, match="unsupported date"):
                verify_decision(dict(row, effective=row["resolution"]), f, files)
        if key == "pep-0743":
            with pytest.raises(ValueError, match="locator mismatch"):
                verify_decision(dict(row, before=dict(row["before"], line=57)), f, files)
