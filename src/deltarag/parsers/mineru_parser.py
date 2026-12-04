from __future__ import annotations

from pathlib import Path

from deltarag.config import ParserConfig
from deltarag.models import ChunkRecord
from deltarag.parsers.base import BaseParser, ParseResult
from deltarag.parsers.docling_parser import DoclingParser


class MinerUParser(BaseParser):
    """Reserved plugin adapter for OpenDataLab MinerU (start_page_id/end_page_id + content_list.json).

    Currently delegates text/fallback to DoclingParser; wire to a local MinerU CLI or remote MinerU
    API endpoint when handling heavy CJK academic formulas or scanned multi-column PDFs.
    """

    name = "mineru"

    def __init__(self, cfg: ParserConfig) -> None:
        self.cfg = cfg
        self._fallback = DoclingParser(cfg)

    def parse_file(
        self,
        file_path: Path,
        *,
        title: str | None = None,
        prev_page_fingerprints: dict[str, str] | None = None,
        prev_active_chunks: list[ChunkRecord] | None = None,
    ) -> ParseResult:
        res = self._fallback.parse_file(
            file_path,
            title=title,
            prev_page_fingerprints=prev_page_fingerprints,
            prev_active_chunks=prev_active_chunks,
        )
        res.parser_used = f"mineru-fallback({res.parser_used})"
        return res

    def parse_text(self, text: str, *, title: str = "", source_format: str = "md") -> ParseResult:
        return self._fallback.parse_text(text, title=title, source_format=source_format)
