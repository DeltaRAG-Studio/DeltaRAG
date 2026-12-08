"""Convert provider HTML into text without keeping scripts, styles, or URLs."""

from __future__ import annotations

import re
from html.parser import HTMLParser

_SKIP = {"script", "style", "noscript", "template", "iframe", "object"}
_BLOCK = {"p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "li", "br", "pre"}


class _Markdown(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in _SKIP:
            self.skip += 1
        elif self.skip == 0 and tag in _BLOCK:
            prefix = "\n" + (
                "#" * int(tag[1]) + " " if tag.startswith("h") and len(tag) == 2 else ""
            )
            self.parts.append("\n- " if tag == "li" else prefix)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP and self.skip:
            self.skip -= 1
        elif self.skip == 0 and tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip == 0:
            self.parts.append(data)


def html_to_markdown(raw: str) -> str:
    parser = _Markdown()
    parser.feed(raw[:1_000_000])
    text = "".join(parser.parts)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("empty")
    return text[:1_000_000]
