"""Use QASPER's annotated text evidence to test non-form PDF retrieval."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from public_text_embeddings import MiniLMEmbedder
from run_public_weak_layout import normalize, run_arm, summarize

from deltarag.parsers.heading_infer import HeadingJudgement

ARXIV_IDS = (
    "1604.02038",
    "1611.06322",
    "1805.11937",
    "1810.02229",
    "1904.09131",
    "1909.04387",
    "1909.09070",
    "1911.10742",
)


def normalized_evidence(text: str) -> str:
    return normalize(re.sub(r"\b(?:BIBREF|TABREF|FIGREF)\d+\b", " ", text))


def locate(pages: list[str], evidence: str) -> tuple[int, str] | None:
    terms = normalized_evidence(evidence).split()
    for i in range(max(0, len(terms) - 9)):
        anchor = " ".join(terms[i : i + 10])
        matched = [n for n, page in enumerate(pages, 1) if f" {anchor} " in page]
        if len(matched) == 1:
            return matched[0], anchor
    return None


def fixture_from_gold(pdfs: Path, qasper: dict) -> tuple[dict, dict]:
    fixture: dict = {"documents": {}, "cases": []}
    coverage: dict = {}
    for source in ARXIV_IDS:
        item = qasper[source]
        filename = f"{source}.pdf"
        with fitz.open(pdfs / filename) as document:
            if any(list(page.widgets()) for page in document):
                raise ValueError(f"{filename} contains form widgets")
            pages = [f" {normalize(page.get_text('text'))} " for page in document]
            mixed_pages = sum(
                bool(page.get_images()) or len(page.get_drawings()) >= 6 for page in document
            )
        source_sections = {
            normalized_evidence(paragraph): (section["section_name"] or "").split(" ::: ")[-1]
            for section in item["full_text"]
            for paragraph in section["paragraphs"]
        }
        total = len(fixture["cases"])
        for qa in item["qas"]:
            cited = Counter(
                evidence
                for answer in qa["answers"]
                if not answer["answer"]["unanswerable"]
                for evidence in answer["answer"]["evidence"]
            )
            for evidence, _ in cited.most_common():
                section = source_sections.get(normalized_evidence(evidence))
                if not section or len(normalized_evidence(evidence).split()) < 10:
                    continue
                match = locate(pages, evidence)
                if match:
                    page, anchor = match
                    fixture["cases"].append(
                        [filename, page, section, qa["question"].strip(), anchor]
                    )
                    break
        fixture["documents"][filename] = item["title"]
        coverage[filename] = {
            "pages": len(pages),
            "pages_with_images_or_drawings": mixed_pages,
            "annotated_questions": len(item["qas"]),
            "evaluated": len(fixture["cases"]) - total,
        }
    return fixture, coverage


async def evaluate(args) -> None:
    fixture, coverage = fixture_from_gold(args.pdfs, json.loads(args.qasper.read_text()))
    if not fixture["cases"]:
        raise ValueError("No annotated evidence could be aligned to the source PDFs")
    embedder = MiniLMEmbedder(args.model, args.tokenizer)
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
        with patch(
            "deltarag.parsers.docling_parser.judge_heading", return_value=HeadingJudgement(False)
        ):
            flat = await run_arm(args, fixture, embedder, form_layout=False, known_document=True)
        structured = await run_arm(args, fixture, embedder, form_layout=True, known_document=True)
    result = {
        "alignment_coverage": coverage,
        "metrics": {"flat": summarize(flat), "structured": summarize(structured)},
        "fixture": fixture,
        "cases": {"flat": flat, "structured": structured},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result["metrics"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdfs", type=Path)
    parser.add_argument("qasper", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(evaluate(parser.parse_args()))
