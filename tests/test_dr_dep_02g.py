"""Benchmark invariants: synthetic stress cases, never added to development denominators."""

from copy import deepcopy

import pytest

from benchmarks import dr_dep_02g_locator as loc
from benchmarks import prepare_dr_dep_02g as prep
from benchmarks import run_dr_dep_02g as bench

DOC = "9 CFR 88.12"
OLD = "(a) Except red boxes:\n(1) 10 kg\n(2) 20 kg\n(b) Other"
NEW = OLD.replace("10 kg", "15 kg")
EU_DOC = "L2030/42#4"
ARTICLE = "Article 4 Definitions 1. Here: (2) ‘oak’ includes trees; (3) ‘fir’ excludes seeds;"


def one(a, pair=(OLD, NEW), doc=DOC):
    return loc.locate(a, {doc: pair})["docs"][doc]


def test_same_number_not_same_source_and_unsupported_path_keeps_id():
    article = "Article 4 Definitions 1. (2) ‘oak’ is a tree; (3) ‘fir’ is a tree;"
    other = "R2030/42#4"
    pool = {other: (article, ARTICLE), EU_DOC: (ARTICLE, ARTICLE)}
    a = "See point (2) of Article 4(1) of Directive (EU) 2030/42."
    data = loc.locate(a, pool)
    assert loc.locate(a, dict(reversed(pool.items()))) == data
    assert list(data["docs"]) == [EU_DOC]
    (hit,) = data["docs"][EU_DOC]["hits"]
    assert not hit["changed"] and ARTICLE[slice(*hit["at"][0])] == "(2) ‘oak’ includes trees;"
    assert not loc.locate(a, {other: pool[other]})["docs"]
    doc = one("See Annex XI of Directive (EU) 2030/42.", (ARTICLE, article), EU_DOC)
    assert not doc["hits"] and doc["match"] == "parent"
    assert bench.act("Field+Time", doc, False)["state"] == "review"


@pytest.mark.parametrize(
    "cite",
    [
        "Article 4(1)(2) of Directive 2030/42/EU",
        "Article 4(1), point (2), of Directive (EU) 2030/42",
        "point (2) of Article 4(1) of Directive 2030/42/EU",
    ],
)
def test_numeric_and_inserted_sibling(cite):
    new = ARTICLE.replace("(3)", "(2a) ‘ash’ means another tree; (3)")
    doc = one(cite, (ARTICLE, new), EU_DOC)
    assert not doc["gaps"] and doc["parent"]
    assert bench.act("Field+Time", doc, False)["state"] == "quiet"
    assert bench.act("Field+Watch", doc, False)["state"] == "review"


def test_do_not_drop_the_article_or_nested_paragraph():
    assert not loc.locate("Article 3(1)(2) of Directive 2030/42/EU", {EU_DOC: (ARTICLE, ARTICLE)})[
        "docs"
    ]
    assert one("Article 4(2)(2) of Directive 2030/42/EU", (ARTICLE, ARTICLE), EU_DOC)["gaps"]
    wrong = ARTICLE.replace("Article 4", "Article 5")
    assert not one("Article 4(1)(2) of Directive 2030/42/EU", (wrong, ARTICLE), EU_DOC)["hits"]


def test_source_local_date_and_ambiguous_supplement():
    a = "Use 9 CFR 88.12(a)(1) and 6 CFR 30.2(a)(1) as of March 1, 2020."
    docs = loc.locate(a, {DOC: (OLD, NEW), "6 CFR 30.2": (OLD, NEW)})["docs"]
    assert docs[DOC]["time"] == "open" and docs["6 CFR 30.2"]["time"] == "date"
    c = one("Contracts use 9 CFR 88.12(a)(1) for ongoing awards.")
    assert bench.act("Field+Time", c, True)["state"] == "alert"
    assert bench.act("Field+Word", c, True)["state"] == "review"
    d = one("Use 9 CFR 88.12(a)(1) and supplemental rules in effect on the date of contract award.")
    assert bench.act("Field+Time", d, True)["state"] == "review"
    for ending in ["on the date of subcontract award", "in effect on the date of the contract"]:
        v = one("Use 9 CFR 88.12(a)(1) " + ending)
        assert bench.act("Field+Time", v, False)["state"] == "hold"


