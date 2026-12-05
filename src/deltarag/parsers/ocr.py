"""Pluggable region OCR for pages that have no reliable text layer.

Ingestion never calls a generative LLM. Heavy OCR libraries are optional: when they
are missing the provider reports that clearly and the caller keeps the original image.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import blake3

from deltarag.models import BBox


class OCRUnavailableError(RuntimeError):
    """Raised only when a caller insists on an OCR backend that cannot be loaded."""


@dataclass(frozen=True)
class OCRRegionRequest:
    bbox: BBox
    image_bytes: bytes


@dataclass(frozen=True)
class OCRRegionResult:
    bbox: BBox
    text: str
    confidence: float


class RegionOCRProvider(Protocol):
    """One page in, one result per layout region. Implementations must not call an LLM."""

    model_signature: str
    available: bool
    unavailable_reason: str

    def recognize_regions(
        self, page_png: bytes, regions: list[OCRRegionRequest]
    ) -> list[OCRRegionResult]:
        """Read each region. `page_png` is the full-page render kept as the visual original."""


@dataclass
class UnavailableOCRProvider:
    """Placeholder used when OCR is off or the requested library is not installed."""

    model_signature: str = "unavailable"
    available: bool = False
    unavailable_reason: str = "OCR fallback is disabled."

    def recognize_regions(
        self, page_png: bytes, regions: list[OCRRegionRequest]
    ) -> list[OCRRegionResult]:
        del page_png, regions
        raise OCRUnavailableError(self.unavailable_reason)


@dataclass
class RapidOCRProvider:
    """Optional RapidOCR backend. Missing wheels leave `available` false."""

    model_signature: str = "rapidocr"
    available: bool = False
    unavailable_reason: str = ""
    _engine: object | None = None

    def recognize_regions(
        self, page_png: bytes, regions: list[OCRRegionRequest]
    ) -> list[OCRRegionResult]:
        if not self.available or self._engine is None:
            raise OCRUnavailableError(self.unavailable_reason or "RapidOCR is not installed.")
        results: list[OCRRegionResult] = []
        for region in regions:
            text, confidence = _rapidocr_read(self._engine, region.image_bytes or page_png)
            results.append(OCRRegionResult(bbox=region.bbox, text=text, confidence=confidence))
        return results


@dataclass
class DoclingOCRProvider:
    """Optional Docling OCR engine. Born-digital pages never reach this provider."""

    model_signature: str = "docling-ocr"
    available: bool = False
    unavailable_reason: str = ""
    _engine: object | None = None

    def recognize_regions(
        self, page_png: bytes, regions: list[OCRRegionRequest]
    ) -> list[OCRRegionResult]:
        if not self.available or self._engine is None:
            raise OCRUnavailableError(self.unavailable_reason or "Docling OCR is not available.")
        results: list[OCRRegionResult] = []
        for region in regions:
            text, confidence = _docling_ocr_read(self._engine, region.image_bytes or page_png)
            results.append(OCRRegionResult(bbox=region.bbox, text=text, confidence=confidence))
        return results


@dataclass
class TrOCRProvider:
    """Optional TrOCR backend. Weights are never downloaded from this module."""

    model_signature: str = "trocr"
    available: bool = False
    unavailable_reason: str = ""
    _processor: object | None = None
    _model: object | None = None

    def recognize_regions(
        self, page_png: bytes, regions: list[OCRRegionRequest]
    ) -> list[OCRRegionResult]:
        if not self.available or self._processor is None or self._model is None:
            raise OCRUnavailableError(self.unavailable_reason or "TrOCR is not installed.")
        results: list[OCRRegionResult] = []
        for region in regions:
            text, confidence = _trocr_read(self._processor, self._model, region.image_bytes or page_png)
            results.append(OCRRegionResult(bbox=region.bbox, text=text, confidence=confidence))
        return results


class OCRResultCache:
    """Reuse OCR text for an unchanged page render and the same model signature.

    The key is the electronic page fingerprint plus the model signature. A physical
    rescan changes pixels and must miss. Image bytes are not stored here; the caller
    keeps the original render for CAS.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def get(self, page_fingerprint: str, model_signature: str) -> list[OCRRegionResult] | None:
        path = self._path(page_fingerprint, model_signature)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        results: list[OCRRegionResult] = []
        for item in payload if isinstance(payload, list) else []:
            box = item.get("bbox") or {}
            try:
                bbox = BBox(
                    l=float(box["l"]),
                    t=float(box["t"]),
                    r=float(box["r"]),
                    b=float(box["b"]),
                )
                confidence = float(item.get("confidence", 0.0))
            except (KeyError, TypeError, ValueError):
                return None
            results.append(
                OCRRegionResult(bbox=bbox, text=str(item.get("text") or ""), confidence=confidence)
            )
        return results

    def put(
        self,
        page_fingerprint: str,
        model_signature: str,
        results: list[OCRRegionResult],
    ) -> None:
        payload = [
            {
                "text": item.text,
                "confidence": item.confidence,
                "bbox": {"l": item.bbox.l, "t": item.bbox.t, "r": item.bbox.r, "b": item.bbox.b},
            }
            for item in results
        ]
        path = self._path(page_fingerprint, model_signature)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _path(self, page_fingerprint: str, model_signature: str) -> Path:
        digest = blake3.blake3(f"{page_fingerprint}|{model_signature}".encode()).hexdigest()
        return self.directory / f"{digest}.json"


