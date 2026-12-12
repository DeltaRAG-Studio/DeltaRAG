import json

import pytest

from benchmarks.exp10e_compare import OUT, ROOT, exact_first, inputs, questions


def test_stable_cycle_match():
    a, b, c = [{"section": f"Cycle {k}"} for k in ("3", "3+", "30")]
    source = [a, c, b]
    assert exact_first(source, "3+") == [b, a, c]
    assert exact_first(source, "3.0") == source
    assert source == [a, c, b]


@pytest.mark.skipif(not (ROOT / "jina/results.out").exists(), reason="local real provider data")
def test_reranking_preserves_retrieval():
    rows, _ = inputs(questions())
    base = {}
    for r in rows:
        provider, method, time = r["arm"].split("-")
        key = provider, time, r["id"]
        ids = sorted((h["version"], h["text"]) for h in r["hits"])
        if method == "base":
            base[key] = ids
        assert base[key] == ids
    assert len(rows) == 3240


@pytest.mark.skipif(not (OUT / "result.json").exists(), reason="pending blind reads")
def test_no_duplicate_real_calls_in_summary():
    result = json.loads((OUT / "result.json").read_bytes())
    for p in ("jina", "dashscope"):
        assert result["runs"][p]["unique"] <= result["runs"][p]["embedding_inputs"]
        assert result["usage"][p]["rerank"]["groups"] <= 324
        for name in ("base", "rerank", "local", "exact"):
            assert result["arms"][f"{p}-{name}-pit"]["all"]["top1"][1] == 143
