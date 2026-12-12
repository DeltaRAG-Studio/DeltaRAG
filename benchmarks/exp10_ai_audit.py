"""Verify third-party AI decisions against frozen dates and source lines."""

import json
from collections import Counter
from datetime import datetime

from benchmarks.exp10_review import LOCK, agreement, validate
from benchmarks.prepare_exp10_lifecycle import REPORT, ROOT, SOURCE, digest, encode, prepare


def main():
    manifest = json.loads(SOURCE.read_bytes())
    questions, changes, files = prepare(manifest, ROOT)
    families = {f["path"]: f["versions"] for f in manifest["families"]}
    evidence = {(c["path"], c["cycle"]): c["source_lines"] for c in changes}
    labels = []
    hashes = {}
    for role in ("A", "B"):
        record = json.loads((LOCK / f"{role}.json").read_bytes())
        data = record["raw"].encode()
        hashes[role] = digest(data)
        if hashes[role] != record["sha256"]:
            raise ValueError("raw submission changed")
        labels.append(validate(data, questions))
    raw = (LOCK / "decisions.jsonl").read_bytes()
    hashes["decisions"] = digest(raw)
    final = validate(raw, questions)
    stats = agreement(*labels)
    if stats != json.loads((LOCK / "agreement.json").read_bytes()):
        raise ValueError("agreement changed")
    counts = Counter()
    for q in questions:
        row = final[q["id"]]
        versions = families[q["path"]]
        locs = evidence[q["path"], q["cycle"]]
        idx = int(
            datetime.fromisoformat(q["known_at"]) >= datetime.fromisoformat(versions[1]["recorded"])
        )
        sides = [row["before"], row["after"]]
        for i, (v, loc, s) in enumerate(zip(versions, locs, sides, strict=True)):
            lines = files[v["blob"] + ".md"].decode().splitlines()

            def field(name, lines=lines, loc=loc):
                return lines[loc[name] - 1].split(":", 1)[1].split("#")[0].strip().strip("\"'")

            if (
                s["lines"] != [loc[k] for k in ("releaseCycle", "releaseDate", "eol")]
                or s["ref"] != v["ref"]
                or s["value"] != field("eol")
                or s["valid_from"] != field("releaseDate")
                or s["valid_to"] != field("eol")
                or s["known_from"] != v["recorded"]
                or s["known_to"] != (None if i else versions[1]["recorded"])
            ):
                raise ValueError((q["id"], i, "source conflict"))
        target, other = sides[idx], sides[1 - idx]
        if (
            row["version"] != target["ref"]
            or row["change_type"] != "modified"
            or row["forbidden"] != {"ref": other["ref"], "value": other["value"]}
            or row["visible"] != (target["valid_from"] <= q["valid_at"] < target["valid_to"])
        ):
            raise ValueError((q["id"], "decision conflict"))
        counts[str(row["visible"])] += 1
    items = stats.pop("items")
    for submission in labels:
        for row in submission.values():
            cycle = row["cycle"]
            quoted = f"releases[releaseCycle={json.dumps(cycle)}].eol"
            for side in ("before", "after"):
                if row[side]["section"] == f"releases[releaseCycle={cycle}].eol":
                    row[side]["section"] = quoted
    diagnostic = agreement(*labels)
    for item, normalized in zip(items, diagnostic["items"], strict=True):
        item["quote_normalized_f1"] = normalized["citation_f1"]
        item["remaining_differences"] = normalized["differences"]
    (LOCK / "diagnostic.json").write_bytes(encode(items))
    stats.update(
        trial="AI only",
        posthoc_quote_normalized_f1=diagnostic["citation_macro_f1"],
        posthoc_remaining_disagreements=sum(bool(i["remaining_differences"]) for i in items),
        strict_citation_gate_passed=stats["citation_macro_f1"] >= 0.85,
        hashes=hashes,
        classes=counts,
        differences=Counter(k for r in items for k in r["differences"]),
        change_n=len(changes),
        change_kappa=None,
        source_verified=len(final),
        query_sha256=digest(encode(questions)),
    )
    dest = REPORT / "ai-trial.json"
    if dest.exists() and dest.read_bytes() != encode(stats):
        raise ValueError("trial already frozen")
    dest.write_bytes(encode(stats))
    print(stats)


if __name__ == "__main__":
    main()
