"""Evaluate explicit acronym links against whole-term matching on a separate revision pair."""

from __future__ import annotations

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path

if __package__:
    from benchmarks.exp9_corpus import BENCH, load
    from benchmarks.run_exp9_term_dependencies import compact, evaluate, source
else:
    from exp9_corpus import BENCH, load
    from run_exp9_term_dependencies import compact, evaluate, source

FIXTURE = BENCH / "fixtures/exp9-term-holdout-2026-12-12.json"


def acronym_declarations(term: str, rows: list[dict]) -> list[dict]:
    initials = "".join(word[0].upper() for word in term.split())
    if re.fullmatch(r"[A-Z]{2,12}", initials) is None:
        return []
    declaration = re.compile(rf"(?<!\w)(?i:{re.escape(term)})\s*\({initials}\)")
    return [source(row) for row in rows if declaration.search(compact(row["text"]))]


def evaluate_case(case: dict, old_rows: list[dict], new_rows: list[dict]) -> dict:
    term = case["term"]
    old_declarations = acronym_declarations(term, old_rows)
    new_declarations = acronym_declarations(term, new_rows)
    acronym = "".join(word[0].upper() for word in term.split())
    aliases = (acronym,) if old_declarations and new_declarations else ()
    literal = evaluate(case, old_rows, new_rows)
    expanded = evaluate(case, old_rows, new_rows, aliases=aliases)
    literal_rows = {row["order"]: row for row in literal["rows"]}
    expanded_rows = {row["order"]: row for row in expanded["rows"]}
    rows = []
    for order in sorted(literal_rows.keys() | expanded_rows.keys()):
        original = literal_rows.get(order, {})
        current = expanded_rows.get(order)
        if current is None:
            current = {**original, "refresh_dependency_metadata": False}
        rows.append({**current, "literal_refresh": original.get("refresh_dependency_metadata", False)})

    return {
        "id": case["id"],
        "definition": expanded["definition"],
        "aliases": list(aliases),
        "declarations": {"prior": old_declarations, "current": new_declarations},
        "literal": literal["counts"],
        "expanded": expanded["counts"],
        "rows": rows,
    }


def score_gate(results: list[dict], protocol: dict) -> dict:
    added_true = added_false = lost_true = unlabeled = 0
    for case in results:
        unlabeled += case["expanded"]["unlabeled_refreshes"]
        for row in case["rows"]:
            before, after = row["literal_refresh"], row["refresh_dependency_metadata"]
            added_true += after and not before and row["expected_change"] is True
            added_false += after and not before and row["expected_change"] is False
            lost_true += before and not after and row["expected_change"] is True
    return {
        "additional_true_positives": added_true,
        "additional_false_positives": added_false,
        "lost_true_positives": lost_true,
        "unlabeled_refreshes": unlabeled,
        "passed": (
            added_true >= protocol["minimum_extra_true_positives"]
            and added_false <= protocol["maximum_extra_false_positives"]
            and lost_true <= protocol["maximum_lost_true_positives"]
            and unlabeled <= protocol["maximum_unlabeled_refreshes"]
        ),
    }


def run(fixture: Path = FIXTURE) -> dict:
    raw = fixture.read_bytes()
    data = json.loads(raw)
    family = data["family"]
    old_rows, new_rows = load(family, 0), load(family, 1)
    cases = [evaluate_case(case, old_rows, new_rows) for case in data["cases"]]
    return {
        "schema_version": 1,
        "formal_truth": False,
        "family": family,
        "fixture_sha256": sha256(raw).hexdigest(),
        "protocol": data["protocol"],
        "gate": score_gate(cases, data["protocol"]),
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.fixture)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
