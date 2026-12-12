"""Mask retrieval outputs separately for each reviewer before scoring."""

import json
import secrets

from benchmarks.exp10b import freeze
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode

ROOT = BASE / "datasets/exp10d"
OUT = BASE / "evidence/exp10d"
GUIDE = BASE.parent / "docs/EXP10D_REVIEW.md"
ARMS = ("pit", "latest")


def questions():
    qs = {}
    for batch in ("exp10-lifecycle", "exp10b"):
        for q in json.loads((BASE / "evidence" / batch / "questions.json").read_bytes()):
            if q["id"] in qs:
                raise ValueError("duplicate id")
            qs[q["id"]] = q
    return qs


def main():
    qs = questions()
    raw = (ROOT / "raw.json").read_bytes()
    rows = json.loads(raw)["rows"]
    expected = {(k, arm) for k in qs for arm in ARMS}
    if len(rows) != len(expected) or {(r["id"], r["arm"]) for r in rows} != expected:
        raise ValueError("incomplete retrieval")
    OUT.mkdir(exist_ok=True)
    hashes = {
        "raw": digest(raw),
        "guide": digest(GUIDE.read_bytes()),
        "questions": digest(encode(qs)),
    }
    for role in "AB":
        folder = ROOT / role
        folder.mkdir(exist_ok=True)
        keyfile = ROOT / f"key-{role}.json"
        if not keyfile.exists():
            order = list(range(len(rows)))
            secrets.SystemRandom().shuffle(order)
            freeze(keyfile, encode([[secrets.token_hex(12), i] for i in order]))
        key = json.loads(keyfile.read_bytes())
        if sorted(i for _, i in key) != list(range(len(rows))) or len(dict(key)) != len(rows):
            raise ValueError("invalid permutation")
        packet = []
        for token, i in key:
            row = rows[i]
            q = qs[row["id"]]
            packet.append(
                {
                    "token": token,
                    "cycle": q["cycle"],
                    "valid_at": q["valid_at"],
                    "hits": [h["text"] for h in row["hits"]],
                }
            )
        freeze(folder / "packet.json", encode(packet))
        freeze(folder / "instructions.md", GUIDE.read_bytes())
        hashes[role] = digest(encode(packet))
        hashes["key-" + role] = digest(keyfile.read_bytes())
    freeze(OUT / "mask.json", encode(hashes))


if __name__ == "__main__":
    main()
