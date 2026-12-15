"""Separate named citations from local ones before resolving a section number."""

import re
from collections.abc import Iterator

_NUMBER = r"[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*(?:\([A-Za-z0-9]+\))*"
_CN_NUMBER = r"[\d一二三四五六七八九十百千万零〇两]+(?:\.\d+)*"
EN_CLAUSE = rf"(?:Section|Clause|Article)\s+{_NUMBER}"
CN_ARTICLE = rf"第\s*{_CN_NUMBER}\s*条(?:之{_CN_NUMBER})?"
LABEL_END = r"(?=$|\s|[:：、。]|（原|\.(?!\w))"
_SECTION = re.compile(
    rf"(?:参见|详见|见|依据|参照)\s*(?:《(?P<book>[^》\n]+)》\s*)?"
    rf"(?P<cn>第\s*{_CN_NUMBER}\s*[章节条款](?:之{_CN_NUMBER})?"
    rf"(?:第[（(]?{_CN_NUMBER}[）)]?[款项])*|附录\s*{_NUMBER})"
    rf"|\b(?:see|refer\s+to|pursuant\s+to)\s+"
    rf"(?P<en>{EN_CLAUSE}|Appendix\s+{_NUMBER})(?![\w(-]|\.\w)",
    re.IGNORECASE,
)
_QUALIFIER = re.compile(r"\s+(?:of|in)\b\s*", re.IGNORECASE)
_TITLE_END = re.compile(r"\.(?=\s|$)|[,;:!?\n，。；]|\s+for\s+(?:the\s|details\b)", re.IGNORECASE)


def section_references(text: str) -> Iterator[tuple[str, str | None]]:
    """None means local. An unrecognized qualified title must never become local."""
    for match in _SECTION.finditer(text):
        title = match["book"]
        if match["en"] and (prefix := _QUALIFIER.match(text, match.end())):
            end = _TITLE_END.search(text, prefix.end())
            title = text[prefix.end() : end.start() if end else None].strip(' "“”《》')
        yield match["cn"] or match["en"], title


def matching_sections(token: str, paths: list[str]) -> list[str]:
    """Keep missing and ambiguous leaf labels distinct for renumbering."""
    label = " ".join(token.split())
    alternatives = [re.escape(label)]
    # A numbered heading such as "3.2 Keys" may omit the word "Section".
    number = re.fullmatch(r"(?:Section|Clause|Article)\s+(\d[\d.]*(?:\(\w+\))*)", label, re.IGNORECASE)
    if number:
        alternatives.append(re.escape(number[1]))
    elif cn := re.fullmatch(rf"第\s*({_CN_NUMBER})\s*([章节条款])", label):
        alternatives = [rf"第\s*{re.escape(cn[1])}\s*{cn[2]}"]
        if cn[1][0].isdigit():
            alternatives.append(re.escape(cn[1]))
    heading = re.compile(
        rf"(?:{'|'.join(alternatives)}){LABEL_END}",
        re.IGNORECASE,
    )
    return [path for path in paths if heading.match(path.rsplit(" > ", 1)[-1].strip())]


def resolve_section(token: str, paths: list[str]) -> str:
    matches = matching_sections(token, paths)
    return matches[0] if len(matches) == 1 else ""
