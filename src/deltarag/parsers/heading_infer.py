"""Zero-LLM logical heading recovery for weak or untitled documents.

Signals are deterministic and local: body-font ratio, bold flags, indent, paragraph
gap, numbering continuity, and paragraph boundaries. Nothing here calls a generative model.
When those signals are missing, the caller must keep a flat section and a near-zero
structure confidence instead of inventing a fake outline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EXPLICIT_STRUCTURE_CONFIDENCE = 1.0
SYNTHETIC_STRUCTURE_CONFIDENCE = 0.0
HEURISTIC_CONFIDENCE_CAP = 0.82

_CN_RE = re.compile(r"^第\s*[0-9一二三四五六七八九十百千]+\s*(章|节|条|款|篇|部分)")
_APPENDIX_RE = re.compile(r"^(?:appendix|附录)\s*([A-Za-z0-9]+)\b", re.IGNORECASE)
_CHAPTER_RE = re.compile(r"^(?:chapter|article)\s+\d+\b", re.IGNORECASE)
_SECTION_RE = re.compile(r"^(?:section|clause)\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE)
_DOTTED_RE = re.compile(r"^(?P<num>\d+(?:\.\d+)+)(?:[.)、\s]+)\s*(?P<rest>\S.*)$")
_PUNCT_RE = re.compile(r"^(?P<num>\d{1,2})[.)、]\s+(?P<rest>\S.*)$")
_CN_LEVEL = {"篇": 1, "章": 1, "部分": 1, "节": 2, "条": 3, "款": 4}


@dataclass(frozen=True)
class TextBlockObs:
    page_num: int
    reading_index: int
    text: str
    font_size: float
    bold_ratio: float
    indent_norm: float
    gap_before: float
    y_norm: float
    line_count: int
    char_count: int


@dataclass(frozen=True)
class HeadingJudgement:
    is_heading: bool
    level: int = 1
    confidence: float = 0.0


def weighted_median(samples: list[tuple[float, int]]) -> float:
    """Character-weighted median. Empty or non-positive weights return 0."""
    cleaned = [(size, weight) for size, weight in samples if weight > 0 and size > 0]
    if not cleaned:
        return 0.0
    cleaned.sort(key=lambda item: item[0])
    total = sum(weight for _, weight in cleaned)
    acc = 0
    target = total / 2.0
    for size, weight in cleaned:
        acc += weight
        if acc >= target:
            return size
    return cleaned[-1][0]


def body_font_size(blocks: list[TextBlockObs]) -> float:
    return weighted_median([(block.font_size, block.char_count) for block in blocks])


def body_indent(blocks: list[TextBlockObs]) -> float | None:
    """Indent of likely body lines. Short title-sized lines are left out of the median."""
    samples = [(block.indent_norm, block.char_count) for block in blocks if block.char_count >= 40]
    if not samples:
        return None
    return weighted_median(samples)


def _is_short_title(text: str, line_count: int) -> bool:
    compact = text.strip()
    if not compact or line_count > 2 or len(compact) > 80:
        return False
    return not (compact.count(" ") > 12 and len(compact) > 48)


def _ends_sentence(text: str) -> bool:
    return text.rstrip().endswith((".", "。", "!", "?", "！", "？", ";", "；"))


def _numbering_level(text: str) -> int | None:
    compact = text.strip()
    cn = _CN_RE.match(compact)
    if cn:
        return _CN_LEVEL.get(cn.group(1), 2)
    if _APPENDIX_RE.match(compact):
        return 1
    if _CHAPTER_RE.match(compact):
        return 1
    section = _SECTION_RE.match(compact)
    if section:
        return min(6, section.group(1).count(".") + 1)
    dotted = _DOTTED_RE.match(compact)
    if dotted:
        return min(6, dotted.group("num").count(".") + 1)
    punct = _PUNCT_RE.match(compact)
    if punct:
        return 1
    return None


def _dotted_token(text: str) -> str | None:
    compact = text.strip()
    dotted = _DOTTED_RE.match(compact)
    if dotted:
        return dotted.group("num")
    punct = _PUNCT_RE.match(compact)
    if punct:
        return punct.group("num")
    section = _SECTION_RE.match(compact)
    if section:
        return section.group(1)
    return None


def judge_heading(
    block: TextBlockObs,
    *,
    body_size: float,
    page_body_size: float,
    body_indent_norm: float | None = None,
) -> HeadingJudgement:
    """Classify one reading-ordered block. Position or spacing alone never creates a heading."""
    text = block.text.strip()
    if not text:
        return HeadingJudgement(False)
    ref = page_body_size if page_body_size > 0 else body_size
    if ref <= 0:
        ref = block.font_size or 11.0
    ratio = (block.font_size / ref) if ref else 1.0
    short = _is_short_title(text, block.line_count)
    if not short:
        return HeadingJudgement(False)
    numbered = _numbering_level(text)
    if _ends_sentence(text):
        if numbered is None and ratio < 1.45:
            return HeadingJudgement(False)
        if _SECTION_RE.match(text) and ratio < 1.15 and block.bold_ratio < 0.45:
            return HeadingJudgement(False)

    bold = block.bold_ratio >= 0.45 and ratio >= 1.05
    font_strong = ratio >= 1.40
    font_mild = ratio >= 1.15
    near_top = block.y_norm <= 0.12
    gap_ok = block.gap_before >= max(10.0, ref * 1.15) or near_top

    if numbered is not None:
        level = numbered
        conf = 0.76 if (bold or font_mild or ratio >= 1.12) else 0.58
    elif font_strong:
        level = 1 if ratio >= 1.55 else 2
        conf = 0.66
    elif bold and font_mild:
        level = 1 if ratio >= 1.45 else 2
        conf = 0.55
    elif font_mild and gap_ok:
        level = 2
        conf = 0.46
    elif bold and gap_ok:
        level = 2
        conf = 0.48
    else:
        return HeadingJudgement(False)

    if body_indent_norm is not None and block.indent_norm + 0.025 < body_indent_norm:
        conf += 0.03
    return HeadingJudgement(True, level, min(HEURISTIC_CONFIDENCE_CAP, round(conf, 4)))


def refine_numbering_continuity(
    blocks: list[TextBlockObs],
    judgements: list[HeadingJudgement],
) -> list[HeadingJudgement]:
    """Raise confidence slightly when `1` is followed by `1.1` (or deeper) in reading order."""
    seen: set[str] = set()
    refined: list[HeadingJudgement] = []
    for block, judgement in zip(blocks, judgements, strict=True):
        if not judgement.is_heading:
            refined.append(judgement)
            continue
        token = _dotted_token(block.text)
        conf = judgement.confidence
        if token and "." in token:
            parent = token.rsplit(".", 1)[0]
            if parent in seen:
                conf = min(HEURISTIC_CONFIDENCE_CAP, round(conf + 0.04, 4))
        if token:
            seen.add(token)
        refined.append(HeadingJudgement(True, judgement.level, conf))
    return refined
