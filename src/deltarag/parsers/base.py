from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from deltarag.models import ChunkRecord, ParsedUnit, TocNode


@dataclass
class ParseResult:
    units: list[ParsedUnit] = field(default_factory=list)
    toc_tree: list[TocNode] = field(default_factory=list)
    page_fingerprints: dict[str, str] = field(default_factory=dict)
    pages_total: int = 0
    pages_skipped: int = 0
    source_format: str = "md"
    parser_used: str = "docling"
    page_plan: dict = field(default_factory=dict)


class BaseParser(ABC):
    """Unified parser abstraction (Docling default, MinerU optional plugin)."""

    name: str

    @abstractmethod
    def parse_file(
        self,
        file_path: Path,
        *,
        title: str | None = None,
        prev_page_fingerprints: dict[str, str] | None = None,
        prev_active_chunks: list[ChunkRecord] | None = None,
    ) -> ParseResult:
        """Parse a file into structured units + hierarchical TOC tree, skipping unchanged pages when possible."""

    @abstractmethod
    def parse_text(self, text: str, *, title: str = "", source_format: str = "md") -> ParseResult:
        """Parse raw Markdown or plain text directly."""
