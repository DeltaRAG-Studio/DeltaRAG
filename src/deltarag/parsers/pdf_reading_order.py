"""Resolve native PDF block order using columns and spanning blocks."""

from __future__ import annotations


def tall_box_gated_xy_cut(blocks: list[dict], page_width: float, page_height: float) -> list[dict]:
    """Read supported columns left to right, with spanning blocks separating bands."""
    def position(block: dict) -> tuple[float, float]:
        return round(block["bbox"][1], 1), round(block["bbox"][0], 1)

    if len(blocks) <= 1:
        return blocks
    body = [
        b for b in blocks
        if b.get("type", 0) == 0 and b["bbox"][2] - b["bbox"][0] >= page_width * 0.20
        and b["bbox"][1] >= page_height * 0.07 and b["bbox"][3] <= page_height * 0.94
    ]
    tolerance = page_width * 0.012

    def side(block: dict, gutter: float) -> int:
        x0, _, x1, _ = block["bbox"]
        if x1 <= gutter + tolerance:
            return -1
        if x0 >= gutter - tolerance:
            return 1
        return 0

    best: tuple[float, float, float] | None = None
    for step in range(25):
        gutter = page_width * (0.35 + step * 0.0125)
        left = [b for b in body if side(b, gutter) == -1]
        right = [b for b in body if side(b, gutter) == 1]
        if min(len(left), len(right)) < 2:
            continue
        overlap = min(max(b["bbox"][3] for b in group) for group in (left, right)) - max(
            min(b["bbox"][1] for b in group) for group in (left, right)
        )
        if overlap < page_height * 0.10:
            continue
        gap = min(b["bbox"][0] for b in right) - max(b["bbox"][2] for b in left)
        if gap < -tolerance:
            continue
        spanning = len(body) - len(left) - len(right)
        if spanning > min(len(left), len(right)):
            continue
        score = (len(left) + len(right) - spanning, gap, -abs(gutter - page_width / 2))
        if best is None or score > best:
            best, gutter_x = score, gutter
    if best is None:
        return sorted(blocks, key=position)

    pending: list[tuple[int, dict]] = []
    ordered: list[dict] = []
    for block in sorted(blocks, key=position):
        column = side(block, gutter_x)
        if column:
            pending.append((column, block))
        else:
            ordered.extend(item for _, item in sorted(pending, key=lambda row: row[0]))
            pending.clear()
            ordered.append(block)
    ordered.extend(item for _, item in sorted(pending, key=lambda row: row[0]))
    return ordered
