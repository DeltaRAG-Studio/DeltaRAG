"""Regression and counterfactual checks for the AI development replay only."""

from collections import Counter
from shutil import copytree

import pytest

from benchmarks.prepare_dr_dep_02c import clause, eu_snapshot, request, second_snapshot, snapshot
from benchmarks.run_dr_dep_02c import (
    ARMS,
    EVIDENCE,
    contrasts,
    distinct,
    index,
    predict,
    replay,
    report,
    summarize,
    supported,
)

needs_data = pytest.mark.skipif(not EVIDENCE.exists(), reason="Evidence excluded from PyPI sdist")


@needs_data
def test_paired_ai_development_replay():
    data = report()
    assert data["inputs"] == {
        "references.tsv": "b8713cb241ae2ff8f243b890c511ea22d2ed948ee02ed6aa00d86fd969de54ee",
        "requests.tsv": "3b576f04306bf51ffdd4a4e3ede68f6ce9d504e0db209fc029f4c6432b049a14",
        "windows.json": "c28fef561484fb03f8b0d2c438b7be5215d941e5524cb9ed7d345c64561c8677",
    }
    rows = data["trace"]
    assert len(rows) == len({r["id"] for r in rows}) == 72
    assert len({r["event"] for r in rows}) == 8
    assert Counter(r["label"] for r in rows) == {
        "changed": 13,
        "equivalent": 5,
        "outside": 53,
        "internal": 1,
    }
    for arm, fp, outside, queued in zip(ARMS, (3, 0, 0), (5, 4, 0), (21, 16, 12), strict=True):
        score = data["scores"][arm]
        assert len(score["by_family"]) == 6
        c = score["total"]
        assert (c["TP"], c["FN"], c["FP_negative"], c["TN"]) == (13, 0, fp, 5 - fp)
        assert score["fpr"] == score["decided_fpr"] == fp / 5
        assert score["recall"] == 1
        assert (c["queued"], c["paragraphs"], c["negative_queued"]) == (queued, 70, fp)
        assert score["controls"]["outside"]["alert"] == outside
        assert data["batches"][1][arm]["fpr"] is None
        assert data["batches"][1][arm]["total"]["TP"] == 10
        assert data["batches"][2][arm]["total"]["TP"] == 3
    paired = data["paired"]["I4 minus I3-D: fpr"]
    assert paired["delta"] == -0.6
    assert paired["interval"] == [-1, 0]
    assert paired["without"]["rates"] == pytest.approx(-1 / 3)


@needs_data
def test_references_are_scoring_only_and_must_pair(tmp_path):
    source = copytree(EVIDENCE, tmp_path / "archive")
    path = source / "references.tsv"
    original = replay(source)
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(lines).replace("changed", "equivalent"))
    changed = replay(source)
    assert [r["label"] for r in original] != [r["label"] for r in changed]
    assert [r["actions"] for r in original] == [r["actions"] for r in changed]
    path.write_text("".join(lines[:-1]))
    with pytest.raises(ValueError, match="unpaired"):
        replay(source)


def test_reject_duplicate_unit_and_ambiguous_selectors():
    with pytest.raises(ValueError, match="duplicate"):
        index([{"id": "42"}] * 2)
    with pytest.raises(ValueError, match="duplicate"):
        distinct([("rate", "a"), ("rate", "b")])
    with pytest.raises(ValueError, match="tenor"):
        second_snapshot({"text": "2023年2月1日 1年期LPR为1%，1年期LPR为2%"})


def actions(req, pair):
    return tuple(predict(arm, req, pair) for arm in ARMS)


def test_independent_row_selection_shared_constraints_and_wrong_document():
    text = "Article 4 net (a) EUR 5 (b) EUR 6 (c) EUR 7 (d) EUR 8"
    old = eu_snapshot(text, "2020/11/EU")
    sibling = eu_snapshot(text.replace("EUR 7", "EUR 9"), "2020/11/EU")
    req = {"doc": "2020/11/EU", "clause": "4", "slot": "a", "cue": "use", "at": "-"}
    assert actions(req, [old, sibling]) == ("alert", "clear", "clear")
    for token in ("gross", "net, except schools"):
        new = eu_snapshot(text.replace("net", token), "2020/11/EU")
        assert actions(req, [old, new]) == ("alert",) * 3
    wrong = {**req, "doc": "2020/10/EU", "slot": "c"}
    assert actions(wrong, [old, sibling]) == ("alert", "alert", "exclude")
    assert not supported("I4", wrong, [old, sibling], req)
    assert not supported("I4", {**req, "slot": "c"}, [old, sibling], req)
    assert supported("I3-D", req, [old, sibling], req)
    assert actions(req, [old, {**sibling, "doc": "other"}]) == ("review",) * 3
    assert actions(req, [old]) == ("review",) * 3
    assert actions(req, [old, snapshot("2020/11/EU", {"4": clause("changed")})]) == (
        "alert",
        "review",
        "review",
    )


def test_rate_dateline_is_not_a_change_and_lock_needs_a_covered_interval():
    req = {"doc": "lpr", "clause": "quote", "slot": "1年期", "cue": "use", "at": "-"}

    def quote(month, rate):
        return second_snapshot({"text": f"2023年{month}月1日 1年期LPR为{rate}%，5年期以上LPR为4%"})

    old, new = quote(1, 2), quote(2, 3)
    assert actions(req, [old, quote(2, 2)]) == ("clear",) * 3
    assert actions(req, [old, new]) == ("alert",) * 3
    assert actions({**req, "at": "2023-01-01"}, [old, new]) == ("alert", "alert", "exclude")
    assert predict("I4-Binding", {**req, "at": "2023-02-01"}, [old, new]) == "review"
    assert actions(req, [new, old]) == ("review",) * 3


def test_literal_and_external_request_are_distinct():
    assert request("月计薪天数（22天）")[3] == "literal"
    assert request("按照国家有关规定执行，月计薪天数（22天）")[3] == "use"
    text = "(a) for goods: point (b) of Article 4 of Directive 2020/11/EU; (b) for works: Article 9(1) of Directive 2020/12/EU"
    assert request(text, "只评 (a)")[:3] == ("2020/11/EU", "4", "b")
    assert request(text, "只评 (b)")[:3] == ("2020/12/EU", "9", "1")


def test_no_free_recall_or_tn_and_no_mixed_negative_queue():
    def row(para, label, action=None, ok=True):
        return {
            "event": "e",
            "family": "f",
            "paragraph": para,
            "label": label,
            "actions": {"I4": action} if action else {},
            "supported": {"I4": ok},
        }

    rows = [
        row("a", "changed", "review"),
        row("a", "changed", "alert", False),
        row("b", "changed"),
        row("c", "equivalent", "review"),
        row("d", "equivalent", "clear"),
        row("e", "equivalent", "alert"),
        row("e", "unresolved", "alert"),
    ]
    scores = {a: summarize(rows, a) for a in ARMS}
    s = scores["I4"]
    c = s["total"]
    assert (c["FN"], c["FP"], c["TN"], c["positive_not_queued"]) == (3, 2, 1, 1)
    assert (c["queued"], c["negative_queued"], c["negative_paragraphs"]) == (3, 1, 2)
    assert (s["recall"], s["fpr"], s["decided_fpr"]) == (0, 1 / 3, 1 / 2)
    assert summarize(rows[3:], "I4")["macro_f1"] is None
    assert all(x["interval"] is None for x in contrasts(scores, draws=10).values())
