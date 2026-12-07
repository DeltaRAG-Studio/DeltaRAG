"""Schema, source-byte and physical-grounding checks for the frozen Exp 5 cases."""

from __future__ import annotations

import json
import re
from datetime import datetime
from hashlib import file_digest
from pathlib import Path

import pymupdf
from exp5_corpus import normalize, read_pages_and_outline, section_matches

COUNTS = {
    "single_doc_tree": (25, 30), "multi_doc_corpus": (18, 20), "anti_ghost_trap": (10, 10),
    "bitemporal_pit": (12, 12), "cross_version_diff": (6, 8),
}
FAMILIES = {"fips203", "fips204", "fips205", "rag-survey", "colpali"}


def _require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def visible_revision(revisions: list, valid: datetime, known: datetime):
    return max(
        (rev for rev in revisions if rev.valid_from <= valid and rev.known_from <= known),
        key=lambda rev: rev.version,
    )


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    _require(parsed.utcoffset() is not None, f"Timezone required for {value}")
    return parsed


def load_fixture(path: Path) -> dict:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    _require(fixture["schema_version"] == 1, "Unsupported fixture schema")
    docs = {doc["doc_id"]: doc for doc in fixture["documents"]}
    _require(len(fixture["documents"]) == len(docs) and docs.keys() == FAMILIES, "Source families")
    for doc in docs.values():
        _require(bool(doc["title"]) and [r["version"] for r in doc["versions"]] == [1, 2], "Versions")
        for rev in doc["versions"]:
            path = Path(rev["path"])
            _require(not path.is_absolute() and ".." not in path.parts, f"Unsafe source path {path}")
            _require(type(rev["pages"]) is int and rev["pages"] > 0, f"Page count {path}")
            _require(bool(re.fullmatch(r"[a-f0-9]{64}", rev["sha256"])), f"SHA-256 {path}")
            _date(rev["valid_from"])
            _date(rev["known_from"])
        before, after = doc["versions"]
        _require(all(_date(before[t]) < _date(after[t]) for t in ("valid_from", "known_from")),
                 "Revision timestamps must increase")
    queries = fixture["queries"]
    _require(65 <= len(queries) <= 80, "Query count")
    _require(len({q["id"] for q in queries}) == len(queries), "Duplicate query id")
    _require(len({normalize(q["query"]) for q in queries}) == len(queries), "Duplicate question")
    for category, (low, high) in COUNTS.items():
        rows = [q for q in queries if q["category"] == category]
        _require(low <= len(rows) <= high, f"{category} count")
    for case in queries:
        _verify_case_schema(case, docs)
    return fixture


def _verify_case_schema(q: dict, docs: dict) -> None:
    category, label, doc = q["category"], q["id"], q["gold_doc_id"]
    version = q["gold_version"]
    _require(category in COUNTS and doc in docs and type(version) is int and version in {1, 2}, label)
    revisions = docs[doc]["versions"]
    _validate_pages(q["gold_pages"], revisions[version - 1]["pages"], label)
    _require(bool(q["gold_section_prefix"].strip()), f"{label}: section required")
    _require(len(normalize(q["gold_anchor_text"]).split()) >= 2, f"{label}: anchor too short")
    _require(normalize(q["gold_anchor_text"]) not in normalize(q["query"]), f"{label}: leaked anchor")
    if category == "multi_doc_corpus":
        _require("target_doc_id" not in q, f"{label}: corpus query leaked target")
    else:
        _require(q["target_doc_id"] == doc, f"{label}: document scope")
    if category not in {"bitemporal_pit", "cross_version_diff"}:
        _require(version == 2, f"{label}: current query version")
    if category == "bitemporal_pit":
        valid, known = _date(q["at_valid_time"]), _date(q["as_known_at"])
        visible = [
            r["version"] for r in revisions
            if _date(r["valid_from"]) <= valid and _date(r["known_from"]) <= known
        ]
        _require(visible == [1] and version == 1, f"{label}: snapshot visibility")
    if category == "anti_ghost_trap":
        _require(bool(q["forbidden_v1_anchor"].strip()), f"{label}: forbidden anchor")
        _validate_pages(q["forbidden_v1_pages"], revisions[0]["pages"], label)
        _require(normalize(q["forbidden_v1_anchor"]) not in normalize(q["query"]),
                 f"{label}: leaked forbidden anchor")
    if category == "cross_version_diff":
        _require(bool(q["gold_changes"]), f"{label}: missing change label")
        for change in q["gold_changes"]:
            before, after = change["before"], change["after"]
            _require(change["kind"] in {"added", "removed", "moved", "renamed"}, label)
            _require((before is None) == (change["kind"] == "added"), label)
            _require((after is None) == (change["kind"] == "removed"), label)
            for i, side in enumerate((before, after)):
                if side is not None:
                    _validate_pages([side["page"]], revisions[i]["pages"], label)
                    _require(bool(side["anchor"].strip() and side["section"].strip()), label)
            if change["kind"] == "moved":
                _require(before["page"] != after["page"] and before["section"] == after["section"], label)
            if change["kind"] == "renamed":
                _require(before["section"] != after["section"], label)


