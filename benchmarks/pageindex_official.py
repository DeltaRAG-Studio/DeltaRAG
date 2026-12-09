"""Scoring for the official PageIndex run on the frozen Exp 5 questions.

Citations are the ``<cite doc="..." page="N"/>`` tags the 0.8 client writes.
A page hit looks at the first five distinct cited pages. A section hit maps
each cited page onto the deepest tree node that contains it. Bitemporal
questions stay unscored: the local client has no valid-time argument.
"""

from __future__ import annotations

import re

CITE = re.compile(r"<cite\b([^>]*)/?>", re.IGNORECASE)
ATTR = re.compile(r"""([A-Za-z_]+)="([^"]*)\"""")
NUMBER = re.compile(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\b")


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def section_matches(path: str, prefix: str) -> bool:
    for part in path.split(" > "):
        part, label = normalize(part), normalize(prefix)
        if re.fullmatch(r"(?:[a-z]\.)?\d+(?:\.\d+)*", label):
            number = NUMBER.match(part.upper())
            if number and number.group().casefold() == label:
                return True
        elif part == label or part.startswith(label + " "):
            return True
    return False


def citations(text: str) -> list[dict[str, str | int]]:
    found = []
    for raw in CITE.findall(text or ""):
        attrs = {key: value for key, value in ATTR.findall(raw)}
        page = attrs.get("page")
        if page is None or not page.isdigit():
            continue
        found.append({"doc": attrs.get("doc", ""), "page": int(page)})
    return found


def unique_pages(cites: list[dict], doc_name: str, cap: int = 5) -> list[int]:
    wanted = doc_name.casefold()
    pages: list[int] = []
    for cite in cites:
        name = str(cite["doc"]).rsplit("/", 1)[-1].casefold()
        if wanted and name != wanted:
            continue
        page = int(cite["page"])
        if page not in pages:
            pages.append(page)
        if len(pages) == cap:
            break
    return pages


def page_hit(cites: list[dict], doc_name: str, gold_pages: list[int]) -> bool:
    return bool(set(unique_pages(cites, doc_name)) & set(gold_pages))


def _walk(node: dict, page: int, depth: int, best: list) -> None:
    start = node.get("start_index", node.get("start_page"))
    end = node.get("end_index", node.get("end_page"))
    if (
        isinstance(start, int) and isinstance(end, int) and start <= page <= end
        and (not best or depth >= best[0])
    ):
        best[:] = [depth, node]
    for child in node.get("nodes") or []:
        _walk(child, page, depth + 1, best)


def section_for_page(tree: dict | list, page: int) -> str:
    roots = tree if isinstance(tree, list) else [tree]
    best: list = []
    for root in roots:
        _walk(root, page, 0, best)
    if not best:
        return ""
    return str(best[1].get("title") or "")


def section_hit(cites: list[dict], doc_name: str, tree: dict | list, prefix: str) -> bool:
    for page in unique_pages(cites, doc_name):
        if section_matches(section_for_page(tree, page), prefix):
            return True
    return False


def usage_charge(usage: dict | None) -> tuple[int, int, int]:
    """Prompt tokens, completion tokens, and model-call count.

    Indexing returns one summed usage object. A chat envelope also lists
    ``request_usage_entries``, one per agent turn.
    """
    usage = usage or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    entries = usage.get("request_usage_entries") or []
    calls = len(entries) if entries else (1 if prompt or completion else 0)
    return prompt, completion, calls
