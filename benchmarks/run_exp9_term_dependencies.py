"""Measure a glossary dependency fingerprint separately from the body embedding input."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

if __package__:
    from benchmarks.exp9_corpus import BENCH, load
else:
    from exp9_corpus import BENCH, load

FIXTURE = BENCH / "fixtures/exp9-term-dependencies-2026-12-12.json"


def compact(text: str) -> str:
    return " ".join(text.split())


def definition_fingerprint(text: str) -> str:
    return sha256(compact(text).encode()).hexdigest()


def body_key(row: dict) -> tuple[str, str]:
    return row["modality"], row["text"]


def source(row: dict) -> dict:
    return {field: row[field] for field in ("order", "page", "section_path", "exact_hash")}


def definition(rows: dict[int, dict], pair: list[int], term: str) -> dict:
    label, body = (rows[order] for order in pair)
    if (
        compact(label["text"]).rstrip(":").casefold() != term
        or label["order"] >= body["order"]
        or label["section_path"] != body["section_path"]
    ):
        raise ValueError(f"Definition anchors do not identify {term!r}: {pair}")
    return body


def evaluate(
    case: dict, old_rows: list[dict], new_rows: list[dict], *, aliases: tuple[str, ...] = ()
) -> dict:
    term = case["term"]
    older = {row["order"]: row for row in old_rows}
    newer = {row["order"]: row for row in new_rows}
    old_definition = definition(older, case["old_definition"], term)
    new_definition = definition(newer, case["new_definition"], term)
    replacement = case.get("replacement", new_definition["text"])
    old_fingerprint = definition_fingerprint(old_definition["text"])
    new_fingerprint = definition_fingerprint(replacement)
    changed = old_fingerprint != new_fingerprint

    prior_by_body = defaultdict(list)
    for row in old_rows:
        prior_by_body[body_key(row)].append(row)
    mention = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
    alias_patterns = [re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)") for alias in aliases]
    mentions = {
        order for order, row in newer.items()
        if order not in case["new_definition"] and mention.search(compact(row["text"]))
    }
    alias_mentions = {
        order for order, row in newer.items()
        if order not in case["new_definition"]
        and any(pattern.search(compact(row["text"])) for pattern in alias_patterns)
    } if alias_patterns else set()
    dependencies = mentions | alias_mentions
    current_body_keys = {order: body_key(row) for order, row in newer.items()}
    current_body_keys[new_definition["order"]] = new_definition["modality"], replacement
    reusable = {
        order for order, key in current_body_keys.items() if key in prior_by_body
    }
    refresh = dependencies & reusable if changed else set()
    labels = {int(order): label for order, label in case["labels"].items()}
    eligible = labels.keys() & reusable
    gold = {order for order in eligible if labels[order][0]}
    flagged = refresh & eligible
    audited = sorted(refresh | labels.keys())

    return {
        "id": case["id"],
        "family": case["family"],
        "term": term,
        "revision": "controlled_replacement" if "replacement" in case else "published",
        "definition": {
            "old": source(old_definition),
            "new": source(new_definition),
            "old_fingerprint": old_fingerprint,
            "new_fingerprint": new_fingerprint,
            "fingerprint_changed": changed,
            "annotated_meaning_changed": case["expected_definition_change"],
            "body_input_changed": old_definition["text"] != replacement,
        },
        "counts": {
            "current_rows": len(new_rows),
            "reusable_body_rows": len(reusable),
            "reusable_mentions": len(mentions & reusable),
            "audited_reusable_rows": len(eligible),
            "audited_positive_rows": len(gold),
            "audited_non_reusable_rows": len(labels.keys() - reusable),
            "body_only_missed": len(gold),
            "dependency_true_positive": len(flagged & gold),
            "dependency_false_positive": len(flagged - gold),
            "dependency_missed": len(gold - flagged),
            "dependency_metadata_refreshes": len(refresh),
            "unlabeled_refreshes": len(refresh - labels.keys()),
            "additional_body_embedding_inputs": len(refresh - reusable),
        },
        "rows": [
            {
                **source(newer[order]),
                "prior_matching_orders": [
                    row["order"] for row in prior_by_body.get(current_body_keys[order], ())
                ],
                "body_reusable": order in reusable,
                "whole_term_mention": order in mentions,
                "prior_dependency_fingerprint": (
                    old_fingerprint if order in dependencies and order in reusable else None
                ),
                "current_dependency_fingerprint": (
                    new_fingerprint if order in dependencies else None
                ),
                "refresh_dependency_metadata": order in refresh,
                "expected_change": labels[order][0] if order in labels else None,
                "annotation": labels[order][1] if order in labels else None,
            }
            for order in audited
        ],
    }


def run(fixture: Path = FIXTURE) -> dict:
    raw = fixture.read_bytes()
    cases = json.loads(raw)["cases"]
    corpora = {
        family: (load(family, 0), load(family, 1))
        for family in sorted({case["family"] for case in cases})
    }
    return {
        "schema_version": 1,
        "formal_truth": False,
        "fixture_sha256": sha256(raw).hexdigest(),
        "scoring_unit": "case × annotated current row with a byte-identical prior body input",
        "embedding_model_calls": 0,
        "cases": [evaluate(case, *corpora[case["family"]]) for case in cases],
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
