"""LivingDocBench v2 helpers for SEC 10-K and 10-K/A pairs.

A pair is admitted only when the amendment's own text marks a restatement
and a digit-bearing figure appears in that amendment and not in the original
10-K. EDGAR's acceptance timestamp is stored as published. PDF modification
times are not a clock.
"""

from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
_TAG = re.compile(r"<[^>]+>")
_DIGIT = re.compile(r"\d")
_MARKERS = (
    "no longer be relied upon",
    "restatement of previously issued",
    "have been restated",
    "financial statements have been restated",
    "restated to correct",
)


def visible_text(raw: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", raw)).split())


def classify_amendment(text: str) -> str:
    folded = visible_text(text).casefold()
    if any(marker in folded for marker in _MARKERS):
        return "financial_restatement"
    return "not_admitted"


def edgar_clock(filing_date: str, acceptance_utc: str) -> dict[str, str | bool]:
    if _DAY.fullmatch(filing_date) is None:
        raise ValueError("filing_date must be an EDGAR calendar day")
    if _UTC.fullmatch(acceptance_utc) is None:
        raise ValueError("acceptance must be the UTC timestamp published by data.sec.gov")
    return {
        "filing_date": filing_date,
        "acceptance_utc": acceptance_utc,
        "clock": "edgar_acceptance_utc",
        "pdf_moddate_used": False,
    }


def archive_url(cik: str, accession: str, primary_document: str) -> str:
    if not cik.isdigit() or int(cik) <= 0:
        raise ValueError("cik must be digits")
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        raise ValueError("accession must be the dashed EDGAR number")
    if not primary_document or "/" in primary_document or primary_document.startswith("."):
        raise ValueError("primary document must be a single file name")
    return (
        "https://www.sec.gov/Archives/edgar/data/"
        f"{int(cik)}/{accession.replace('-', '')}/{primary_document}"
    )


def pair_filings(rows: list[dict[str, str]]) -> list[dict[str, object]]:
    """Match each 10-K/A to the earliest 10-K for the same report date."""
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        if row.get("form") in {"10-K", "10-K/A"} and row.get("reportDate"):
            grouped.setdefault(row["reportDate"], []).append(row)
    pairs = []
    for report_date, group in grouped.items():
        originals = [row for row in group if row["form"] == "10-K"]
        if not originals:
            continue
        original = min(originals, key=lambda row: (row["filingDate"], row["acceptanceDateTime"]))
        origin_key = (original["filingDate"], original["acceptanceDateTime"])
        amendments = [
            row
            for row in group
            if row["form"] == "10-K/A" and (row["filingDate"], row["acceptanceDateTime"]) > origin_key
        ]
        if amendments:
            pairs.append(
                {
                    "report_date": report_date,
                    "original": original,
                    "amendments": sorted(
                        amendments, key=lambda row: (row["filingDate"], row["acceptanceDateTime"])
                    ),
                }
            )
    return pairs


def restated_figure(original: str, amended: str, previous: str, restated: str) -> bool:
    """The restated figure is new text. The previous figure was in the 10-K."""
    if previous.strip().casefold() == restated.strip().casefold():
        return False
    if _DIGIT.search(previous) is None or _DIGIT.search(restated) is None:
        return False
    if len(previous.strip()) < 4 or len(restated.strip()) < 4:
        return False
    old = visible_text(original).casefold()
    new = visible_text(amended).casefold()
    return (
        previous.casefold() in old
        and restated.casefold() in new
        and restated.casefold() not in old
    )


def verify_pair(root: Path, pair: dict) -> str | None:
    """Return an error code, or None when hashes, clock, and the new figure all hold."""
    texts = {}
    for role in ("original", "amendment"):
        filing = pair[role]
        if filing.get("pdf_moddate_used") is not False:
            return "pdf_moddate_used"
        edgar_clock(filing["filing_date"], filing["acceptance_utc"])
        path = root / filing["path"]
        if not path.is_file():
            return f"missing_{role}"
        if sha256_file(path) != filing["sha256"]:
            return f"sha256_{role}"
        texts[role] = path.read_text(errors="replace")
    if classify_amendment(texts["amendment"]) != "financial_restatement":
        return "not_restatement"
    fact = pair["fact"]
    if not restated_figure(texts["original"], texts["amendment"], fact["previous"], fact["restated"]):
        return "figure_not_new"
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
