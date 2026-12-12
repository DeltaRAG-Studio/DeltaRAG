from benchmarks.exp10d_score import score, summary


def probe(early, version, start, end, missing=False):
    before = {"valid_from": "2020-01-01", "valid_to": "2023-01-01"}
    after = {
        "valid_from": "2020-01-01",
        "valid_to": "2024-01-01",
        "known_from": "2022-01-01T00:00:00Z",
    }
    g = {
        "before": None if missing else before,
        "after": after,
        "path": "doc",
        "version": "ref",
        "known_at": "2021-12-31T23:59:59Z" if early else after["known_from"],
        "visible": None if missing else True,
    }
    return score(
        {"id": "q", "arm": "test", "hits": [{"version": version}]},
        g,
        {"matches": [[1, start, end]] if start else [], "supported": True if start else None},
    )


def test_future_stale_and_boundary():
    future = probe(True, 2, "2020-01-01", "2024-01-01")
    stale = probe(False, 1, "2020-01-01", "2023-01-01")
    current = probe(False, 2, "2020-01-01", "2024-01-01")
    assert future["future"] and stale["stale"]
    assert not future["top1"] and not stale["top5"]
    assert current["top1"] and not current["stale"]
    assert summary([future, stale, current])["future"] == [1, 1]


def test_empty_does_not_boost_recall():
    empty = probe(True, 1, None, None)
    absent = probe(True, 1, None, None, True)
    assert summary([empty, absent])["top5"] == [0, 1]
    assert summary([empty, absent])["missing_clean"] == [1, 1]
    assert summary([empty, absent])["stale"] == [0, 0]
