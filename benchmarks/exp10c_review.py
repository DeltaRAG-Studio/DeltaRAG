"""AI-only comparison of locked PEP submissions and adjudication verification."""

import json
import re
from collections import Counter
from datetime import datetime

from benchmarks.exp10b import freeze
from benchmarks.exp10b_review import metric
from benchmarks.exp10c import OUT, ROOT, SOURCE, build
from benchmarks.prepare_exp10_lifecycle import digest, encode

FIELDS = (
    "kind",
    "before",
    "after",
    "known_from",
    "known_change",
    "resolution",
    "resolution_line",
    "effective",
    "effective_line",
)


def dated(lines, pattern):
    hits = []
    for n, line in enumerate(lines, 1):
        match = re.match(pattern + r"(\d{2}-[A-Za-z]{3}-\d{4})", line)
        if match:
            hits.append((datetime.strptime(match[1], "%d-%b-%Y").date().isoformat(), n))
    if len(hits) > 1:
        raise ValueError("ambiguous date")
    return hits[0] if hits else (None, None)


def verify_decision(r, f, files):
    old, new = f["versions"]
    if (r["known_from"], r["known_change"]) != (old["recorded"], new["recorded"]):
        raise ValueError("clock mismatch")
    texts = []
    for key, v in zip(("before", "after"), (old, new), strict=True):
        lines = files[v["blob"] + ".raw"].decode().splitlines()
        texts.append(lines)
        s = r[key]
        if key == "after" and r["kind"] == "removed":
            if s is not None:
                raise ValueError("deleted side")
            continue
        n = s["line"]
        if (
            not 1 <= n <= len(lines)
            or s["ref"] != v["ref"]
            or lines[n - 1].strip() != s["text"]
            or (key == "before" and n != f["target"])
        ):
            raise ValueError("locator mismatch")
    left = r["before"]["text"]
    right = r["after"]["text"] if r["after"] else None
    if r["kind"] == "removed" and texts[0].count(left) <= texts[1].count(left):
        raise ValueError("missing deletion evidence")
    if r["kind"] == "moved":
        anchors = []
        for lines, side in zip(texts, ("before", "after"), strict=True):
            n = r[side]["line"]
            anchors.append(
                {
                    h
                    for i, h in enumerate(lines[: n - 1])
                    if h and lines[i + 1].startswith("====") and len(set(lines[i + 1])) == 1
                }
            )
        if not any(h in texts[0] and h in texts[1] for h in anchors[0] ^ anchors[1]):
            raise ValueError("no relative order change")
    if r["kind"] == "moved" and left != right:
        raise ValueError("moved heading mismatch")
    if r["kind"] == "renamed" and left == right:
        raise ValueError("unchanged heading")
    withdrawn = left.startswith("Status:") and right == "Status: Withdrawn"
    if withdrawn != (r["kind"] == "withdrawn"):
        raise ValueError("status mismatch")
    for field, pattern in (
        ("resolution", r"Resolution: `"),
        ("effective", r"This PEP has been withdrawn as of "),
    ):
        expected = dated(texts[1], pattern) if withdrawn else (None, None)
        if (r[field], r[field + "_line"]) != expected:
            raise ValueError("unsupported date")


def read(data, qs):
    result = {}
    for row in json.loads(data):
        key = row["id"]
        if (
            key in result
            or any(row[k] != v for k, v in qs[key].items())
            or not row["reason"].strip()
        ):
            raise ValueError("invalid question")
        if row["kind"] not in {"withdrawn", "removed", "moved", "renamed", "unchanged"}:
            raise ValueError("kind")
        result[key] = {k: row[k] for k in FIELDS}
    if result.keys() != qs.keys():
        raise ValueError("incomplete")
    return result


def citations(row):
    return {
        (side, r["ref"], r["line"], r["text"]) for side in ("before", "after") if (r := row[side])
    }


def main():
    qs, files = build()
    checks = json.loads((OUT / "freeze.json").read_bytes())
    locked = ROOT / "locked"
    locked.mkdir(exist_ok=True)
    labels = []
    hashes = {}
    for role in ("A", "B"):
        folder = ROOT / role
        if (
            any(digest(v) != checks[k] or (folder / k).read_bytes() != v for k, v in files.items())
            or digest((folder / "questions.json").read_bytes()) != checks[role]
        ):
            raise ValueError("packet changed")
        data = (folder / "submission.json").read_bytes()
        labels.append(read(data, qs))
        freeze(locked / (role + ".json"), data)
        hashes[role] = digest(data)
    a, b = labels
    items = []
    for k in qs:
        x, y = citations(a[k]), citations(b[k])
        items.append(
            {
                "id": k,
                "differences": [f for f in FIELDS if a[k][f] != b[k][f]],
                "citation_f1": 2 * len(x & y) / (len(x) + len(y)),
            }
        )
    stats = {
        "trial": "AI only",
        "formal_evaluation_allowed": False,
        "sha256": hashes,
        "change_type": metric([(a[k]["kind"], b[k]["kind"]) for k in qs]),
        "citation_macro_f1": sum(x["citation_f1"] for x in items) / len(items),
        "disputed": sum(bool(i["differences"]) for i in items),
    }
    freeze(OUT / "agreement.json", encode({"items": items, **stats}))
    if (ROOT / "decisions.json").exists():
        data = (ROOT / "decisions.json").read_bytes()
        final = read(data, qs)
        sources = {f["path"]: f for f in json.loads(SOURCE.read_bytes())["families"]}
        for k, row in final.items():
            verify_decision(row, sources[qs[k]["path"]], files)
        freeze(locked / "decisions.json", data)
        hashes["decisions"] = digest(data)
        stats.update(
            changes=Counter(r["kind"] for r in final.values()),
            verified=len(final),
            explicit_effective=[k for k, r in final.items() if r["effective"]],
            resolution_dates=sum(bool(r["resolution"]) for r in final.values()),
        )
        freeze(OUT / "result.json", encode(stats))
    print(stats)


if __name__ == "__main__":
    main()
