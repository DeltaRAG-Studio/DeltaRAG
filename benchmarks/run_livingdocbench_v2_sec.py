"""Download pinned SEC 10-K / 10-K/A primaries and record EDGAR clocks.

The CIK list is the companies whose 2024–2026 10-K/A filings matched the
non-reliance phrase in EDGAR full-text search on 2026-12-09. Download does
not admit a pair. Admission is a later text check in livingdocbench_v2.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

BENCH = Path(__file__).resolve().parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from livingdocbench_v2 import (
    archive_url,
    classify_amendment,
    edgar_clock,
    pair_filings,
    sha256_file,
)

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "benchmarks/evidence/livingdocbench-v2-sec-2026-12-09"
DEFAULT_STORE = REPO / "benchmarks/datasets/livingdocbench-v2/sec"
UA = "DeltaRAG Research admin@deltarag.local"
# Operating-company CIKs from that search, plus ADTRAN's inventory restatement.
CIKS = (
    "0000926282",
    "0001612630",
    "0001782754",
    "0000063330",
    "0001706524",
    "0001417926",
    "0001101680",
    "0001964979",
)


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read()


def _submissions(cik: str) -> dict:
    body = _get(f"https://data.sec.gov/submissions/CIK{cik}.json")
    time.sleep(0.2)
    return json.loads(body)


def _rows(payload: dict) -> list[dict[str, str]]:
    recent = payload["filings"]["recent"]
    rows = []
    for index, form in enumerate(recent["form"]):
        if form not in {"10-K", "10-K/A"}:
            continue
        rows.append(
            {
                "form": form,
                "filingDate": recent["filingDate"][index],
                "reportDate": recent["reportDate"][index],
                "accessionNumber": recent["accessionNumber"][index],
                "acceptanceDateTime": recent["acceptanceDateTime"][index],
                "primaryDocument": recent["primaryDocument"][index],
            }
        )
    return rows


def _save(url: str, path: Path) -> str:
    if path.is_file() and path.stat().st_size > 0:
        return sha256_file(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_get(url))
    time.sleep(0.2)
    return sha256_file(path)


def collect(store: Path, output: Path) -> dict:
    companies = []
    for cik in CIKS:
      try:
        payload = _submissions(cik)
        pairs = []
        for pair in pair_filings(_rows(payload)):
            amendment = pair["amendments"][-1]
            original = pair["original"]
            slug = f"{int(cik)}-{pair['report_date']}"
            saved = {}
            texts = {}
            for role, filing in (("original", original), ("amendment", amendment)):
                url = archive_url(cik, filing["accessionNumber"], filing["primaryDocument"])
                suffix = Path(filing["primaryDocument"]).suffix.lower() or ".bin"
                path = store / f"{slug}-{role}{suffix}"
                digest = _save(url, path)
                text = path.read_text(errors="replace")
                texts[role] = text
                saved[role] = {
                    "form": filing["form"],
                    "accession": filing["accessionNumber"],
                    "primary_document": filing["primaryDocument"],
                    "source_url": url,
                    "path": str(path.relative_to(store.parents[2])),
                    "sha256": digest,
                    "bytes": path.stat().st_size,
                    **edgar_clock(filing["filingDate"], filing["acceptanceDateTime"]),
                }
            window = visible_window(texts["amendment"])
            pairs.append(
                {
                    "report_date": pair["report_date"],
                    "classification": classify_amendment(texts["amendment"]),
                    "amendment_window": window,
                    "filings": saved,
                }
            )
        companies.append({"cik": payload["cik"], "name": payload["name"], "pairs": pairs})
        print(f"cik {cik} pairs={len(pairs)}", flush=True)
      except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        companies.append({"cik": cik, "name": "", "pairs": [], "error": f"{type(exc).__name__}: {exc}"[:300]})
        print(f"cik {cik} skipped {type(exc).__name__}", flush=True)
      _write(output, _record(companies))
    return _record(companies)


def _record(companies: list[dict]) -> dict:
    return {
        "schema_version": 1,
        "formal_truth": False,
        "blind_review_admission": False,
        "clock_note": (
            "acceptance_utc is data.sec.gov acceptanceDateTime. "
            "filing_date is the EDGAR filing calendar day. "
            "Neither is a dissemination time or a PDF ModDate."
        ),
        "companies": companies,
    }


def _write(output: Path, record: dict) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "observation.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")


def visible_window(raw: str) -> str:
    from livingdocbench_v2 import visible_text

    text = visible_text(raw)
    folded = text.casefold()
    for needle in ("explanatory note", "no longer be relied upon", "restatement"):
        at = folded.find(needle)
        if at >= 0:
            return text[max(0, at - 80) : at + 700]
    return text[:700]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    record = collect(args.store, args.output)
    path = args.output / "observation.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    marked = sum(
        pair["classification"] == "financial_restatement"
        for company in record["companies"]
        for pair in company["pairs"]
    )
    print(f"SEC_V2_OBSERVED companies={len(record['companies'])} marked={marked}", flush=True)


if __name__ == "__main__":
    main()