def test_sibling_and_lead_not_silently_promoted():
    a = "Use 9 CFR 88.12(a)(2)."
    body = one(a)
    assert not body["hits"][0]["changed"]
    assert bench.act("Field+Lead", body, False)["state"] == "quiet"
    doc = one(a, (OLD, OLD.replace("red", "green")))
    assert bench.act("Field", doc, False)["state"] == "quiet"
    assert bench.act("Field+Lead", doc, False)["state"] == "review"
    assert bench.act("Parent", doc, False)["state"] == "alert"
    mixed = one("Use 9 CFR 88.12(a)(1), (a)(2) or (a)(4)")
    assert len(mixed["hits"]) == 2 and mixed["gaps"] == ["missing"]
    assert bench.act("Field", mixed, False)["flags"] == [0]


def test_missing_duplicate_or_empty_evidence_not_equal():
    for v in [OLD.replace("(1)", "(3)"), OLD + "\n(a) Other\n(1) duplicate"]:
        doc = one("See 9 CFR 88.12(a)(1)", (OLD, v))
        assert not doc["hits"] and bench.act("Field+Time", doc, False)["state"] == "review"
    with pytest.raises(ValueError, match="missing evidence"):
        one("See 9 CFR 88.12(a)(1)", (OLD, " "))


def test_glossary_alias_and_no_guess_from_changed_target():
    old = "Test glasses means one of:\n(1) Red.\n(2) Blue.\nSmall box means a label."
    for a in ["Test glasses as defined in FAR 8.5", "Test glasses. See 48 CFR 8.5"]:
        result = one(a, (old, old.replace("Blue", "Black")), "48 CFR 8.5")
        (hit,) = result["hits"]
        assert hit["changed"] and old[slice(*hit["at"][0])].endswith("Blue.")
        missing = one(a, (old, old.replace("Test glasses", "Protective glasses")), "48 CFR 8.5")
        assert not missing["hits"] and missing["gaps"] == ["missing"]
    assert not one("Apply 48 CFR part 8", (old, old), "48 CFR 8.5")["hits"]


def test_coordinated_scope_and_criterion_views_are_distinct():
    old = "Article 5 Types 1. Red boxes: (a) 20 units; (b) 50 kg. 2. Green boxes: (a) 1 unit; (b) 2 kg."
    a = "Red and green boxes as defined in Article 5 of Directive 2022/10/EU."
    result = one(a, (old, old.replace("20 units", "21 units")), "L2022/10#5")
    assert sum(h["by"] == "child" for h in result["hits"]) == 4
    assert sum(h["changed"] for h in result["hits"]) == 2
    assert bench.act("Field+Time", result, False)["state"] == "alert"


def test_rank_ignores_row_order_and_metadata():
    rows = [
        {"key": k, "signals": loc.locate("Use 9 CFR 88.12(a)(1)", {DOC: (OLD, NEW)})}
        for k in ["z", "y", "a"]
    ]
    expected = bench.plan(rows, "Field")
    tampered = deepcopy(rows[::-1])
    for i, row in enumerate(tampered):
        row.update(question="wrong words", id=str(i), answer="E", family="other")
    assert bench.plan(tampered, "Field") == expected
    assert expected[1] == ["a", "y", "z"]


def test_wrong_clock_and_bad_cut():
    with pytest.raises(ValueError, match="ordered"):
        prep.check_pair(["a", "b"], ["2022-01-01", "2022-01-01"])
    with pytest.raises(ValueError, match="archive"):
        prep.check_pair(["t9-88.12-2022-01-02.xml", "b"], ["2022-01-01", "2022-01-02"])
    with pytest.raises(ValueError, match="future"):
        prep.check_pair(["02021L0042-20220102.pdf", "b"], ["2022-01-01", "2022-01-02"])
    with pytest.raises(ValueError, match="span"):
        prep.span("example", [[0, 3], [2, 5]])


def fixture(impact="C", key="q"):
    a = "Use 9 CFR 88.12(a)(1)"
    obs = {
        "key": key,
        "panel": "demo",
        "family": "toy",
        "signals": loc.locate(a, {DOC: (OLD, NEW)}),
    }
    hit = obs["signals"]["docs"][DOC]["hits"][0]
    target = {"doc": DOC, "core": [[x] for x in hit["at"]], "lead": [[x] for x in hit["lead"]]}
    ref = {"id": key, "key": key, "unit": "main", "targets": [target]}
    vote = {
        "id": key,
        "old56": "D1N",
        "old61": "D1N",
        "pair56": "D1" + impact + "N",
        "pair61": "D1" + impact + "N",
        "independent62": "D1EN",
        "decision62": ".",
    }
    return obs, ref, vote


