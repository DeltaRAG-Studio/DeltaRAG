"""Replay exact request multiplicities using observed successful usage."""

import json
from hashlib import sha256

from benchmarks.exp10b import freeze
from benchmarks.exp10e_compare import OUT, PROVIDERS, ROOT, usage
from benchmarks.prepare_exp10_lifecycle import encode


def analyze(provider):
    folder = ROOT / provider
    raw = json.loads((folder / "results.out").read_bytes())
    totals = usage(provider)
    groups = {}
    for row in raw["rows"]:
        docs = [hit["text"] for hit in row["hits"]]
        if len(docs) < 2:
            continue
        payload = [raw["embedding"], raw["rerank"], 1024, "rerank", [row["query"], docs]]
        key = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if key not in groups:
            entry = json.loads((folder / (key + ".json")).read_bytes())
            groups[key] = [0, entry["usage"][0][0]]
        groups[key][0] += 1
    observed = sum(t for n, t in groups.values())
    if observed != totals["rerank"]["reported_tokens"]:
        raise ValueError("usage mismatch")
    estimate = sum(n * t for n, t in groups.values())
    return {
        "eligible_calls": sum(n for n, t in groups.values()),
        "paid_response_groups": len(groups),
        "rerank_tokens_observed": observed,
        "rerank_tokens_without_cache_estimate": estimate,
        "rerank_tokens_avoided_estimate": estimate - observed,
        "embedding_tokens_observed": sum(
            totals[k]["reported_tokens"] for k in ("document", "query")
        ),
        "probe_tokens": 176 if provider == "dashscope" else 44,
    }


if __name__ == "__main__":
    report = {p: analyze(p) for p in PROVIDERS}
    print(report)
    freeze(OUT / "cost.json", encode(report))
