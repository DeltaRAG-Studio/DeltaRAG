"""Contracts for a frozen AI development panel; not production acceptance tests."""

import hashlib
import json
from pathlib import Path

import pytest

from benchmarks.prepare_dr_dep_02f import read_sources, source_id, span, verify
from benchmarks.run_dr_dep_02f import (
    EVIDENCE,
    agreement,
    decide,
    index,
    read_table,
    reference,
    replay,
    report,
    score,
    validate,
    write_audit,
)

needs_archive = pytest.mark.skipif(not EVIDENCE.exists(), reason="Evidence excluded from sdist")
CONSENSUS = {
    "old56": "D1S",
    "old61": "D1S",
    "pair56": "D1CS",
    "pair61": "D1CS",
    "independent62": "D1EN",
    "decision62": ".",
}


def test_only_adjudicate_disagreements_in_either_phase():
    assert reference(CONSENSUS, 1) == "D1CS"
    with pytest.raises(ValueError, match="unsolicited"):
        reference(dict(CONSENSUS, decision62="D1EN"), 1)
    for change in ({"old56": "P-L"}, {"pair61": "D1CN"}, {"pair61": "D1ES"}):
        case = {**CONSENSUS, **change}
        with pytest.raises(ValueError, match="missing"):
            reference(case, 1)
        assert reference(dict(case, decision62="U-??"), 1) == "U-??"
    for invalid in ["D2CN", "D0ES", "X-ES", "U--N", "D1CSN", "D1C-"]:
        with pytest.raises(ValueError):
            reference(dict(CONSENSUS, independent62=invalid), 1)


def synthetic(code, *actions, anchor="p"):
    row = {"event": "event", "anchor": anchor}
    trace = {"window": {"Tri": [(action, "reason") for action in actions]}}
    return row, code, trace


def test_correct_source_not_best_available_source():
    data = [
        synthetic("D2CN", "alert", "clear"),
        synthetic("D1CN", "review", "alert"),
        synthetic("D1EN", "clear", "alert"),
        synthetic("D2EN", "review", "clear"),
        synthetic("D1EN", "clear", "exclude"),
    ]
    s = score(data, "window", "Tri")
    assert (s["tp"], s["fn"], s["positive_review"], s["uncovered"]) == (0, 2, 1, 1)
    assert s["ceiling"] == 0.5
    assert s["wrong_source_alerts"] == 3
    assert s["fp"] == 1 and s["fpr"] == pytest.approx(1 / 3, abs=1e-6)
    assert s["verified_clean"] == 1
    assert s["jobs"] == {"n": 1, "alert": 1, "review_only": 0, "both": 1, "sent": 1}


def test_non_scored_rows_still_cost_work():
    data = [
        synthetic("D1?N", "review"),
        synthetic("U-??", "review"),
        synthetic("X--N", "alert", anchor="q"),
        synthetic("P--L", "alert", anchor="q"),
    ]
    s = score(data, "window", "Tri")
    assert s["recall"] is s["ceiling"] is s["fpr"] is None
    assert s["tp"] == s["fp"] == s["fn"] == 0
    assert s["jobs"]["sent"] == 2 and s["jobs"]["review_only"] == 1
    assert s["non_scored"]["pinned"]["alerts"] == 1
    assert s["non_scored"]["unknown"]["reviews"] == 2
    assert s["non_scored"]["outside"]["alerts"] == 1
    assert agreement([("X", "X")])["kappa"] is None
    assert agreement([("X", "Y"), ("Y", "X")])["kappa"] == -1


def test_absence_missing_field_and_pinned_dates_are_distinct():
    req = {"doc": "US", "clause": "1", "slot": "a", "cue": "absent", "at": "-"}
    c = {"doc": "US", "body": "changed", "field": "missing", "dates": [None, None]}
    assert decide("Tri", req, c) == ("miss", "not-discovered")
    req["cue"] = "use"
    assert decide("Tri", req, c) == ("review", "missing-field")
    req["at"] = "2023-05-01"
    assert decide("Tri", req, c)[1] == "missing-clock"
    c["dates"] = ["2023-05-01", "2023-05-02"]
    assert decide("Tri", req, c) == ("exclude", "pinned")
    c["dates"].reverse()
    assert decide("Tri", req, c) == ("review", "invalid-order")


def test_evidence_checks_fail_closed(tmp_path):
    assert source_id("17 CFR 230.501 and 17 CFR 230.502") == "17 CFR 230"
    assert source_id("17 CFR 230.501 and 17 CFR 240.1") == "-"
    assert source_id("Directive (EU) 2018/2001") == "Directive (EU) 2018/2001"
    assert source_id("no identified source") == "-"
    assert span("one two three", [[0, 3], [8, 13]]) == "one\nthree"
    for bad in [[[0, 4], [3, 5]], [[-1, 1]], [[1, 9]], []]:
        with pytest.raises(ValueError):
            span("abcde", bad)
    path = tmp_path / "x.xml"
    path.write_bytes(b"<root/>")
    with pytest.raises(ValueError, match="source bytes"):
        read_sources(tmp_path, [{"file": path.name, "sha256": "wrong"}])
    with pytest.raises(ValueError, match="wrong frozen code"):
        verify(tmp_path, path, path)
    with pytest.raises(ValueError, match="duplicate"):
        index([{"id": "u"}, {"id": "u"}])
    with pytest.raises(ValueError, match="unpaired"):
        report({"u": {}}, {}, {})