def run(rows):
    report, audit = bench.study(*[list(group) for group in zip(*rows)])
    return report["demo"]["arms"], audit


def test_parent_and_unaligned_flags_never_become_exact_field_hits():
    obs, r, v = fixture()
    arms, _ = run([(obs, r, v)])
    assert arms["Field"]["exact_tp"] == arms["Field"]["tp_with_lead"] == 1
    assert not arms["Parent"]["exact_tp"]
    assert arms["Parent"]["source_alert_positive_tasks"] == 1
    r["targets"][0]["lead"][1][0] = [0, 2]
    arms, _ = run([(obs, r, v)])
    assert arms["Field"]["exact_tp"] == 1 and not arms["Field"]["tp_with_lead"]
    r["targets"][0]["core"][1][0] = [0, len(NEW)]
    arms, _ = run([(obs, r, v)])
    assert not arms["Field"]["exact_tp"] and arms["Field"]["unaligned_flags"] == 1


def test_queue_counts_review_not_as_tp_and_merges_multiple_units():
    obs, r, v = fixture()
    obs["signals"]["contract"] = True
    _, r2, v2 = fixture("E")
    r2["id"] = v2["id"] = "another"
    r2["targets"][0]["core"] = [[[1, 5]], [[1, 5]]]
    report, _ = bench.study([obs], [r, r2], [v, v2])
    x = report["demo"]["arms"]
    assert x["Field"]["tasks"] == x["Field"]["positions"] == 1
    assert x["Field"]["exact_fp"] == 0 and x["Field"]["any_alarm_negative"] == 1
    assert x["Field"]["negative_only_tasks"] == 0
    assert x["Field+Word"]["review_only"] == 1
    assert not x["Field+Word"]["exact_tp"]
    assert x["Field+Word"]["budget"]["10"]["reachable"] == 1
    assert x["Field+Word"]["exact_budget"]["10"]["reachable"] == 0
    assert x["Field"]["exact_budget"]["10"]["reachable"] == 1
    assert "exact_budget" not in x["Parent"]


def test_bad_source_positive_is_not_reachable_and_unknown_costs_a_job():
    obs, r, v = fixture()
    r["targets"].append(dict(r["targets"][0], doc="9 CFR 98.12"))
    v.update(old56="D2N", old61="D2N", pair56="D2CN", pair61="D2CN")
    obs2, r2, v2 = fixture("?", "second")
    results, _ = run([(obs, r, v), (obs2, r2, v2)])
    arm = results["Field+Time"]
    assert arm["positions"] == 2 and arm["positive"] == 1 and arm["negative"] == 0
    assert arm["other_alarm"] == 1 and not arm["exact_tp"]
    assert arm["budget"]["all"]["reachable"] == 0


def test_disputes_and_vote_ranges_are_mandatory():
    _, _, v = fixture()
    assert bench.check_vote(v, 1) == "D1CN"
    with pytest.raises(ValueError, match="arbitration"):
        bench.check_vote(dict(v, decision62="D1EN"), 1)
    v["old56"] = "P-L"
    with pytest.raises(ValueError, match="arbitration"):
        bench.check_vote(v, 1)
    assert bench.check_vote(dict(v, decision62="P--L"), 1) == "P--L"
    with pytest.raises(ValueError, match="source vote"):
        bench.check_vote(dict(v, decision62="D2CN"), 1)
    with pytest.raises(ValueError, match="duplicate"):
        bench.unique([v, v], "id")
    assert bench.agreement([v], "pair", lambda s: s)["kappa"] is None


def test_budget_crosses_one_tied_block_and_never_fills_phantom_jobs():
    jobs = {k: {"rank": 4 if k == "a" else 3} for k in "abcd"}
    costs = bench.budget_points(jobs, list(jobs), {"a", "b"}, [0, 2, 9])
    assert costs["2"] == {"used": 2, "reachable": 2, "tie_min": 1, "tie_max": 2, "tie_mean": 1.3333}
    assert costs["9"] == costs["all"] and costs["9"]["used"] == 4
    assert costs["0"]["tie_max"] == 0
    assert bench.budget_points({}, [], set())["10"]["used"] == 0


def test_chinese_title_and_article_are_both_required():
    key = "示例清单"
    a = "执行《示例清单》第三条的规定。"
    p = "第二条甲。第三条乙。第四条丙。"
    registry = {key: (p, p.replace("甲", "己")), "其他清单": (p, p.replace("乙", "己"))}
    refs = loc.locate(a, registry)
    assert list(refs["docs"]) == [key]
    assert not refs["docs"][key]["hits"][0]["changed"]
    assert not loc.locate("参见《其他文件》第三条", registry)["docs"]


