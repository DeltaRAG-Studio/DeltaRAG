"""Lock AI trial returns, compare unmodified labels and verify adjudication."""

import json
from collections import Counter
from datetime import datetime

from benchmarks.exp10b import MANIFEST, OUT, ROOT, build, freeze
from benchmarks.prepare_exp10_lifecycle import digest, encode, verify

FIELDS = ("before", "after", "visible", "version", "change_type")


def index(data, questions):
    rows = {}
    for r in json.loads(data):
        key = r["id"]
        if key in rows or key not in questions or any(r[k] != v for k, v in questions[key].items()):
            raise ValueError("duplicate or changed question")
        if not str(r.get("reason") or "").strip() or (
            r["visible"] is not None and type(r["visible"]) is not bool
        ):
            raise ValueError("missing rationale or invalid status")
        rows[key] = r
    if rows.keys() != questions.keys():
        raise ValueError("missing answers")
    return rows


def metric(pairs):
    a, b = map(Counter, zip(*pairs, strict=True))
    n = len(pairs)
    hits = sum(x == y for x, y in pairs)
    chance = sum(a[k] * b[k] for k in a)
    return {
        "n": n,
        "matches": hits,
        "agreement": hits / n,
        "kappa": (hits * n - chance) / (n * n - chance) if chance != n * n else None,
    }


def citations(r):
    return {
        (side, s["ref"], s["section"], tuple(s["lines"]))
        for side in ("before", "after")
        if (s := r[side]) is not None
    }


def compare(a, b):
    items = []
    for k, x in a.items():
        y = b[k]
        left, right = citations(x), citations(y)
        size = len(left) + len(right)
        items.append(
            {
                "id": k,
                "differences": [f for f in FIELDS if x[f] != y[f]],
                "citation_f1": 2 * len(left & right) / size if size else 1,
            }
        )
    return {
        "items": items,
        "citation_macro_f1": sum(i["citation_f1"] for i in items) / len(items),
        **{
            field: metric([(a[k][field], b[k][field]) for k in a])
            for field in ("visible", "change_type")
        },
    }


def check(rows, files):
    sources = {f["path"]: f["versions"] for f in json.loads(MANIFEST.read_bytes())["families"]}
    tables = {v["blob"]: verify(files[v["blob"] + ".md"], v) for vs in sources.values() for v in vs}
    for key, r in rows.items():
        vs = sources[r["path"]]
        cycle = r["cycle"]
        sides = []
        for i, v in enumerate(vs):
            entry = tables[v["blob"]].get(cycle)
            if not entry:
                sides.append(None)
                continue
            start, end, loc = entry
            sides.append(
                {
                    "ref": v["ref"],
                    "section": f"releases[releaseCycle={json.dumps(cycle)}].eol",
                    "lines": [loc[k] for k in ("releaseCycle", "releaseDate", "eol")],
                    "valid_from": str(start),
                    "valid_to": str(end),
                    "known_from": v["recorded"],
                    "known_to": None if i else vs[1]["recorded"],
                }
            )
        idx = int(
            datetime.fromisoformat(r["known_at"]) >= datetime.fromisoformat(vs[1]["recorded"])
        )
        s = sides[idx]
        visible = None if s is None else s["valid_from"] <= r["valid_at"] < s["valid_to"]
        expected = (*sides, visible, vs[idx]["ref"], "added" if sides[0] is None else "modified")
        if tuple(r[f] for f in FIELDS) != expected:
            raise ValueError((key, "decision disagrees with source"))


def main():
    qs, files = build()
    questions = {q["id"]: q for q in qs}
    hashes = json.loads((OUT / "freeze.json").read_bytes())
    if len(questions) != len(qs) or encode(qs) != (OUT / "questions.json").read_bytes():
        raise ValueError("question drift")
    locked = ROOT / "locked"
    locked.mkdir(exist_ok=True)
    labels = []
    checksums = {}
    for role in ("A", "B"):
        folder = ROOT / role
        if digest((folder / "questions.json").read_bytes()) != hashes[role] or any(
            digest(v) != hashes[k] or (folder / k).read_bytes() != v for k, v in files.items()
        ):
            raise ValueError("packet drift")
        data = (folder / "submission.json").read_bytes()
        labels.append(index(data, questions))
        freeze(locked / (role + ".json"), data)
        checksums[role] = digest(data)
    results = compare(*labels)
    freeze(OUT / "agreement.json", encode(results))
    items = results.pop("items")
    results.update(
        disputed=sum(bool(i["differences"]) for i in items),
        formal_evaluation_allowed=False,
        trial="AI only",
        sha256=checksums,
    )
    path = ROOT / "decisions.json"
    if path.exists():
        data = path.read_bytes()
        final = index(data, questions)
        check(final, files)
        freeze(locked / "decisions.json", data)
        checksums["decisions"] = digest(data)
        results.update(
            source_verified=len(final),
            changes=Counter(r["change_type"] for r in final.values()),
            support=Counter(str(r["visible"]) for r in final.values()),
        )
        freeze(OUT / "result.json", encode(results))
    print(results)


if __name__ == "__main__":
    main()
