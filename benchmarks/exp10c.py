"""Freeze raw PEP revision pairs for an isolated structural AI trial."""

import hashlib
import json
import random
from datetime import datetime

from benchmarks.exp10b import freeze
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode

ROOT = BASE / "datasets/exp10c"
OUT = BASE / "evidence/exp10c"
SOURCE = BASE / "fixtures/exp10c.json"
GUIDE = BASE.parent / "docs/EXP10C_ANNOTATION.md"


def build():
    files = {"sources.json": SOURCE.read_bytes(), "instructions.md": GUIDE.read_bytes()}
    qs = {}
    families = set()
    for f in json.loads(files["sources.json"])["families"]:
        old, new = f["versions"]
        times = [datetime.fromisoformat(v["recorded"]) for v in (old, new)]
        if old["blob"] != f["parent_blob"] or times[0] >= times[1]:
            raise ValueError("lineage")
        for v in (old, new):
            name = v["blob"] + ".raw"
            data = (ROOT / name).read_bytes()
            blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            if (blob, len(data), digest(data)) != (v["blob"], v["bytes"], v["sha256"]):
                raise ValueError(name)
            files[name] = data
        pep = int(f["path"].split("pep-")[-1].split(".")[0])
        if pep in families:
            raise ValueError("duplicate PEP")
        families.add(pep)
        key = f"pep-{pep:04d}"
        qs[key] = {"id": key, "path": f["path"], "target": f["target"]}
    return qs, files


def main():
    qs, files = build()
    OUT.mkdir(exist_ok=True)
    hashes = {k: digest(v) for k, v in files.items()}
    for role in ("A", "B"):
        folder = ROOT / role
        folder.mkdir(exist_ok=True)
        for k, v in files.items():
            freeze(folder / k, v)
        order = list(qs.values())
        random.Random(role + "10c").shuffle(order)
        freeze(folder / "questions.json", encode(order))
        hashes[role] = digest(encode(order))
    freeze(OUT / "freeze.json", encode(hashes))
    freeze(OUT / "questions.json", encode(list(qs.values())))


if __name__ == "__main__":
    main()