def _validate_pages(pages: list, count: int, label: str) -> None:
    _require(
        bool(pages) and all(type(p) is int and 1 <= p <= count for p in pages)
        and sorted(set(pages)) == pages, f"{label}: invalid physical pages",
    )


def verify_query_ground_truth(fixture: dict, dataset: Path) -> dict:
    """Read every physical page. Raise on any mismatch before allowing retrieval."""
    corpus = {}
    for doc in fixture["documents"]:
        doc_id = doc["doc_id"]
        for rev in doc["versions"]:
            path = dataset / rev["path"]
            with path.open("rb") as source:
                _require(file_digest(source, "sha256").hexdigest() == rev["sha256"], f"SHA-256: {path}")
            with pymupdf.open(path) as pdf:
                _require(len(pdf) == rev["pages"], f"Physical page count: {path}")
                pages, sections = read_pages_and_outline(pdf, doc_id)
            corpus[doc_id, rev["version"]] = tuple(map(normalize, pages)), sections

    def check(doc: str, version: int, pages: list[int], section: str, anchor: str, label: str) -> None:
        text, sections = corpus[doc, version]
        anchor = normalize(anchor)
        _require([i for i, p in enumerate(text, 1) if anchor in p] == pages, f"{label}: anchor pages")
        for page in pages:
            _require(text[page - 1].count(anchor) == 1, f"{label}: anchor occurrence count")
            _require(any(
                s.start_page <= page <= s.end_page and section_matches(s.title, section)
                for s in sections
            ), f"{label}: page outside section {section}")

    forbidden = changes = 0
    for q in fixture["queries"]:
        doc, label = q["gold_doc_id"], q["id"]
        check(doc, q["gold_version"], q["gold_pages"], q["gold_section_prefix"],
              q["gold_anchor_text"], label)
        if q["category"] == "anti_ghost_trap":
            anchor = normalize(q["forbidden_v1_anchor"])
            old, _ = corpus[doc, 1]
            new, _ = corpus[doc, 2]
            _require([i for i, p in enumerate(old, 1) if anchor in p] == q["forbidden_v1_pages"], label)
            _require(not any(anchor in p for p in new), f"{label}: forbidden anchor survives in v2")
            forbidden += 1
        for change in q.get("gold_changes", []):
            for version, side in enumerate(("before", "after"), 1):
                loc = change[side]
                if loc:
                    check(doc, version, [loc["page"]], loc["section"], loc["anchor"], f"{label}:{side}")
                    changes += 1
    return {
        "pdfs": len(corpus), "physical_pages": sum(len(pages) for pages, _ in corpus.values()),
        "verified_query_anchors": len(fixture["queries"]), "verified_forbidden_anchors": forbidden,
        "verified_change_locations": changes,
    }
