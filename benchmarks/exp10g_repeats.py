"""Independent deterministic rescore of all rebuilds, retaining per-query outputs."""

import json

from benchmarks.exp10b import freeze
from benchmarks.exp10d_score import gold, questions, score, summary
from benchmarks.exp10e_compare import PROVIDERS
from benchmarks.exp10g_score import BASE, OUT, digest, encode, paired


def main():
    qs = questions()
    refs = gold(qs)
    blind = {(r["arm"], r["id"]): r for r in json.loads((OUT / "items.json").read_bytes())}
    results = []
    for p in PROVIDERS:
        for i, name in enumerate(["routed.out", "repeat-1.out", "repeat-2.out"]):
            data = (BASE / "datasets/exp10e" / p / name).read_bytes()
            rows = json.loads(data)
            if len(rows) != len(qs) or {r["id"] for r in rows} != qs.keys():
                raise ValueError("coverage")
            arms = {}
            for row in rows:
                q = qs[row["id"]]
                g = refs[q["id"]]
                if not row["consistent"] or row["ref"] != g["version"]:
                    raise ValueError("snapshot mismatch")
                for m in ("plain", "tree", "adaptive"):
                    hits = row["rankings"][m]
                    matches = []
                    for rank, h in enumerate(hits, 1):
                        c, start, end = json.loads(h["text"].removeprefix("Record: "))
                        if c == q["cycle"]:
                            matches.append([rank, start, end])
                    supported = matches[0][1] <= q["valid_at"] < matches[0][2] if matches else None
                    item = score(
                        {"hits": hits, "arm": p + "-" + m, "id": q["id"]},
                        g,
                        {"matches": matches, "supported": supported},
                    )
                    if i == 0 and any(v != blind[item["arm"], q["id"]][k] for k, v in item.items()):
                        raise ValueError("blind score mismatch")
                    arms.setdefault(m, []).append(item)
            result = {
                "provider": p,
                "repeat": i,
                "sha256": digest(data),
                "metrics": {m: summary(v) for m, v in arms.items()},
                "tree_delta": paired(arms["tree"], arms["plain"]),
                "adaptive_delta": paired(arms["adaptive"], arms["tree"]),
            }
            results.append(result)
            print(p, i, [a["top1"] for a in result["metrics"].values()], result["tree_delta"])
            freeze(OUT / f"{p}-{i}.json", encode(arms))
    freeze(OUT / "repeats.json", encode(results))


if __name__ == "__main__":
    main()
