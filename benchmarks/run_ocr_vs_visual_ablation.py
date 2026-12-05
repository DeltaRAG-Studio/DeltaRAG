"""Compare native visual retrieval with region-OCR plus the original image.

Use a labeled PDF manifest, with one entry per evaluated page. The same
documents and queries are run in two isolated SQLite stores. Optional
revision PDFs replace their matching v1 document and exercise page reuse.

Sample JSON::

    {"pages": [
        {"pdf": "scans.pdf", "page": 1, "gold_text": "total 42",
         "gold_digits": "42", "category": "table", "query": "42",
         "revision_pdf": "scans-v2.pdf"}
    ]}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import Any


def character_error_rate(hypothesis: str, reference: str) -> float:
    """CER = Levenshtein distance / reference length. An empty reference scores 0."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    distance = _levenshtein(hypothesis, reference)
    return distance / len(reference)


def digit_accuracy(hypothesis: str, reference: str) -> float:
    """Accuracy over digit runs. Missing gold digits score 0."""
    gold = _digit_runs(reference)
    if not gold:
        return 1.0 if not _digit_runs(hypothesis) else 0.0
    pred = _digit_runs(hypothesis)
    matched = sum(1 for item in gold if item in pred)
    return matched / len(gold)


def _digit_runs(text: str) -> list[str]:
    runs: list[str] = []
    current = ""
    for ch in text:
        if ch.isdigit():
            current += ch
        elif current:
            runs.append(current)
            current = ""
    if current:
        runs.append(current)
    return runs


def _levenshtein(left: str, right: str) -> int:
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, left_ch in enumerate(left, start=1):
        current = [i]
        for j, right_ch in enumerate(right, start=1):
            insert = current[j - 1] + 1
            delete = previous[j] + 1
            replace = previous[j - 1] + (left_ch != right_ch)
            current.append(min(insert, delete, replace))
        previous = current
    return previous[-1]


@dataclass
class ArmResult:
    name: str
    cer: float | None
    digit_accuracy: float | None
    recall_at_k: float | None
    ingest_ms: float
    ocr_pages: int
    reuse_rate: float | None
    note: str
    digit_accuracy_by_category: dict[str, float] = field(default_factory=dict)
    revision_ocr_pages: int | None = None
    revision_ingest_ms: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "cer": None if self.cer is None else round(self.cer, 4),
            "digit_accuracy": None if self.digit_accuracy is None else round(self.digit_accuracy, 4),
            "recall_at_k": None if self.recall_at_k is None else round(self.recall_at_k, 4),
            "ingest_ms": round(self.ingest_ms, 2),
            "ocr_pages": self.ocr_pages,
            "ocr_reuse_rate": None if self.reuse_rate is None else round(self.reuse_rate, 4),
            "note": self.note,
            "digit_accuracy_by_category": self.digit_accuracy_by_category,
            "revision_ocr_pages": self.revision_ocr_pages,
            "revision_ingest_ms": self.revision_ingest_ms,
        }


def summarize(results: list[ArmResult]) -> None:
    for result in results:
        print(f"[{result.name}]")
        for key, value in result.as_dict().items():
            if key == "name":
                continue
            print(f"  {key}: {value}")


class PageCounter:
    def __init__(self, provider):
        self.provider = provider
        self.calls = 0

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def recognize_regions(self, page_png, regions):
        self.calls += 1
        return self.provider.recognize_regions(page_png, regions)


async def _run(path: Path | None, top_k: int, provider_name: str = "auto") -> None:
    from deltarag.engine.service import DeltaRAGService
    from deltarag.parsers.ocr import resolve_ocr_provider

    provider = resolve_ocr_provider(provider_name)
    print(f"ocr_provider_available: {provider.available}")
    print(f"ocr_provider: {provider.model_signature}")
    if not provider.available:
        print(f"ocr_notice: {provider.unavailable_reason}")
        if path:
            raise SystemExit("OCR ablation needs a working OCR backend.")
    if not path:
        print("Provide --samples with labeled PDFs to measure accuracy and retrieval.")
        return
    samples = _load_samples(path)
    if not samples or any(not all(row.get(key) for key in ("pdf", "query")) for row in samples):
        raise SystemExit("Each labeled page requires pdf and query fields.")
    with TemporaryDirectory(prefix="deltarag-ocr-eval-") as temporary:
        root = Path(temporary)
        results = []
        for name in ("native_visual", "ocr_plus_visual"):
            counter = PageCounter(provider) if name == "ocr_plus_visual" else None
            results.append(await _evaluate(
                DeltaRAGService, root / name, path.parent, samples, top_k, counter
            ))
        summarize(results)


