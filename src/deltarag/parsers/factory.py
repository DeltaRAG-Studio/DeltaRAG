from __future__ import annotations

from deltarag.config import ParserConfig
from deltarag.parsers.base import BaseParser
from deltarag.parsers.docling_parser import DoclingParser, is_docling_installed
from deltarag.parsers.mineru_parser import MinerUParser


def is_docling_available() -> bool:
    return is_docling_installed()


def create_parser(cfg: ParserConfig) -> BaseParser:
    if cfg.backend == "docling":
        return DoclingParser(cfg)
    if cfg.backend == "mineru":
        return MinerUParser(cfg)
    raise ValueError(f"Unsupported parser backend: {cfg.backend}")
