"""Check whether skipped pages can retain section-dependent parser output."""

from collections import defaultdict
from collections.abc import Iterable

from deltarag.models import ParsedUnit
from deltarag.parsers.page_skip import parse_page_manifest

Heading = tuple[int, str]


def _advance(stack: list[Heading], headings: Iterable[Heading]) -> None:
    for level, title in headings:
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))


def requires_full_parse(
    previous: dict[str, str],
    reused: dict[int, int],
    current: dict[int, list[tuple[int, str, float]]],
    pages_total: int,
    carried_units: list[ParsedUnit],
    new_units: list[ParsedUnit],
    root_section: str,
) -> bool:
    """Reject reuse when a page's inherited headings differ from its parse context."""
    original_stack: list[Heading] = []
    old_entries: dict[int, tuple[Heading, ...]] = {}
    for page, raw in sorted(previous.items(), key=lambda item: int(item[0])):
        number = int(page)
        old_entries[number] = tuple(original_stack)
        headings = parse_page_manifest(raw).get("headings") or []
        _advance(
            original_stack,
            (
                (int(row[0]), str(row[1]))
                for row in headings
                if isinstance(row, (list, tuple)) and len(row) >= 2
            ),
        )

    paths_by_page: dict[int, set[tuple[str, bool]]] = defaultdict(set)
    for unit in (*carried_units, *new_units):
        paths_by_page[unit.page_num or 1].add((unit.section_path, unit.modality == "visual_region"))
    full_stack: list[Heading] = []
    dirty_stack: list[Heading] = []
    for page in range(1, pages_total + 1):
        headings = [(level, title) for level, title, _ in current.get(page, [])]
        old_page = reused.get(page)
        # Dirty pages were parsed without skipped headings. Cached pages inherited the old stack.
        source_stack = list(old_entries[old_page]) if old_page is not None else dirty_stack
        if full_stack != source_stack:
            entry = " > ".join(title for _, title in source_stack) or root_section
            # Root-scoped text and text on pages without a local heading are remapped by replay.
            if (entry, True) in paths_by_page[page] or (
                headings and source_stack and (entry, False) in paths_by_page[page]
            ):
                return True
        for heading in headings:
            _advance(source_stack, (heading,))
            _advance(full_stack, (heading,))
            if source_stack != full_stack:
                return True
    return False