def resolve_ocr_provider(name: str) -> RegionOCRProvider:
    """Pick a backend. `auto` prefers RapidOCR, then Docling OCR, then TrOCR."""
    choice = (name or "auto").strip().lower()
    if choice in {"", "none", "off"}:
        return UnavailableOCRProvider()
    if choice == "rapidocr":
        return _load_rapidocr()
    if choice == "docling":
        return _load_docling_ocr()
    if choice == "trocr":
        return _load_trocr()
    if choice == "auto":
        for loader in (_load_rapidocr, _load_docling_ocr, _load_trocr):
            provider = loader()
            if provider.available:
                return provider
        return UnavailableOCRProvider(
            unavailable_reason=(
                "No region OCR backend is installed. Install rapidocr-onnxruntime, "
                "enable Docling's OCR models, or install an optional TrOCR stack. "
                "Born-digital pages stay on the native visual path either way."
            )
        )
    return UnavailableOCRProvider(unavailable_reason=f"Unknown OCR provider '{name}'.")


def _load_rapidocr() -> RapidOCRProvider:
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except Exception:
        try:
            from rapidocr import RapidOCR  # type: ignore[import-not-found]
        except Exception:
            return RapidOCRProvider(
                available=False,
                unavailable_reason=(
                    "RapidOCR is not installed. Install rapidocr-onnxruntime to enable "
                    "region OCR, or leave ocr_fallback off."
                ),
            )
    try:
        engine = RapidOCR()
    except Exception as exc:
        return RapidOCRProvider(
            available=False,
            unavailable_reason=f"RapidOCR failed to initialize: {exc}",
        )
    return RapidOCRProvider(available=True, _engine=engine)


def _load_docling_ocr() -> DoclingOCRProvider:
    try:
        from docling.models.stages.ocr.rapid_ocr_model import RapidOcrModel  # type: ignore[import-not-found]
    except Exception:
        return DoclingOCRProvider(
            available=False,
            unavailable_reason=(
                "Docling OCR is not available in this environment. "
                "Install the Docling extra to use the page-scoped Docling OCR provider."
            ),
        )
    try:
        engine = RapidOcrModel(enabled=True)
    except Exception as exc:
        return DoclingOCRProvider(
            available=False,
            unavailable_reason=f"Docling OCR failed to initialize: {exc}",
        )
    return DoclingOCRProvider(available=True, _engine=engine)


def _load_trocr() -> TrOCRProvider:
    try:
        from transformers import TrOCRProcessor, VisionEncoderDecoderModel  # type: ignore[import-not-found]
    except Exception:
        return TrOCRProvider(
            available=False,
            unavailable_reason=(
                "TrOCR is optional and not installed. It is not required; "
                "use RapidOCR or keep native visual retrieval."
            ),
        )
    return TrOCRProvider(
        available=False,
        unavailable_reason=(
            "TrOCR weights are not bundled. Point a local processor and model at "
            "TrOCRProvider before use; this installer does not download them."
        ),
        _processor=TrOCRProcessor,
        _model=VisionEncoderDecoderModel,
    )


def _rapidocr_read(engine: object, image_bytes: bytes) -> tuple[str, float]:
    try:
        outcome = engine(image_bytes)  # type: ignore[operator]
    except Exception:
        return "", 0.0
    lines = _rapidocr_lines(outcome)
    if not lines:
        return "", 0.0
    texts: list[str] = []
    scores: list[float] = []
    for line in lines:
        if isinstance(line, (list, tuple)) and len(line) >= 3:
            texts.append(str(line[1]))
            try:
                scores.append(float(line[2]))
            except (TypeError, ValueError):
                scores.append(0.0)
    if not texts:
        return "", 0.0
    return " ".join(texts).strip(), sum(scores) / len(scores)


def _rapidocr_lines(outcome: object) -> list:
    if isinstance(outcome, tuple):
        return list(outcome[0] or [])
    if isinstance(outcome, list):
        return outcome
    return []


def _docling_ocr_read(engine: object, image_bytes: bytes) -> tuple[str, float]:
    reader = getattr(engine, "reader", None) or engine
    return _rapidocr_read(reader, image_bytes)


def _trocr_read(processor: object, model: object, image_bytes: bytes) -> tuple[str, float]:
    del processor, model, image_bytes
    return "", 0.0