def test_verbatim_frozen_policy():
    code = (Path(__file__).resolve().parents[1] / "benchmarks/run_dr_dep_02f.py").read_text()
    policy = code[code.index("ARMS = ") : code.index("def document(")]
    assert (
        hashlib.sha256(policy.encode()).hexdigest()
        == "6cc164eca585e9d79748432e558516cc253871112c3e45a2f0b2176c01873172"
    )


@needs_archive
def test_snapshot_order_mismatch_and_cross_source_slots():
    rows = index(json.loads(line) for line in (EVIDENCE / "inputs.jsonl").read_text().splitlines())
    files = {r["file"] for r in read_table(EVIDENCE / "sources.tsv")}
    validate(rows, files)
    rows["f01"]["sources"][0]["pair"].reverse()
    with pytest.raises(ValueError, match="reversed"):
        validate(rows, files)
    rows["f01"]["sources"][0]["pair"].reverse()
    dual = next(row for row in rows.values() if len(row["sources"]) == 2)
    source = dual["sources"][0]
    source["pair"].reverse()
    with pytest.raises(ValueError, match="future snapshot"):
        validate(rows, files)
    source["pair"].reverse()
    original = source["doc"]
    source["doc"] = "2000/99/EU"
    with pytest.raises(ValueError, match="CELEX does not match"):
        validate(rows, files)
    source["doc"] = original
    dual["sources"][0]["slot"] = "unrelated"
    with pytest.raises(ValueError, match="unaligned"):
        validate(rows, files)


@needs_archive
def test_frozen_panel_results_and_no_pooling():
    for name, expected in [
        ("inputs.jsonl", "32157c8232d41db5a202ac4b3c3733ff286556d854a688b3bbbc97aec7050884"),
        ("sources.tsv", "b3977d60ab60c8128874cf32253e29687f6b2ab68aac96b78b0d6bd7b53c3534"),
        ("votes.tsv", "d5b9da03e8dd602b35948733111e23c07e9fbcd9cc204185f597448feb312b64"),
    ]:
        data = (EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(data).hexdigest() == expected
    result = replay()
    paired, probe = (result["panels"][k] for k in ("paired", "probe"))
    assert (paired["n"], probe["n"], result["pairs"]) == (77, 16, 119)
    assert result["agreement"]["adjudicated"] == 33
    assert result["agreement"]["pair"]["relation_source_impact"] == {
        "n": 93,
        "agree": 74,
        "kappa": 0.7224,
    }
    assert paired["counts"] == {
        "changed": 31,
        "equal": 37,
        "pinned": 8,
        "unknown": 1,
        "two_sources_scored": 17,
    }
    assert paired["native_cues"] == {"absent": 59, "use": 18}
    assert all(
        arm["tp"] == arm["verified_clean"] == 0
        for p in (paired, probe)
        for arm in p["tracks"]["native"].values()
    )
    w = paired["tracks"]["window"]
    for arm, values in {
        "I4": (31, 0, 17, 38),
        "Binding": (22, 0, 9, 22),
        "Tri": (22, 9, 9, 47),
        "Tri+ID": (18, 13, 9, 47),
        "Tri+Evidence": (18, 13, 9, 47),
        "Tri+Watch": (18, 13, 9, 57),
    }.items():
        m = w[arm]
        assert (m["tp"], m["positive_review"], m["fp"], m["jobs"]["sent"]) == values
    assert all(x["jobs"]["n"] == 57 for x in w.values())
    assert w["Tri+Evidence"]["jobs"]["review_only"] == 30
    assert probe["tracks"]["window"]["Tri+Evidence"]["non_scored"]["outside"]["alerts"] == 1
    assert len(paired["leave_one_out"]) == 8
    assert paired["unanimous"]["n"] == 47


@needs_archive
def test_same_number_collision_and_scope_ablation():
    p = replay()["panels"]["paired"]
    hard = p["slices"]["changed_decoy"]
    assert hard["ids"] == ["f56", "f57", "f60", "f61"]
    w = hard["tracks"]["window"]
    assert w["I4"]["wrong_source_alerts"] == 4
    assert w["Binding"]["verified_clean"] == 4
    assert w["Tri+Evidence"]["fp"] == w["Tri+Evidence"]["verified_clean"] == 0
    assert w["Tri+Evidence"]["wrong_source_reviews"] == 4
    assert p["contract_roles"] == {"L": 6, "S": 13}
    contract = p["slices"]["contract"]["tracks"]
    assert contract["window"]["Tri+Evidence"]["positive_review"] == 9
    unmarked = contract["no_marker"]["Tri+Evidence"]
    assert (unmarked["tp"], unmarked["fp"], unmarked["non_scored"]["pinned"]["alerts"]) == (6, 4, 6)
    qty = p["slices"]["same_quantity"]["tracks"]
    assert qty["window"]["Tri+Evidence"]["tp"] == 11
    assert qty["quantity"]["Tri+Evidence"]["uncovered"] == 11


@needs_archive
def test_audit_preserves_both_candidates_and_reasons(tmp_path):
    output = tmp_path / "audit.tsv"
    write_audit(replay(), output)
    data = read_table(output)
    assert len(data) == len({(r["case"], r["source"]) for r in data}) == 119
    assert len({r["case"] for r in data if r["adjudicated"] == "1"}) == 33
    assert {r["panel"] for r in data} == {"paired", "probe"}
    pair = [r for r in data if r["case"] == "f49"]
    assert len(pair) == 2
    assert pair[0]["Tri"] == "alert:identity"
    assert pair[0]["Tri+Evidence"] == "review:ambiguous-source"
    assert pair[1]["Tri"] == "review:unverified-source"
    assert {r["native:Tri+Evidence"].split(":")[0] for r in data} == {"miss", "review"}
