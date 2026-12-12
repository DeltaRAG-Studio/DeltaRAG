"""Check every returned record against both raw versions, including distractors."""

import json
from collections import Counter
from datetime import date

from benchmarks.exp10b import freeze
from benchmarks.exp10d_blind import OUT, ROOT
from benchmarks.prepare_exp10_lifecycle import BASE, digest, encode, verify


def main():
    tables = {}
    for name, folder in (("exp10-lifecycle", "exp10"), ("exp10b", "exp10b")):
        families = json.loads((BASE / "fixtures" / f"{name}.json").read_bytes())["families"]
        for f in families:
            for idx, v in enumerate(f["versions"], 1):
                raw = (BASE / "datasets" / folder / (v["blob"] + ".md")).read_bytes()
                rows = verify(raw, v)
                tables[f["path"], idx] = {
                    "Record: " + json.dumps([c, str(a), str(b)]): loc
                    for c, (a, b, loc) in rows.items()
                    if isinstance(a, date) and isinstance(b, date)
                }
    data = (ROOT / "raw.json").read_bytes()
    if digest(data) != json.loads((OUT / "mask.json").read_bytes())["raw"]:
        raise ValueError("retrieval drift")
    totals = {arm: Counter() for arm in ("pit", "latest")}
    details = []
    items = json.loads((OUT / "items.json").read_bytes())
    for r, item in zip(json.loads(data)["rows"], items, strict=True):
        if (r["id"], r["arm"]) != (item["id"], item["arm"]):
            raise ValueError("row mismatch")
        expected = item["expected_version"]
        path = item["path"]
        counts = totals[r["arm"]]
        hits = []
        for h in r["hits"]:
            text = h["text"].strip()
            present = [v for v in (1, 2) if text in tables[path, v]]
            counts["hits"] += 1
            counts["not_in_expected_snapshot"] += int(expected not in present)
            counts["not_in_cited_snapshot"] += int(h["version"] not in present)
            if h["version"] != expected:
                counts["version_mismatch"] += 1
                counts["identical_across_versions"] += int(len(present) == 2)
            hits.append(
                {
                    "version": h["version"],
                    "present": present,
                    "section": h["section"],
                    "score": h["score"],
                }
            )
        details.append({"id": r["id"], "arm": r["arm"], "hits": hits})
    print(totals)
    freeze(OUT / "snapshot-audit.json", encode({"totals": totals, "rows": details}))


if __name__ == "__main__":
    main()
