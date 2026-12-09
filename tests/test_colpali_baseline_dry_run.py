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
