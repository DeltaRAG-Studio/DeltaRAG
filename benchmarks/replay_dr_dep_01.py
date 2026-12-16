"""Check author Exp 9 archives without fitting or encoding anything. Run as a script."""

import json
from collections import Counter, defaultdict
from hashlib import sha256

import exp9_citation_budget as budget
import exp9_repeats_from_log as repeats
import run_exp9_decoupling as exp
import run_exp9_term_dependencies as terms
import run_exp9_term_holdout as holdout

SEED = 20261212


def check(value, expected, label):
    if value != expected:
        raise ValueError(f"Archive mismatch: {label}")


def verify_terms(module, name, size):
    result = module.run()
    archive = exp.OUT.parent / f"exp9-term-{name}-2026-12-12/results.json"
    check(result["fixture_sha256"], sha256(module.FIXTURE.read_bytes()).hexdigest(), name)
    check(len({row["id"] for row in result["cases"]}), size, name)
    check(result, json.loads(archive.read_text()), name)
    counts = defaultdict(Counter)
    for row in result["cases"]:
        for key in ("counts",) if module is terms else ("literal", "expanded"):
            group = counts[row.get("revision", key)]
            group["cases"] += 1
            for metric in ("true_positive", "false_positive", "missed"):
                group[metric] += row[key]["dependency_" + metric]
    print(name, result["fixture_sha256"], json.dumps(counts, sort_keys=True))


def verify_family(family):
    name = family["family"]
    chunks = exp.exp9_corpus.load(name, 1)
    check(len(chunks), family["chunks"], name)
    for position, chunk in enumerate(chunks):
        chunk["key"] = f"{position:06d}:{(chunk.get('exact_hash') or '')[:12]}"
    queries = exp.build_queries(chunks, limit=120, seed=SEED)
    check(
        {kind: len(queries[kind]) for kind in ("structural", "content")},
        family["queries"],
        name + ": query counts",
    )
    mutations = exp.exp9_mutations.apply_all(chunks, exp.ARM_COMPONENTS, SEED)
    check(len(family["mutations"]), 8, name)
    for mutation, record in zip(mutations, family["mutations"], strict=True):
        if not mutation.chunks:
            check(record, {"kind": mutation.kind, "skipped": mutation.notes.get("skipped")}, name)
            continue
        check(set(record["per_arm"]), set("ABCDE"), name)
        generated = {**mutation.as_dict(), "purpose": exp.exp9_mutations.PURPOSE[mutation.kind]}
        check(
            generated,
            {k: v for k, v in record.items() if k != "per_arm"},
            name + ": " + mutation.kind,
        )
    print(name, len(chunks), family["queries"], "mutation manifests match")


def main():
    verify_terms(terms, "dependencies", 5)
    verify_terms(holdout, "holdout", 4)
    check(
        budget.analyse(json.loads(budget.SOURCE.read_text())),
        json.loads((budget.OUT / "budget.json").read_text()),
        "citation budget",
    )
    timing = exp.OUT.parent / "exp9-timing-repeats-2026-12-12"
    rounds, meta = repeats.parse(timing / "run.log")
    reconstructed = repeats.build(rounds, meta)
    # The bootstrap uses hash(family), which varies across Python processes.
    # Compare underlying measurements, not seeded intervals or wall-clock time.
    check(
        reconstructed["rounds"],
        json.loads((timing / "repeats.json").read_text())["rounds"],
        "timing samples",
    )
    print("Citation budget and", len(rounds), "logged arm measurements match")
    archive = json.loads((exp.OUT / "decoupling.json").read_text())
    manifest = json.loads((exp.exp9_corpus.OUT / "manifest.json").read_text())
    families = [
        json.loads((exp.OUT / f"partial-{m['family']}.json").read_text())
        for m in manifest["families"]
    ]
    check(len(families), 4, "families")
    check(families, archive["families"], "partial results")
    for family in families:
        verify_family(family)
    expected = archive["summary"]
    expected.pop("wall_seconds")
    result = exp.summarise(families, expected["embedding"])
    check(result, expected, "frozen aggregation")
    print(
        "Frozen Recall@4 (no new embeddings):",
        {arm: stats["recall_at_4"] for arm, stats in result["retrieval"].items()},
    )


if __name__ == "__main__":
    main()