def test_sideways_spans_duplicates_and_wrong_integrity_fail_closed(tmp_path):
    obs, r, v = fixture()
    with pytest.raises(ValueError, match="incomplete"):
        bench.study([obs], [r], [])
    with pytest.raises(ValueError, match="duplicate"):
        bench.study([obs, obs], [r], [v])
    for name in bench.FILES:
        (tmp_path / name).write_bytes(b"displaced")
    with pytest.raises(ValueError, match="changed evidence"):
        bench.load(tmp_path)
    assert not bench.match({"core": [[[0, 1], [3, 4]], [[1, 2]]]}, [], False)[0]


@pytest.mark.parametrize("k", [0, 1, 2, 3, 4, 5])
def test_tie_math_equals_enumerating_all_cutoffs(k):
    from itertools import permutations

    jobs = {
        "a": {"rank": 4},
        "b": {"rank": 3},
        "c": {"rank": 3},
        "d": {"rank": 3},
        "e": {"rank": 1},
    }
    needed = {"a", "b", "d", "e"}
    outcomes = [len(set(("a", *p, "e")[:k]) & needed) for p in permutations("bcd")]
    row = bench.budget_points(jobs, list(jobs), needed, [k])[str(k)]
    assert (row["tie_min"], row["tie_max"]) == (min(outcomes), max(outcomes))
    assert row["tie_mean"] == round(sum(outcomes) / len(outcomes), 4)


def test_pinned_and_same_task_child_diagnostics_do_not_inflate_counts():
    obs, r, v = fixture()
    obs["signals"]["docs"][DOC]["time"] = "lock"
    v.update(old56="P-L", old61="P-L", pair56="P--L", pair61="P--L")
    r2 = deepcopy(r)
    r2.update(unit="lens", id="lens")
    v2 = dict(v, id="lens")
    report, audit = bench.study([obs], [r, r2], [v, v2])
    stats = report["demo"]["arms"]["Field+Time"]
    assert stats["positive"] == stats["negative"] == stats["positions"] == 0
    assert stats["pinned_held"] == stats["tasks"] == 1
    assert report["demo"]["arms"]["Field"]["pinned_alarm"] == 1
    assert "queue" not in report["demo_lens"]["arms"]["Field"]
    assert len(audit) == len(bench.ARMS) * 2


def test_flipping_only_adjudicated_outcomes_does_not_move_the_queue():
    rows = [fixture("C", "m"), fixture("E", "b")]
    before, _ = run(rows)
    for _, _, vote in rows:
        vote["old61"] = "U-?"
        vote["decision62"] = "P--N"
    after, _ = run(rows)
    for arm in bench.ARMS:
        assert before[arm]["queue"] == after[arm]["queue"]
        assert before[arm]["positive"] == 1 and after[arm]["positive"] == 0


def test_pinning_sensitivity_is_a_counterfactual_not_a_new_ballot_or_queue():
    obs, ref, vote = fixture()
    obs["signals"]["docs"][DOC]["time"] = "lock"
    vote.update(old61="P-L", pair61="P--L", decision62="P--L")
    original = deepcopy(vote)
    panel, audit = bench.study([obs], [ref], [vote])
    assert vote == original
    assert {r["label"] for r in audit} == {"P"}
    table = panel["demo"]
    assert table["labels"]["P"] == 1 and table["labels"]["C"] == 0
    views = table["sensitivity"]
    alt = views["pinned_as_dynamic"]
    assert alt == views["pair56"] and alt["labels"]["C"] == 1
    assert alt["Field"]["exact_tp"] == 1
    assert alt["Field+Time"]["exact_tp"] == alt["Field+Time"]["positions"] == 0
    assert alt["Field+Time"]["dynamic_held"] == 1
    assert views["pair61"]["Field+Time"]["dynamic_held"] == 0
    assert views["independent62"]["labels"]["E"] == 1
    assert bench.label_view(dict(vote, pair56="D1EN"), "P--L", "pinned_as_dynamic") == "P--L"


