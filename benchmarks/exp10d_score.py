"""Unmask only after both AI reads are frozen. No human admission."""

import json
from datetime import datetime

from benchmarks.exp10b import freeze
from benchmarks.exp10d_blind import ARMS, OUT, ROOT, questions
from benchmarks.exp10d_blind import main as verify_packets
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode


def gold(qs):
    data = {}
    for name, path, report, key in (
        ("A", "exp10/ai-trial/decisions.jsonl", "exp10-lifecycle/ai-trial.json", "hashes"),
        ("B", "exp10b/locked/decisions.json", "exp10b/result.json", "sha256"),
    ):
        raw = (BASE / "datasets" / path).read_bytes()
        if digest(raw) != json.loads((BASE / "evidence" / report).read_bytes())[key]["decisions"]:
            raise ValueError("label drift")
        for r in map(json.loads, raw.splitlines()) if name == "A" else json.loads(raw):
            if r["id"] in data or any(r[k] != v for k, v in qs[r["id"]].items()):
                raise ValueError("question mismatch")
            data[r["id"]] = r
    if data.keys() != qs.keys():
        raise ValueError("incomplete labels")
    return data


def score(r, g, a):
    early = datetime.fromisoformat(g["known_at"]) < datetime.fromisoformat(g["after"]["known_from"])
    expected = 1 if early else 2
    target = g["before"] if early else g["after"]
    other = g["after"] if early else g["before"]
    matches = a["matches"]

    def same(m, s):
        return s is not None and m[1:] == [s["valid_from"], s["valid_to"]]

    good = [m[0] for m in matches if same(m, target) and r["hits"][m[0] - 1]["version"] == expected]
    leaked = any(same(m, other) for m in matches)
    return {
        "id": r["id"],
        "arm": r["arm"],
        "path": g["path"],
        "expected_version": expected,
        "expected_ref": g["version"],
        "expected_support": g["visible"],
        "matches": matches,
        "predicted_support": a["supported"],
        "hit_count": len(r["hits"]),
        "versions": [h["version"] for h in r["hits"]],
        "top1": 1 in good if target else None,
        "top5": bool(good) if target else None,
        "support_correct": a["supported"] == g["visible"] if target else None,
        "future": leaked if early else None,
        "stale": leaked if not early and other is not None else None,
        "wrong_version_any": any(h["version"] != expected for h in r["hits"]),
        "missing_clean": not matches if target is None else None,
    }


def summary(rows):
    result = {}
    for field in (
        "top1",
        "top5",
        "support_correct",
        "future",
        "stale",
        "wrong_version_any",
        "missing_clean",
    ):
        values = [r[field] for r in rows if r[field] is not None]
        result[field] = [sum(values), len(values)]
    return result


def main():
    verify_packets()
    raw = json.loads((ROOT / "raw.json").read_bytes())
    rows = raw["rows"]
    locked = ROOT / "locked"
    locked.mkdir(exist_ok=True)
    hashes = {}
    for role in "AB":
        data = (ROOT / role / "answers.json").read_bytes()
        freeze(locked / (role + ".json"), data)
        hashes[role] = digest(data)
    reads = []
    for role in "AB":
        key = dict(json.loads((ROOT / f"key-{role}.json").read_bytes()))
        labels = {}
        for a in json.loads((locked / (role + ".json")).read_bytes()):
            i = key[a["token"]]
            if i in labels or set(a) != {"token", "matches", "supported"}:
                raise ValueError("bad review")
            labels[i] = (a["matches"], a["supported"])
        if len(labels) != len(rows):
            raise ValueError("incomplete review")
        reads.append(labels)
    disputes = [i for i in range(len(rows)) if reads[0][i] != reads[1][i]]
    if disputes:
        raise ValueError(("adjudication required", disputes))
    refs = gold(questions())
    items = []
    for i, r in enumerate(rows):
        matches, supported = reads[0][i]
        items.append(score(r, refs[r["id"]], {"matches": matches, "supported": supported}))
    updates = raw["updates"]
    results = {
        "trial": "exploratory AI only",
        "review_hashes": hashes,
        "agreements": len(items),
        "reused": sum(r["reused"] for r in updates),
        "units": sum(r["total_new_units"] for r in updates),
        "updates": updates,
        "arms": {},
    }
    for arm in ARMS:
        selected = [r for r in items if r["arm"] == arm]
        results["arms"][arm] = {
            k: summary([r for r in selected if v is None or r["expected_version"] == v])
            for k, v in [("all", None), ("historical", 1), ("current", 2)]
        }
        print(arm, results["arms"][arm])
    print(results["reused"], results["units"])
    freeze(OUT / "items.json", encode(items))
    freeze(OUT / "result.json", encode(results))


if __name__ == "__main__":
    main()
