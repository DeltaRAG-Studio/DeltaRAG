"""Audit the existing development corpus before collecting an independent LivingDocBench holdout."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from livingdocbench_registry import (
    BENCHMARKS,
    CATALOG,
    DATASETS,
    digest,
    load_catalog,
    verify_local,
)
from livingdocbench_v2 import edgar_clock, sha256_file, verify_pair

OBSERVATION = BENCHMARKS / "evidence/livingdocbench-v2-sec-2026-12-09/observation.json"
ADMITTED = BENCHMARKS / "fixtures/livingdocbench-v2-sec-admitted-2026-12-09.json"


def accession_pair(filings: dict) -> tuple[str, str]:
    return filings["original"]["accession"], filings["amendment"]["accession"]


def audit_filing(root: Path, filing: dict) -> list[str]:
    path = root / filing["path"]
    failures = []
    if not path.is_file():
        failures.append("missing")
    elif path.stat().st_size != filing["bytes"] or sha256_file(path) != filing["sha256"]:
        failures.append("byte_mismatch")
    if edgar_clock(filing["filing_date"], filing["acceptance_utc"]) != {
        field: filing.get(field)
        for field in ("filing_date", "acceptance_utc", "clock", "pdf_moddate_used")
    }:
        failures.append("clock_mismatch")
    return failures


def audit_sec(root: Path, observation: dict, admitted: dict) -> dict:
    registered = {accession_pair(pair): pair for pair in admitted["pairs"]}
    seen = set()
    rows = []
    for company in observation["companies"]:
        for pair in company["pairs"]:
            filings = pair["filings"]
            accessions = accession_pair(filings)
            if accessions in seen:
                raise ValueError(f"Duplicate accession pair: {accessions}")
            seen.add(accessions)
            failures = {
                role: audit_filing(root, filing) for role, filing in filings.items()
            }
            original_time, amendment_time = (
                datetime.fromisoformat(filings[role]["acceptance_utc"])
                for role in ("original", "amendment")
            )
            if original_time >= amendment_time:
                failures.setdefault("pair", []).append("acceptance_order")
            existing = registered.get(accessions)
            if existing:
                fact_error = verify_pair(root, existing)
                if fact_error:
                    failures.setdefault("pair", []).append(fact_error)
            shortlist = (
                existing is None and pair["classification"] == "financial_restatement"
                and not any(failures.values())
            )
            rows.append({
                "cik": company["cik"], "report_date": pair["report_date"],
                "accessions": list(accessions), "classification": pair["classification"],
                "prior_pilot": existing is not None, "recheck_shortlist": shortlist,
                "source_audit_failures": {role: errors for role, errors in failures.items() if errors},
            })
    if registered.keys() - seen:
        raise ValueError("Existing pilot registration is missing from prior observations")
    return {
        "pairs_seen": len(rows), "source_verified_pairs": sum(
            not row["source_audit_failures"] for row in rows
        ),
        "existing_pilot_pairs": len(registered),
        "recheck_shortlist_pairs": sum(row["recheck_shortlist"] for row in rows),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    pdf = verify_local(load_catalog(CATALOG), args.datasets)
    sec = audit_sec(
        args.datasets.parent, json.loads(OBSERVATION.read_bytes()), json.loads(ADMITTED.read_bytes())
    )
    ok = pdf["ok"] and sec["source_verified_pairs"] == sec["pairs_seen"]
    result = {
        "schema_version": 1, "experiment": "Exp 10 LivingDocBench holdout preflight",
        "status": "development_sources_verified" if ok else "source_verification_failed",
        "formal_truth": False, "admitted_holdout_families": 0,
        "inputs_sha256": {path.name: digest(path) for path in (CATALOG, OBSERVATION, ADMITTED)},
        "existing_pdf_development_corpus": pdf, "existing_sec_development_corpus": sec,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(result["status"])
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
