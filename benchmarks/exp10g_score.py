"""Mask actual retrieval outputs and score paired changes by product family."""

import json
import random
from collections import Counter, defaultdict

from benchmarks.exp10b import freeze
from benchmarks.exp10d_blind import questions
from benchmarks.exp10d_score import gold, score, summary
from benchmarks.exp10e_compare import PROVIDERS, mask
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode

OUT = BASE / "evidence/exp10g"
ROOT = BASE / "datasets/exp10g"


def collect():
    rows = []
    for p in PROVIDERS:
        for r in json.loads((BASE / "datasets/exp10e" / p / "routed.out").read_bytes()):
            for method, hits in r["rankings"].items():
                rows.append(
                    {
                        **{k: v for k, v in r.items() if k != "rankings"},
                        "arm": p + "-" + method,
                        "hits": hits,
                    }
                )
    return rows


def prepare():
    qs = questions()
    rows = collect()
    expected = {
        (p + "-" + m, k)
        for p in PROVIDERS
        for m in ("tree", "plain", "adaptive", "gate")
        for k in qs
    }
    if len(rows) != len(expected) or {(r["arm"], r["id"]) for r in rows} != expected:
        raise ValueError("coverage")
    ROOT.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    mask(rows, qs, ROOT, OUT)
    return qs, rows


def paired(left, right):
    a = {r["id"]: r for r in left}
    b = {r["id"]: r for r in right}
    if a.keys() != b.keys():
        raise ValueError("not paired")
    groups = defaultdict(list)
    for k, r in a.items():
        if r["top1"] is not None:
            groups[r["path"]].append(int(r["top1"]) - int(b[k]["top1"]))
    values = [(sum(v), len(v)) for _, v in sorted(groups.items())]

    def effect(sample):
        return sum(x for x, _ in sample) / sum(n for _, n in sample)

    rng = random.Random(1010)
    draws = sorted(effect(rng.choices(values, k=len(values))) for _ in range(5000))
    return {"families": len(values), "delta": effect(values), "ci95": [draws[124], draws[4874]]}


def budget(provider, items):
    folder = BASE / "datasets/exp10e" / provider
    raw = json.loads((folder / "results.out").read_bytes())
    selected = {r["id"]: r["gate_remote"] for r in items}
    groups = {}
    for row in raw["rows"]:
        if row["arm"] != "pit" or len(row["hits"]) < 2:
            continue
        payload = [
            raw["embedding"],
            raw["rerank"],
            1024,
            "rerank",
            [row["query"], [h["text"] for h in row["hits"]]],
        ]
        key = digest(json.dumps(payload, sort_keys=True).encode())
        tokens = json.loads((folder / (key + ".json")).read_bytes())["usage"][0][0]
        groups[key] = (tokens, selected[row["id"]] or groups.get(key, (0, False))[1])
    return {
        "all_calls": len(groups),
        "gate_calls": sum(yes for _, yes in groups.values()),
        "all_tokens": sum(t for t, _ in groups.values()),
        "gate_tokens": sum(t for t, yes in groups.values() if yes),
    }


def main():
    qs, rows = prepare()
    locked = ROOT / "locked"
    locked.mkdir(exist_ok=True)
    for role in "AB":
        freeze(locked / (role + ".json"), (ROOT / role / "answers.json").read_bytes())
    reads = []
    hashes = {}
    for role in "AB":
        key = dict(json.loads((ROOT / f"key-{role}.json").read_bytes()))
        data = (locked / (role + ".json")).read_bytes()
        hashes[role] = digest(data)
        answers = json.loads(data)
        indexed = {key[r["token"]]: (r["matches"], r["supported"]) for r in answers}
        if len(answers) != len(rows) or set(indexed) != set(range(len(rows))):
            raise ValueError("invalid packet")
        reads.append(indexed)
    if reads[0] != reads[1]:
        raise ValueError("requires adjudication")
    refs = gold(qs)
    items = []
    for i, r in enumerate(rows):
        matches, supported = reads[0][i]
        g = refs[r["id"]]
        if not r["consistent"] or g["version"] != r["ref"]:
            raise ValueError("snapshot conflict")
        item = score(r, g, {"matches": matches, "supported": supported})
        item["sections"] = [h["section"] for h in r["hits"]]
        item["origins"] = [h.get("origin", h["version"]) for h in r["hits"]]
        item["mode"] = r["mode"] if r["arm"].endswith("-adaptive") else None
        item["snapshot_ref"] = r["ref"]
        item["gate_remote"] = r["gate_remote"] if r["arm"].endswith("-gate") else None
        item["same_as_original_tree"] = r["same"]
        items.append(item)
    result = {"ai_only": True, "reviews": hashes, "n": len(items), "providers": {}}
    prior = json.loads((BASE / "evidence/exp10e/items.json").read_bytes())
    for p in PROVIDERS:
        arms = {
            m: [r for r in items if r["arm"] == p + "-" + m]
            for m in ("plain", "tree", "gate", "adaptive")
        }
        baseline = [r for r in prior if r["arm"] == p + "-rerank-pit"]
        if any(r["gate_remote"] is None for r in arms["gate"]):
            raise ValueError("missing routing decision")
        report = {
            "metrics": {
                m: {
                    s: summary([r for r in arm if v is None or r["expected_version"] == v])
                    for s, v in (("all", None), ("historical", 1), ("current", 2))
                }
                for m, arm in arms.items()
            },
            "tree_minus_plain": paired(arms["tree"], arms["plain"]),
            "adaptive_minus_tree": paired(arms["adaptive"], arms["tree"]),
            "gate_minus_rerank": paired(arms["gate"], baseline),
            "routes": Counter(r["mode"] for r in arms["adaptive"]),
            "matching_top5_order": sum(r["same_as_original_tree"] for r in arms["tree"]),
            "budget": budget(p, arms["gate"]),
        }
        result["providers"][p] = report
        print(p, {k: v for k, v in report.items() if k != "metrics"})
        for m in arms:
            print(m, report["metrics"][m]["all"])
    freeze(OUT / "items.json", encode(items))
    freeze(OUT / "result.json", encode(result))


if __name__ == "__main__":
    main()
