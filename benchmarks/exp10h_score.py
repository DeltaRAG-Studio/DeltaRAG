"""Score frozen structural predictions after the independent implementation returns."""

import json
from collections import Counter

from benchmarks.exp10b import freeze
from benchmarks.exp10c import OUT as SOURCE
from benchmarks.exp10c import ROOT, build
from benchmarks.exp10c_review import read
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode

OUT = BASE / "evidence/exp10h"


def evaluate(qs, answers, rows):
    predicted = {r["id"]: r for r in rows}
    if len(predicted) != len(rows) or predicted.keys() != qs.keys():
        raise ValueError("prediction coverage")
    scored = []
    for k, q in qs.items():
        g = answers[k]
        r = predicted[k]
        actual = (r["kind"], r["before_line"], r["after_line"])
        expected = (g["kind"], g["before"]["line"], g["after"]["line"] if g["after"] else None)
        scored.append(
            {
                "id": k,
                "path": q["path"],
                "expected": expected,
                "actual": actual,
                "kind_hit": actual[0] == expected[0],
                "strict_hit": expected == actual,
            }
        )
    return scored


def main():
    qs, _ = build()
    data = (ROOT / "locked/decisions.json").read_bytes()
    if digest(data) != json.loads((SOURCE / "result.json").read_bytes())["sha256"]["decisions"]:
        raise ValueError("label drift")
    predictions = (OUT / "predictions.json").read_bytes()
    scored = evaluate(qs, read(data, qs), json.loads(predictions))
    result = {
        "ai_only": True,
        "n": len(scored),
        "prediction_sha256": digest(predictions),
        "gold_sha256": digest(data),
        "kind_hits": sum(r["kind_hit"] for r in scored),
        "strict_hits": sum(r["strict_hit"] for r in scored),
        "denominators": Counter(r["expected"][0] for r in scored),
        "strict_by_kind": Counter(r["expected"][0] for r in scored if r["strict_hit"]),
    }
    freeze(OUT / "items.json", encode(scored))
    freeze(OUT / "result.json", encode(result))
    print(result)


if __name__ == "__main__":
    main()
