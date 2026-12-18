"""Optional, offline import of #74 and #75 evidence. No predictions or re-labelling."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

PINNED = {
    "requests.tsv": "3b576f04306bf51ffdd4a4e3ede68f6ce9d504e0db209fc029f4c6432b049a14",
    "references.tsv": "b8713cb241ae2ff8f243b890c511ea22d2ed948ee02ed6aa00d86fd969de54ee",
    "windows.json": "c28fef561484fb03f8b0d2c438b7be5215d941e5524cb9ed7d345c64561c8677",
    "features.jsonl": "b64bdd8826334b4a2f3e2ab08bf35237edc466b44970c6c7eec577f7c246b2fe",
    "votes.tsv": "9a6d41a400755bd8edda6bca626c6c65b52ca8d3206bf3a64ad0b42e2bdcd1cf",
    "packets.json": "8282688af23905ab17cf3868f49f2e68f4ec453554d94527954df168c81fe6d1",
}


def frozen(path):
    content = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(content).hexdigest() != PINNED[path.name]:
        raise ValueError(f"unexpected snapshot: {path.name}")
    return content.decode("utf-8")


def table(path):
    return csv.DictReader(io.StringIO(frozen(path)), delimiter="\t")


def delta(values):
    if not all(values):
        return "missing"
    return "same" if values[0] == values[1] else "changed"


def candidate(req, pair):
    old, new = pair
    if old["doc"] != new["doc"]:
        raise ValueError("source changed across the frozen pair")
    clauses = [s["clauses"].get(req["clause"], {}) for s in pair]
    return {
        "doc": old["doc"],
        "dates": [old["start"], new["start"]],
        "body": delta([c.get("body") for c in clauses]),
        "field": delta([c.get("fields", {}).get(req["slot"]) for c in clauses]),
    }


def observations(c, d, archive):
    windows = json.loads(frozen(c / "windows.json"))
    for row in table(c / "requests.tsv"):
        uid, event, paragraph = (row.pop(k) for k in ("id", "event", "paragraph"))
        yield {
            "id": uid,
            "pool": "02C",
            "task": event + ":" + paragraph,
            "origin": "archived",
            "request": row,
            "candidates": [candidate(row, windows[event]["pair"])],
        }
    # Only reconstructed A sentences already public in #75, never archived originals.
    texts = {r["id"]: r["a"] for r in json.loads(frozen(archive)) if r["origin"] == "constructed"}
    for line in frozen(d / "features.jsonl").splitlines():
        r = json.loads(line)
        uid, req = r["id"], r["request"]
        yield {
            "id": uid,
            "pool": "02D",
            "task": uid,
            "origin": r["origin"],
            "request": req,
            "candidates": [candidate(req, pair) for pair in r["pairs"]],
            "sentence": texts.get(uid, ""),
        }


def references(c, d):
    for row in table(c / "references.tsv"):
        yield row["id"], row["label"], 1 if row["label"] in ("changed", "equivalent") else "-"
    for row in table(d / "votes.tsv"):
        conflict = row["old56"] != row["old61"] or row["pair56"] != row["pair61"]
        if conflict != (row["decision62"] != "."):
            raise ValueError("ballot mismatch")
        code = row["decision62"] if conflict else row["pair56"]
        category = {
            "C": "changed",
            "E": "equivalent",
            "?": "unknown",
            "-": "pinned" if code[0] == "P" else "outside",
        }
        yield row["id"], category[code[-1]], code[1] if code[-1] in "CE" else "-"


def prepare(c, d, archive, out):
    inputs = list(observations(c, d, archive))
    labels = list(references(c, d))
    if (
        len(inputs) != 109
        or len(labels) != 109
        or len({r["id"] for r in inputs} & {r[0] for r in labels}) != 109
    ):
        raise ValueError("unpaired inputs")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "inputs.jsonl").open("w", encoding="utf-8") as f:
        for r in inputs:
            print(json.dumps(r, ensure_ascii=False, sort_keys=True), file=f)
    with (out / "references.tsv").open("w", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(["id", "label", "source"])
        writer.writerows(labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("evidence_c", "evidence_d", "packets", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    prepare(args.evidence_c, args.evidence_d, args.packets, args.out)
