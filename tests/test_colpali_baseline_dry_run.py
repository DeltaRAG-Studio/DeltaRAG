from benchmarks.run_colpali_baseline import plan


def test_dry_run_does_not_score_or_require_torch():
    payload = plan("vidore/colqwen2-v1.0")
    torch = payload["torch"]
    assert payload["executed"] is False
    assert payload["can_execute_here"] is bool(torch["installed"] and (torch["mps"] or torch["cuda"]))
    tatdqa = payload["tatdqa"]
    if not tatdqa["present"]:
        return
    assert tatdqa["is_the_reported_full_set"] is (
        tatdqa["pages"] == tatdqa["pages_in_multimodal_report"]
    )


def test_page_metrics_count_unique_relevant_pages_by_rank():
    import math

    import pytest

    from benchmarks.run_colpali_baseline import metrics

    actual = metrics(["wrong", "relevant-1", "wrong-2", "wrong-3", "relevant-2"],
                     frozenset({"relevant-1", "relevant-2"}))
    assert actual["page_recall_at_4"] == 0.5
    assert actual["ndcg_at_5"] == pytest.approx(
        (1 / math.log2(3) + 1 / math.log2(6)) / (1 + 1 / math.log2(3))
    )
