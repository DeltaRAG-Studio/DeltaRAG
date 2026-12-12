"""Coordinator-only collection and agreement checks. Never runs retrieval."""

import argparse
import json
from collections import Counter
from zipfile import ZIP_DEFLATED, ZipFile

from benchmarks.prepare_exp10_lifecycle import REPORT, ROOT, SOURCE, digest, encode, prepare

LOCK = ROOT / "ai-trial"
FIELDS = ("visible", "version", "before", "after", "change_type", "forbidden")


def validate(data, questions):
    expected = {q["id"]: q for q in questions}
    rows = {}
    for line in data.splitlines():
        r = json.loads(line)
        key = r["id"]
        if key in rows or key not in expected or any(r[k] != v for k, v in expected[key].items()):
            raise ValueError("duplicate, unknown or altered question")
        if not isinstance(r.get("reason"), str) or not r["reason"].strip():
            raise ValueError(f"{key}: missing rationale")
        if type(r["visible"]) is not bool or r["change_type"] not in {
            "added",
            "removed",
            "moved",
            "renamed",
            "modified",
            "unclear",
        }:
            raise ValueError(f"{key}: incomplete classification")
        for side in ("before", "after"):
            s = r[side]
            if (
                not isinstance(s, dict)
                or not all(
                    s.get(k)
                    for k in ("ref", "valid_from", "valid_to", "known_from", "section", "value")
                )
                or "known_to" not in s
            ):
                raise ValueError(f"{key}: missing evidence")
            if (
                not isinstance(s.get("lines"), list)
                or len(s["lines"]) != 3
                or not all(type(n) is int and n > 0 for n in s["lines"])
            ):
                raise ValueError(f"{key}: invalid locator")
        if (
            not r["version"]
            or not isinstance(r["forbidden"], dict)
            or not all(r["forbidden"].get(k) for k in ("ref", "value"))
        ):
            raise ValueError(f"{key}: missing version")
        rows[key] = r
    if rows.keys() != expected.keys():
        raise ValueError("missing questions")
    return rows


def agreement(a, b):
    n = len(a)
    left, right = (
        Counter(r["visible"] for r in a.values()),
        Counter(r["visible"] for r in b.values()),
    )
    observed = sum(a[k]["visible"] == b[k]["visible"] for k in a) / n
    chance = sum(left[x] * right[x] for x in left) / (n * n)

    def citations(r):
        return {
            (side, r[side]["ref"], r[side]["section"], tuple(r[side]["lines"]))
            for side in ("before", "after")
        }

    items = []
    for k, r in a.items():
        x, y = citations(r), citations(b[k])
        items.append(
            {
                "id": k,
                "differences": [f for f in FIELDS if r[f] != b[k][f]],
                "citation_f1": 2 * len(x & y) / (len(x) + len(y)),
            }
        )
    return {
        "n": n,
        "visibility_agreement": observed,
        "visibility_kappa": None if chance == 1 else (observed - chance) / (1 - chance),
        "citation_macro_f1": sum(i["citation_f1"] for i in items) / n,
        "items": items,
        "formal_evaluation_allowed": False,
        "blockers": ["change_stratum_under_20", "human_review_required"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", choices=["A", "B"])
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    manifest = json.loads(SOURCE.read_bytes())
    questions, audit, _ = prepare(manifest, ROOT)
    report = json.loads((REPORT / "audit.json").read_bytes())
    if (
        report["source_sha256"] != digest(SOURCE.read_bytes())
        or report["changes"] != audit
        or report["query_sha256"] != digest(encode(questions))
        or (REPORT / "questions.json").read_bytes() != encode(questions)
    ):
        raise ValueError("frozen corpus mismatch")
    LOCK.mkdir(mode=0o700, exist_ok=True)
    submissions = {}
    reviewers = set()
    for role in ("A", "B"):
        folder = ROOT / role
        archive = ROOT / f"Exp10-{role}.zip"
        for name, checksum in report[role].items():
            if digest((folder / name).read_bytes()) != checksum:
                raise ValueError("packet mismatch")
        if not archive.exists():
            with ZipFile(archive, "x", ZIP_DEFLATED) as z:
                for name in report[role]:
                    z.write(folder / name, name)
        with ZipFile(archive) as z:
            if sorted(z.namelist()) != sorted(report[role]) or any(
                digest(z.read(name)) != h for name, h in report[role].items()
            ):
                raise ValueError("archive mismatch")
        path = LOCK / f"{role}.json"
        if path.exists():
            record = json.loads(path.read_bytes())
            data = record["raw"].encode()
            if digest(data) != record["sha256"] or record["reviewer"] in reviewers:
                raise ValueError("invalid submission lock")
            reviewers.add(record["reviewer"])
            submissions[role] = validate(data, questions)
    if args.lock:
        reviewer = (args.reviewer or "").strip().casefold()
        if not reviewer or reviewer in reviewers:
            raise ValueError("distinct reviewer code required")
        data = (ROOT / args.lock / "submission.jsonl").read_bytes()
        submissions[args.lock] = validate(data, questions)
        path = LOCK / f"{args.lock}.json"
        with path.open("xb") as out:
            out.write(encode({"reviewer": reviewer, "raw": data.decode(), "sha256": digest(data)}))
        path.chmod(0o400)
    if len(submissions) == 2:
        result = agreement(submissions["A"], submissions["B"])
        (LOCK / "agreement.json").write_bytes(encode(result))
    print({"locked": sorted(submissions), "formal_evaluation_allowed": False})


if __name__ == "__main__":
    main()
