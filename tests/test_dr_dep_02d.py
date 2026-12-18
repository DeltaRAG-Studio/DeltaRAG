"""Checks for the paired AI development audit, not engine acceptance thresholds."""

import hashlib
import inspect
import json
from shutil import copytree

import pytest

from benchmarks.prepare_dr_dep_02d import project
from benchmarks.run_dr_dep_02d import (
    ARMS,
    EVIDENCE,
    adjudicate,
    compare,
    index,
    predict,
    replay,
    report,
    same_number_decoy,
)

needs_archive = pytest.mark.skipif(not EVIDENCE.exists(), reason="Evidence excluded from sdist")


def test_uses_frozen_decision_not_a_retuned_variant(tmp_path):
    actual = hashlib.sha256(inspect.getsource(predict).encode()).hexdigest()
    assert actual == "25485be1ce603277b0ba23589684adb6a90436f9b81617d8392c3251ce4876c8"
    fake = tmp_path / "adapter.py"
    fake.write_text("raise AssertionError('must not execute')")
    with pytest.raises(ValueError, match="unexpected"):
        list(project([], fake))


@needs_archive
def test_paired_results_and_attribution():
    for filename, sha in [
        ("features.jsonl", "b64bdd8826334b4a2f3e2ab08bf35237edc466b44970c6c7eec577f7c246b2fe"),
        ("votes.tsv", "9a6d41a400755bd8edda6bca626c6c65b52ca8d3206bf3a64ad0b42e2bdcd1cf"),
    ]:
        content = (EVIDENCE / filename).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(content).hexdigest() == sha
    r = report()
    assert r["units"] == 37 and r["agreement"] == {"old": 36, "pair": 34}
    assert r["arbitrated"] == 3
    assert sum(len(row["actions"]["I4"]) for row in r["trace"]) == 49
    for arm, tp, fp, decoy in zip(ARMS, (16, 14, 6), (7, 6, 0), (6, 6, 0), strict=True):
        s = r["scores"][arm]
        assert (s["TP"], s["FN"], s["FP"], s["N"]) == (tp, 16 - tp, fp, 8)
        assert (s["same_number_FP"], s["same_number_N"]) == (decoy, 6)
        assert (s["wrong_doc_only_alerts"], s["wrong_doc_only"]) == (decoy, 6)
        assert (s["unknown"], s["outside"], s["pinned"]) == (2, 8, 3)
    assert r["misses"]["field_clear"] == ["d01", "d28"]
    assert r["misses"]["binding_exclude"] == [
        "d07",
        "d09",
        "d10",
        "d13",
        "d15",
        "d18",
        "d27",
        "d37",
    ]
    assert r["extra_misses"] == 8 and r["extra_miss_fraction_of_i4_hits"] == 8 / 14
    assert r["scores"]["I4-Binding"]["same_number_clear"] == 4
    assert r["scores"]["I4-Binding"]["negative_not_cleared"] == 2
    assert r["by_origin"]["archived-A"]["extra_misses"] == 0
    assert min(v["extra_misses"] for v in r["without_block"].values()) == 5
    assert r["diagnostics"]["no_cue"]["TP"] == 12
    assert r["diagnostics"]["no_doc"]["TP"] == 8
    assert r["diagnostics"]["no_doc"]["same_number_FP"] == 6


@needs_archive
def test_vote_changes_do_not_rewrite_actions_and_candidate_order_is_paired(tmp_path):
    root = copytree(EVIDENCE, tmp_path / "inputs")
    original, _ = replay(root)
    features = root / "features.jsonl"
    rows = [json.loads(line) for line in features.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        row["pairs"].reverse()
    features.write_text("".join(json.dumps(r) + "\n" for r in rows))
    # For two-source questions, transpose every panelist's selected index too.
    two = {r["id"] for r in rows if len(r["pairs"]) == 2}
    votes = root / "votes.tsv"
    lines = votes.read_text().splitlines()
    votes.write_text(
        "\n".join(
            line[:4] + line[4:].translate(str.maketrans("12", "21")) if line[:3] in two else line
            for line in lines
        )
        + "\n"
    )
    rotated, _ = replay(root)
    assert compare(rotated) == compare(original)
    votes.write_text(
        "".join(
            line.replace("D1C", "D1E") if line.startswith("d01\t") else line
            for line in votes.read_text().splitlines(keepends=True)
        )
    )
    altered, _ = replay(root)
    assert [r["label"] for r in rotated] != [r["label"] for r in altered]
    assert [r["actions"] for r in rotated] == [r["actions"] for r in altered]
    votes.write_text("\n".join(lines[:-1]))
    with pytest.raises(ValueError, match="unpaired"):
        replay(root)


def test_no_unrequested_tiebreak_or_unresolved_as_negative():
    row = {
        "old56": "D1",
        "old61": "D1",
        "pair56": "D1E",
        "pair61": "D1E",
        "independent62": "D1C",
        "decision62": ".",
    }
    assert adjudicate(row, 1) == "D1E"
    for override in ({"old56": "X-"}, {"pair61": "D1C"}, {"decision62": "D1C"}, {"pair56": "D2C"}):
        with pytest.raises(ValueError):
            adjudicate(row | override, 1)
    assert adjudicate(row | {"pair61": "D1C", "decision62": "D1?"}, 1) == "D1?"
    with pytest.raises(ValueError, match="duplicate"):
        index([{"id": "x"}] * 2)


def test_wrong_source_alert_cannot_rescue_recall_and_review_is_not_clear():
    row = {
        "label": "D1C",
        "target": 0,
        "changing_decoy": False,
        "actions": {a: ["alert", "clear"] for a in ARMS},
    }
    row["actions"]["I4-Binding"] = ["review", "alert"]
    result = compare([row | {"id": "x"}])
    assert result["misses"]["binding_review"] == ["x"]
    bound = result["scores"]["I4-Binding"]
    assert bound["recall"] == 0 and bound["other_doc_alerts"] == 1 and bound["fpr"] is None
    unknown = compare([row | {"id": "u", "label": "D1?"}])
    assert unknown["scores"]["I4"]["recall"] is None
    assert unknown["extra_miss_fraction_of_i4_hits"] is None


def test_decoy_requires_distinct_same_number_and_stable_primary():
    def snap(doc, section="4", value="a"):
        return {"doc": doc, "clauses": {section: {"body": value}}}

    primary = [snap("one")] * 2
    other = [snap("two"), snap("two", value="b")]
    assert same_number_decoy([primary, other], 0, "4")
    assert not same_number_decoy([primary, other], 1, "4")
    assert not same_number_decoy([primary, [snap("one"), snap("one", value="b")]], 0, "4")
    assert not same_number_decoy([primary, [snap("two", "5"), snap("two", "5", "b")]], 0, "4")
    assert not same_number_decoy([primary, [None, snap("two")]], 0, "4")