def _load_samples(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload if isinstance(payload, list) else payload.get("pages", [])
    return [row for row in rows if isinstance(row, dict)]


async def _evaluate(service_cls, root, data_dir, samples, top_k, counter) -> ArmResult:
    from deltarag.config import DeltaRAGConfig

    root.mkdir()
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(root / "index.db")
    cfg.storage.cas_dir = str(root / "blobs")
    cfg.parser.ocr_cache_dir = str(root / "ocr")
    cfg.parser.ocr_fallback = "scanned_only" if counter else "off"
    cfg.models.reranker.provider = "none"
    service = service_cls(cfg)
    if counter:
        service.parser._ocr_provider = counter
    documents = {str(row["pdf"]): None for row in samples}
    revisions = {
        str(row["pdf"]): row["revision_pdf"] for row in samples if row.get("revision_pdf")
    }
    errors: list[float] = []
    digits: dict[str, list[float]] = defaultdict(list)
    hits = 0
    await service.start()
    try:
        started = time.perf_counter()
        for pdf in documents:
            documents[pdf] = await service.upsert_file(
                collection_name="default", external_id=pdf, file_path=data_dir / pdf
            )
        ingest_ms = (time.perf_counter() - started) * 1000
        initial_calls = counter.calls if counter else 0

        chunks_by_pdf = {
            pdf: await service.storage.get_chunks_for_version(receipt.lineage_id, receipt.version)
            for pdf, receipt in documents.items()
        }
        for row in samples:
            pdf, page = str(row["pdf"]), int(row.get("page", 1))
            chunks = chunks_by_pdf[pdf]
            hypothesis = " ".join(
                ch.text_content for ch in chunks if ch.page_num == page and ch.ocr_model
            )
            gold = str(row.get("gold_text") or "")
            if counter and gold:
                errors.append(character_error_rate(hypothesis, gold))
            gold_digits = str(row.get("gold_digits") or gold)
            if counter and _digit_runs(gold_digits):
                digits[str(row.get("category", "unclassified"))].append(
                    digit_accuracy(hypothesis, gold_digits)
                )
            result = await service.search(
                collection_name="default", query=str(row["query"]), top_k=top_k, latency_mode="fast"
            )
            hits += any(h.chunk.external_id == pdf and h.chunk.page_num == page for h in result.hits)

        revision_pages = revision_calls = 0
        started = time.perf_counter()
        for pdf, revision in revisions.items():
            new = await service.upsert_file(
                collection_name="default", external_id=pdf, file_path=data_dir / revision
            )
            if counter:
                from deltarag.parsers.page_skip import parse_page_manifest

                lineage = await service.storage.get_lineage(new.lineage_id)
                revision_pages += sum(
                    parse_page_manifest(page).get("page_class") == "scanned"
                    for page in lineage.page_fingerprints.values()
                )
        revision_ms = (time.perf_counter() - started) * 1000 if revisions else None
        if counter:
            revision_calls = counter.calls - initial_calls
    finally:
        await service.stop()
    digit_scores = [score for values in digits.values() for score in values]
    return ArmResult(
        name=root.name,
        cer=mean(errors) if errors else None,
        digit_accuracy=mean(digit_scores) if digit_scores else None,
        recall_at_k=hits / len(samples),
        ingest_ms=ingest_ms,
        ocr_pages=initial_calls,
        reuse_rate=1 - revision_calls / revision_pages if revision_pages else None,
        note=f"top_k={top_k}; mock embeddings, no generative model",
        digit_accuracy_by_category={name: round(mean(scores), 4) for name, scores in digits.items()},
        revision_ocr_pages=revision_calls if revisions else None,
        revision_ingest_ms=round(revision_ms, 2) if revision_ms is not None else None,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare native visual retrieval with region OCR")
    parser.add_argument("--samples", type=Path, default=None, help="Labeled scanned-page JSON")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--ocr-provider", default="auto")
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be positive")
    if args.samples is not None and not args.samples.is_file():
        raise SystemExit(f"Sample file not found: {args.samples}")
    asyncio.run(_run(args.samples, args.top_k, args.ocr_provider))


if __name__ == "__main__":
    main()
