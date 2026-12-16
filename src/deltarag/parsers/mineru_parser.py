from __future__ import annotations

import logging
from pathlib import Path

from deltarag.config import ParserConfig
from deltarag.models import ChunkRecord
from deltarag.parsers.base import BaseParser, ParseResult
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.parsers.mineru_remote import (
    MinerURemoteError,
    mineru_api_token,
    parse_remote_markdown,
)

logger = logging.getLogger(__name__)


class MinerUParser(BaseParser):
    """MinerU adapter. A configured base URL calls the remote service; otherwise Docling parses the file."""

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
        try:
            token = (self.cfg.mineru_api_key or "").strip() or mineru_api_token()
            markdown = parse_remote_markdown(
                file_path, self.cfg.mineru_base_url, token=token
            )
        except MinerURemoteError as exc:
            logger.warning("MinerU remote parse fell back to Docling: %s", exc)
        else:
            result = self._fallback.parse_text(
                markdown, title=title or file_path.stem, source_format="md"
            )
            result.parser_used = "mineru-remote"
            suffix = file_path.suffix.lower().lstrip(".")
            if suffix:
                result.source_format = suffix
            return result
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
