"""Convert SEC HTML filings into deterministic text rows."""

import html
import re

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"(?i)</(p|div|h[1-6]|li|table|section|tr)>")
_BREAK = re.compile(r"(?i)<br\s*/?>")


def filing_paragraphs(raw: str) -> str:
    """Turn HTML into paragraphs. A table row stays on one line so cell text remains adjacent."""
    blocked = _BREAK.sub("\n", _BLOCK.sub("\n\n", raw))
    text = html.unescape(_TAG.sub(" ", blocked))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)
