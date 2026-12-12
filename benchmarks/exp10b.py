"""Freeze a separate AI-only lifecycle change trial."""

import json
import random
from datetime import date, datetime, timedelta

from benchmarks.prepare_exp10_lifecycle import BASE, SOURCE, digest, encode, verify

ROOT = BASE / "datasets/exp10b"
OUT = BASE / "evidence/exp10b"
MANIFEST = BASE / "fixtures/exp10b.json"
GUIDE = BASE.parent / "docs/EXP10B_ANNOTATION.md"


def freeze(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"frozen artifact changed: {path}")
    else:
        path.write_bytes(data)


def build():
    seen = {f["path"] for f in json.loads(SOURCE.read_bytes())["families"]}
    files = {"sources.json": MANIFEST.read_bytes(), "instructions.md": GUIDE.read_bytes()}
    queries = []
    rng = random.Random(1012)
    for f in json.loads(files["sources.json"])["families"]:
        path = f["path"]
        old, new = f["versions"]
        change = datetime.fromisoformat(new["recorded"])
        if (
            path in seen
            or old["blob"] != f["parent_blob"]
            or datetime.fromisoformat(old["recorded"]) >= change - timedelta(seconds=1)
        ):
            raise ValueError(path)
        seen.add(path)
        tables = []
        for v in (old, new):
            name = v["blob"] + ".md"
            files[name] = (ROOT / name).read_bytes()
            tables.append(verify(files[name], v))
        a, b = tables
        for cycle, (start, end, _) in sorted(b.items()):
            prev = a.get(cycle)
            if prev and (prev[0] != start or prev[1] == end):
                continue
            if type(start) is not date or not all(
                type(d) is date and start < d for d in ([end, prev[1]] if prev else [end])
            ):
                continue
            day = end - timedelta(days=rng.randrange(2))
            clock = change - timedelta(seconds=rng.randrange(2))
            q = {
                "path": path,
                "cycle": cycle,
                "known_at": clock.isoformat(),
                "valid_at": day.isoformat(),
            }
            q["id"] = digest(encode(q))[:16]
            queries.append(q)
    return queries, files


def main():
    queries, files = build()
    OUT.mkdir(exist_ok=True)
    hashes = {k: digest(v) for k, v in files.items()}
    for role in ("A", "B"):
        folder = ROOT / role
        folder.mkdir(exist_ok=True)
        for k, v in files.items():
            freeze(folder / k, v)
        order = queries.copy()
        random.Random(role + "10b").shuffle(order)
        freeze(folder / "questions.json", encode(order))
        hashes[role] = digest(encode(order))
    freeze(OUT / "freeze.json", encode(hashes))
    freeze(OUT / "questions.json", encode(queries))
    print(len(queries))


if __name__ == "__main__":
    main()
