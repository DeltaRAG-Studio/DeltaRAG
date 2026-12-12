"""Write-time admission for formal libraries. Retrieval has no publication filter."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from deltarag.models import CollectionInfo, PublicationStatus
from deltarag.parsers.base import ParseResult

_DRAFT = re.compile(r"征求意[见見]稿|徵求意見稿|草案|草稿|送[审審]稿|[报報]批稿|[讨討][论論]稿")
_ENGLISH_DRAFT = re.compile(r"(?<![a-z])draft(?![a-z])", re.IGNORECASE)


def _draft_marker(value: str) -> bool:
    normalized = unicodedata.normalize("NFKC", value)
    return bool(_ENGLISH_DRAFT.search(normalized) or _DRAFT.search("".join(normalized.split())))


def check_publication(
    collection: CollectionInfo, status: PublicationStatus | None,
    valid_from: datetime | None, *labels: str,
) -> None:
    if not collection.formal_only:
        return
    if status == "draft" or any(_draft_marker(label) for label in labels):
        raise ValueError("Formal library: draft detected. Use a separate regular library for drafts.")
    if status != "published":
        raise ValueError("Formal library: review the source and confirm publication_status=published.")
    if valid_from is None:
        raise ValueError("Formal library: an explicit effective date (valid_from) is required.")


def check_cover(parsed: ParseResult, text: str | None) -> None:
    # A filename can change. Inspect the cover, not references throughout the document.
    if text is not None:
        cover = "\n".join(text[:2048].strip().splitlines()[:3])
    else:
        parts: list[str] = []
        size = 0
        for unit in parsed.units:
            if unit.page_num not in (None, 0, 1):
                continue
            value = unit.section_path + "\n" + unit.text_content
            parts.append(value)
            size += len(value)
            if size >= 2048:
                break
        cover = "\n".join(parts)[:2048]
    if _draft_marker(cover):
        raise ValueError("Formal library: draft marker on the cover conflicts with published status.")
