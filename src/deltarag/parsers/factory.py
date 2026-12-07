from __future__ import annotations

from deltarag.config import ParserConfig
from deltarag.parsers.base import BaseParser
from deltarag.parsers.docling_parser import DoclingParser, is_docling_installed
from deltarag.parsers.docling_serve import docling_serve_url
from deltarag.parsers.mineru_parser import MinerUParser


def active_parser_backend() -> str:
    """Runtime document engine: installed Docling, the sidecar, or PyMuPDF."""
    if is_docling_installed():
        return "docling"
    if docling_serve_url():
        return "docling-serve"
    return "pymupdf"


def health_parser_backend(configured_name: str) -> str:
    if configured_name == "mineru":
        return "mineru"
    return active_parser_backend()


def is_docling_available() -> bool:
    return active_parser_backend() != "pymupdf"


def create_parser(cfg: ParserConfig) -> BaseParser:
    if cfg.backend == "docling":
        return DoclingParser(cfg)
    if cfg.backend == "mineru":
        return MinerUParser(cfg)
    raise ValueError(f"Unsupported parser backend: {cfg.backend}")