def test_only_a_and_registry_enter_the_locator():
    a = "Use 9 CFR 88.12(a)(1)."
    names = ["a1", "a2"]
    texts = {**dict.fromkeys(names, a), "b1": OLD, "b2": NEW}
    cuts = [[n, [[0, len(a)]]] for n in names]
    days = ["2030-01-01", "2030-01-02"]
    task = {"key": prep.task_key(a, days, cuts), "a": cuts, "panel": "fresh", "window": "w"}
    catalog = {"windows": {"w": {"dates": days, "pool": {DOC: ["b1", "b2"]}}}, "tasks": [task]}

    def replay():
        ((_, value, registry),) = prep.inputs(texts, catalog)
        return loc.locate(value, registry)

    original = replay()
    task.update(
        id="bait",
        anchor="see a different document",
        focus="not this clause",
        sources=[{"slot": "b.4", "gold": False, "pair": []}],
    )
    assert replay() == original
    texts["a2"] = "moved" + a
    with pytest.raises(ValueError, match="unstable"):
        replay()


# The project deliberately excludes non-release evidence from the PyPI sdist.
needs_panel = pytest.mark.skipif(
    not bench.EVIDENCE.is_dir() and not (bench.EVIDENCE.parents[2] / ".git").exists(),
    reason="read-only 02G evidence is distributed in the repository, not the sdist",
)


@needs_panel
def test_frozen_panel_replays_without_collapsing_fields_into_tasks():
    obs, refs, votes = bench.load()
    report, audit = bench.study(obs, refs, votes)
    assert len(obs) == len({o["key"] for o in obs}) == 160
    assert len(refs) == len(votes) == 202
    assert len({(r["id"], r["arm"]) for r in audit}) == len(audit) == 1414
    assert report["fresh_lens"]["n"] == 12
    assert all("queue" not in r for r in report["fresh_lens"]["arms"].values())
    assert bench.panel_votes([v for v in votes if v["id"].startswith("g")])["adjudicated"] == 49
    # Rows, positions, positive fields, negative fields, exact hits, exact false alarms.
    expected = {
        "fresh": (73, 64, 43, 19, 30, 5),
        "transfer": (24, 24, 8, 16, 3, 1),
        "replay": (77, 57, 31, 37, 10, 4),
        "probe": (16, 15, 7, 6, 3, 0),
    }
    for panel, counts in expected.items():
        table = report[panel]
        result = table["arms"]["Field+Time"]
        fields = ["tasks", "positive", "negative", "exact_tp", "exact_fp"]
        assert (table["n"], *(result[k] for k in fields)) == counts
        for arm in table["arms"].values():
            assert len(set(arm["queue"])) == len(arm["queue"]) == arm["positions"]
            assert arm["positions"] == arm["alarm_tasks"] + arm["review_only"]
            assert arm["exact_tp"] <= table["coverage"]["C"]["located"]
            assert arm["exact_fp"] <= arm["any_alarm_negative"]
            for k, point in arm["budget"].items():
                limit = arm["positions"] if k == "all" else int(k)
                assert point["used"] == min(limit, arm["positions"])
                assert point["tie_min"] <= point["reachable"] <= point["tie_max"]
                assert point["tie_min"] <= point["tie_mean"] <= point["tie_max"]
                assert point["tie_max"] <= min(arm["positive_tasks"], point["used"])
                if "exact_budget" in arm:
                    exact = arm["exact_budget"][k]
                    assert exact["used"] == point["used"]
                    for metric in ("reachable", "tie_min", "tie_mean", "tie_max"):
                        assert 0 <= exact[metric] <= point[metric]
    alternative = report["fresh"]["sensitivity"]["pinned_as_dynamic"]
    assert alternative["labels"]["C"] == 51
    assert alternative["Field"]["exact_tp"] == 37
    assert alternative["Field+Time"]["exact_tp"] == 30
    assert alternative["Field+Time"]["dynamic_held"] == 8
    moved = report["transfer"]["arms"]["Field+Time"]
    assert moved["any_alarm_negative"] == moved["alarm_negative_only_tasks"] == 7
    assert moved["budget"]["10"]["reachable"] == 4
    assert moved["exact_budget"]["10"]["reachable"] == 1
    assert moved["exact_budget"]["all"]["reachable"] == 3


@needs_panel
def test_replay_accepts_crlf_but_rejects_a_changed_vote(tmp_path):
    for name in bench.FILES:
        raw = (bench.EVIDENCE / name).read_bytes()
        (tmp_path / name).write_bytes(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert bench.load(tmp_path) == bench.load()
    path = tmp_path / "votes.tsv"
    data = path.read_bytes()
    assert b"D1C" in data
    path.write_bytes(data.replace(b"D1C", b"D1E", 1))
    with pytest.raises(ValueError, match="changed evidence"):
        bench.load(tmp_path)
