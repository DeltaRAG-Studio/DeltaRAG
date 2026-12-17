"""Three-state benchmark contracts, not production acceptance criteria."""

import hashlib
import json
from shutil import copytree

import pytest

from benchmarks.prepare_dr_dep_02e import candidate, frozen
from benchmarks.run_dr_dep_02e import (
    EVIDENCE,
    decide,
    replay,
    report,
    score,
    unique,
)

needs_archive = pytest.mark.skipif(not EVIDENCE.exists(), reason="Evidence excluded from sdist")
REQ = {"doc": "2026/1/EU", "clause": "9", "slot": "e", "at": "-", "cue": "use"}
PAIR = {"doc": "2026/1/EU", "field": "changed", "body": "changed", "dates": [None, None]}


@needs_archive
def test_panel_regression_and_budget():
    for name, digest in [
        ("inputs.jsonl", "49baac6b8e9296417af0ebd1c3bdd8f21aa96a15a28af1cfb5e224832d0fa5c4"),
        ("references.tsv", "02216a6f4ef44d16160ab4e1054194283556208778aaca6be9912b1ca56ff4c8"),
    ]:
        blob = (EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(blob).hexdigest() == digest
    panels = report()["panels"]
    c, d = panels["02C"], panels["02D"]
    assert c["Binding"]["tasks"] == 70 and d["Binding"]["tasks"] == 37
    assert c["Binding"]["queued"] == 12 and c["Tri"]["queued"] == 16
    assert c["Tri+Watch"]["queued"] == 20
    assert all(s["counts"]["TP"] == 13 and s["counts"]["FP"] == 0 for s in c.values())
    expected = {
        "I4": (14, 0, 6, 32),
        "Binding": (6, 0, 0, 7),
        "Tri": (6, 8, 0, 24),
        "Tri+ID": (8, 6, 0, 20),
        "Tri+Evidence": (12, 2, 0, 20),
        "Tri+Watch": (12, 4, 0, 23),
    }
    for arm, values in expected.items():
        s = d[arm]
        t = s["counts"]
        assert (t["TP"], t["review_positive"], t["FP"], s["queued"]) == values
        assert t["TP"] + t["review_positive"] + t["missed"] == t["changed"] == 16
        assert t["equivalent"] == 8 and t["unknown"] == 2
    assert d["Tri"]["automatic_recall"] == 6 / 16
    assert d["Tri"]["reachable_ceiling"] == 14 / 16
    assert d["Tri"]["tasks_per_auto_gain"] is None
    assert d["Tri+Evidence"]["tasks_per_auto_gain"] == 13 / 6
    assert set(d["Tri+Evidence"]["diverted"]) == {"d15", "d37"}
    assert d["Tri+Evidence"]["counts"]["negative_verified"] == 8
    assert d["Tri+Watch"]["counts"]["negative_queued"] == 1


@needs_archive
def test_join_only_after_decisions_and_never_discard_an_unpaired_case(tmp_path):
    root = copytree(EVIDENCE, tmp_path / "archive")
    original = replay(root)
    path = root / "references.tsv"
    text = path.read_text()
    path.write_text(text.replace("changed", "equivalent"))
    altered = replay(root)
    assert [r["label"] for r in original] != [r["label"] for r in altered]
    assert [r["actions"] for r in original] == [r["actions"] for r in altered]
    path.write_text("\n".join(text.splitlines()[:-1]))
    with pytest.raises(ValueError, match="unpaired"):
        replay(root)


def test_three_states_and_field_watch():
    assert decide("Tri", REQ, PAIR)[0] == "alert"
    assert decide("Tri", REQ, PAIR | {"doc": "2026/2/EU"})[0] == "exclude"
    assert decide("Tri", REQ, PAIR | {"doc": "unknown"})[0] == "review"
    assert decide("Tri", REQ | {"cue": "contract"}, PAIR)[0] == "review"
    assert decide("Tri", REQ | {"cue": "absent"}, PAIR)[0] == "miss"
    assert decide("Tri", REQ, PAIR | {"field": "missing"})[0] == "review"
    assert decide("Tri", REQ, PAIR | {"field": "same"})[0] == "clear"
    assert decide("Tri+Watch", REQ, PAIR | {"field": "same"})[0] == "review"
    assert decide("Tri+Watch", REQ, PAIR | {"field": "same", "body": "same"})[0] == "clear"


def test_identity_repair_requires_a_unique_consistent_reference():
    req = REQ | {"doc": "Local source"}
    ref = "Use point (e) of Article 9 of Directive (EU) 2026/1/EU."
    assert decide("Tri", req, PAIR, ref)[0] == "review"
    assert decide("Tri+ID", req, PAIR, ref)[0] == "alert"
    assert decide("Tri+ID", req, PAIR | {"doc": "2026/2/EU"}, ref)[0] == "exclude"
    for invalid in [
        ref.replace("(e)", "(b)"),
        ref.replace("9", "10"),
        ref + ref,
        "Do not use point (e) of Article 9 of Directive No. 2026/1/EU.",
        ref + " Also see Directive 2026/2/EU.",
    ]:
        assert decide("Tri+ID", req, PAIR, invalid)[0] == "review"
    assert decide("Tri+ID", REQ | {"doc": "2026/3/EU"}, PAIR, ref)[0] == "review"


def test_explicit_use_is_not_permission_to_override_a_lock_or_negation():
    req = REQ | {"doc": "sba", "slot": "schedule", "cue": "mention"}
    p = PAIR | {"doc": "sba"}
    sentence = "Use the current SBA size standard."
    assert decide("Tri+Evidence", req, p, sentence)[0] == "alert"
    assert decide("Tri+Evidence", req | {"cue": "contract"}, p, sentence)[0] == "review"
    assert decide("Tri+Evidence", req, p, "Never " + sentence)[0] == "review"
    cn = REQ | {"doc": "labour", "slot": "paid_days", "cue": "literal"}
    for text in ("月计薪天数不以国家折算通知为准。", "月计薪天数由单位自行决定。"):
        assert decide("Tri+Evidence", cn, PAIR | {"doc": "labour"}, text)[0] == "review"


def test_pinning_needs_a_valid_half_open_window():
    req = REQ | {"at": "2026-03-01"}
    p = PAIR | {"dates": ["2026-03-01", "2026-04-01"]}
    assert decide("Tri", req, p) == ("exclude", "pinned")
    for at in ("2026-04-01", "2026-01-31", "bad"):
        assert decide("Tri", req | {"at": at}, p)[0] == "review"
    assert decide("Tri", req, PAIR)[0] == "review"
    assert decide("Tri", REQ, p | {"dates": list(reversed(p["dates"]))})[0] == "review"


def test_correct_source_only_and_deduplicated_queue():
    def row(actions, label="changed"):
        votes = [(a, "example") for a in actions]
        return {
            "pool": "test",
            "task": "t",
            "target": 0,
            "id": "x",
            "label": label,
            "actions": {"Tri": votes, "Binding": [("exclude", "cue")]},
        }

    s = score([row(["review", "alert"]), row(["clear", "review"], "equivalent")], "Tri")
    assert s["tasks"] == s["queued"] == 1 and s["review_only"] == 0
    assert s["automatic_recall"] == 0 and s["reachable_ceiling"] == 1
    assert s["counts"]["wrong_source_alert"] == 1 and s["counts"]["review_candidates"] == 2
    assert s["counts"]["negative_verified"] == 0
    assert score([row(["alert"], "unknown")], "Tri")["fpr"] is None


def test_import_rejects_drift_and_mixed_sources(tmp_path):
    file = tmp_path / "windows.json"
    file.write_text(json.dumps({}))
    with pytest.raises(ValueError, match="unexpected"):
        frozen(file)
    with pytest.raises(ValueError, match="source changed"):
        candidate(REQ, [{"doc": "a"}, {"doc": "b"}])
    with pytest.raises(ValueError, match="duplicate"):
        unique([{"id": "1"}] * 2)
