"""Mask real-model arms, then score two independently locked reads."""

import json
import secrets
from statistics import median

from benchmarks.exp10b import freeze
from benchmarks.exp10d_blind import GUIDE, questions
from benchmarks.exp10d_score import gold, score, summary
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode

ROOT = BASE / "datasets/exp10e"
OUT = BASE / "evidence/exp10e"
PROVIDERS = ("dashscope", "jina")


def exact_first(hits, cycle):
    return sorted(hits, key=lambda h: h["section"] != f"Cycle {cycle}")


def inputs(qs):
    rows = []
    meta = {}
    expected = {(q, arm) for q in qs for arm in ("pit", "latest")}
    for p in ("mock", *PROVIDERS):
        path = BASE / "datasets/exp10d/raw.json" if p == "mock" else ROOT / p / "results.out"
        raw = json.loads(path.read_bytes())
        if (
            len(raw["rows"]) != len(expected)
            or {(r["id"], r["arm"]) for r in raw["rows"]} != expected
        ):
            raise ValueError("incomplete results")
        meta[p] = {k: v for k, v in raw.items() if k != "rows"}
        meta[p]["sha256"] = digest(path.read_bytes())
        for r in raw["rows"]:
            rankings = {"base": r["hits"], "local": exact_first(r["hits"], qs[r["id"]]["cycle"])}
            if p != "mock":
                rankings.update(
                    rerank=r["reranked"], exact=exact_first(r["reranked"], qs[r["id"]]["cycle"])
                )
            for name, hits in rankings.items():
                rows.append({"id": r["id"], "arm": f"{p}-{name}-{r['arm']}", "hits": hits})
    return rows, meta


def mask(rows, qs, root=ROOT, out=OUT):
    checks = {}
    for role in "AB":
        folder = root / role
        folder.mkdir(exist_ok=True)
        path = root / f"key-{role}.json"
        if not path.exists():
            order = list(range(len(rows)))
            secrets.SystemRandom().shuffle(order)
            freeze(path, encode([[secrets.token_hex(12), i] for i in order]))
        packet = []
        for token, i in json.loads(path.read_bytes()):
            r = rows[i]
            q = qs[r["id"]]
            packet.append(
                {
                    "token": token,
                    "cycle": q["cycle"],
                    "valid_at": q["valid_at"],
                    "hits": [h["text"] for h in r["hits"]],
                }
            )
        freeze(folder / "packet.json", encode(packet))
        freeze(folder / "instructions.md", GUIDE.read_bytes())
        checks[role] = [digest(path.read_bytes()), digest(encode(packet))]
    freeze(
        out / "mask.json",
        encode(
            {"packets": checks, "guide": digest(GUIDE.read_bytes()), "rows": digest(encode(rows))}
        ),
    )


def usage(p):
    entries = [json.loads(f.read_bytes()) for f in (ROOT / p).glob("*.json")]
    result = {}
    for role in ("document", "query", "rerank"):
        group = [e for e in entries if e["role"] == role]
        seconds = sorted(r["seconds"] for r in group)
        tokens = [u[0] for r in group for u in r["usage"]]
        result[role] = {
            "groups": len(group),
            "responses": len(tokens),
            "reported_tokens": sum(t for t in tokens if t is not None),
            "unreported": sum(t is None for t in tokens),
            "median_s": median(seconds),
            "p95_s": seconds[int(0.95 * (len(seconds) - 1))],
        }
    return result


def main():
    qs = questions()
    rows, meta = inputs(qs)
    OUT.mkdir(exist_ok=True)
    mask(rows, qs)
    print("masked", len(rows))
    if not all((ROOT / r / "answers.json").is_file() for r in "AB"):
        return
    locked = ROOT / "locked"
    locked.mkdir(exist_ok=True)
    for role in "AB":
        freeze(locked / (role + ".json"), (ROOT / role / "answers.json").read_bytes())
    reviews = []
    hashes = {}
    for role in "AB":
        data = (locked / (role + ".json")).read_bytes()
        hashes[role] = digest(data)
        mapping = dict(json.loads((ROOT / f"key-{role}.json").read_bytes()))
        ans = json.loads(data)
        by_index = {mapping[a["token"]]: (a["matches"], a["supported"]) for a in ans}
        if len(ans) != len(rows) or set(by_index) != set(range(len(rows))):
            raise ValueError("review coverage")
        reviews.append(by_index)
    if reviews[0] != reviews[1]:
        raise ValueError("disagreement requires adjudication")
    refs = gold(qs)
    items = []
    for i, row in enumerate(rows):
        matches, supported = reviews[0][i]
        item = score(row, refs[row["id"]], {"matches": matches, "supported": supported})
        item["sections"] = [h["section"] for h in row["hits"]]
        items.append(item)
    results = {
        "ai_only": True,
        "review_hashes": hashes,
        "runs": meta,
        "usage": {p: usage(p) for p in PROVIDERS},
        "arms": {},
    }
    for arm in sorted({r["arm"] for r in items}):
        selected = [r for r in items if r["arm"] == arm]
        results["arms"][arm] = {
            label: summary([r for r in selected if v is None or r["expected_version"] == v])
            for label, v in (("all", None), ("history", 1), ("current", 2))
        }
        print(arm, results["arms"][arm]["all"])
    freeze(OUT / "items.json", encode(items))
    freeze(OUT / "result.json", encode(results))


if __name__ == "__main__":
    main()
