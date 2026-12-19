"""Experimental, closed-registry locator. No labels, questions, engine or IO.

Coordinates are half-open Unicode character intervals in the *original*
extraction. Normalization is only for comparing text, never calculating offsets.
"""

import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

CFR = re.compile(
    r"(?<!\w)(?:(\d{1,2}) CFR (?:part )?|\(?FAR\)? )"
    r"(\d+(?:\.\d+[\w-]*)?)((?:\([A-Za-z0-9]+\))*)(?!\w|\.\d)"
)
EU = re.compile(r"\b(Directive|Regulation) (?:\(EU\) )?(?:No\.? )?(\d+)/(\d+)(?:/EU)?(?![\w/])")
ARTICLE = re.compile(
    r"(?:point \((\w+)\) of )?Article (\d+)((?:\(\w+\))*)"
    r"(?:, (?:second paragraph, )?point \((\w+)\),?)? of $"
)
ZH = r"[零一二三四五六七八九十百]+"
ROMAN = [
    "i",
    "ii",
    "iii",
    "iv",
    "v",
    "vi",
    "vii",
    "viii",
    "ix",
    "x",
    "xi",
    "xii",
    "xiii",
    "xiv",
    "xv",
    "xvi",
    "xvii",
    "xviii",
    "xix",
    "xx",
]
DATE = re.compile(r"\b(?:as of|in effect (?:on|immediately before)) [A-Z][a-z]+ \d{1,2}, \d{4}\b")
LOCK = re.compile(
    r"\b(?:in effect )?(?:on|as of) the date of (?:the )?(?:sub)?contract(?: award)?\b",
    re.IGNORECASE,
)


def clean(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def qualification(a, start, end):
    # Attach local time language to a citation, not every 'contract' in A.
    after = re.split(r"[.;] |(?:\d+ CFR |§ )", a[end : end + 135], maxsplit=1)[0]
    if re.search(r"\b(?:notwithstanding|except for|formerly)\s*$", a[:start], re.IGNORECASE):
        return "exception"
    if DATE.match(after.lstrip(" ,)")):
        return "date"
    lock = LOCK.search(after)
    if lock:
        pre = after[: lock.start()].strip(" ,)")
        if not pre or re.fullmatch(r"subpart \w+ and appendi(?:x|ces) [A-Z]+(?: and [A-Z]+)?", pre):
            return "lock"
        return "scope"
    return "open"


def tokens(raw):
    return tuple(re.findall(r"\((\w+)\)", raw))


def paths(path, tail):
    """Sibling lists and bounded ranges. Never generate unmentioned descendants."""
    yield path
    while path:
        m = re.match(r"(,? (?:and |or )?| through )((?:\(\w+\))+)", tail)
        if not m:
            return
        tail = tail[m.end() :]
        other = tokens(m[2])
        if len(other) > len(path):
            return
        right = path[: -len(other)] + other
        if m[1] == " through " and path[:-1] == right[:-1]:
            seq = ROMAN if path[-1] in ROMAN else list(map(str, range(1, 101)))
            if path[-1] in seq and right[-1] in seq:
                for item in seq[seq.index(path[-1]) + 1 : seq.index(right[-1])]:
                    yield (*path[:-1], item)
        yield right
        path = right


def references(a):
    """Emit identity independently of supported syntax. A part is not a section."""
    for m in CFR.finditer(a):
        doc = f"{m[1] or '48'} CFR {m[2]}"
        exact = "." in m[2]
        mode = qualification(a, *m.span())
        choices = list(paths(tokens(m[3]), a[m.end() :]))
        # E.g. paragraphs (2) and (4) of Rule 20(a) ... (17 CFR 99.20(a)).
        if m[3] and exact:
            prefix = re.search(
                r"paragraphs ((?:\(\d+\)(?:,? (?:and |or )?)?)+) of rule "
                + re.escape(m[2].split(".")[1] + m[3])
                + r".{0,80}$",
                a[max(0, m.start() - 170) : m.start()],
                re.IGNORECASE,
            )
            if prefix:
                choices = [tokens(m[3]) + (k,) for k in tokens(prefix[1])]
        yield doc, exact, mode, choices
    for m in EU.finditer(a):
        # Old "No 910/2014" vs modern "2014/65/EU" / "(EU) 2019/944".
        year, serial = (m[3], m[2]) if "No" in m[0] or len(m[2]) != 4 else (m[2], m[3])
        key = ("L" if m[1] == "Directive" else "R") + year + "/" + serial
        art = ARTICLE.search(a[: m.start()])
        if not art:
            yield key, False, "scope", [()]
            continue
        point = art[1] or art[4]
        path = tokens(art[3]) + ((point,) if point else ())
        yield key + "#" + art[2], True, qualification(a, *m.span()), [path]
    for m in re.finditer(r"《([^》]+)》", a):
        rest = a[m.end() :]
        items = re.match(rf"第{ZH}条(?:、第{ZH}条)*", rest)
        ids = re.findall(rf"第({ZH})条", items[0]) if items else []
        mode = "open" if ids else "scope"
        yield m[1], True, mode, [(v,) for v in ids] or [()]


def words(s):
    """Small mechanical plural/spacing normalization, not semantic equivalence."""
    return " ".join(
        w[:-3] + "y"
        if w.endswith("ies")
        else w[:-1]
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss")
        else w
        for w in re.findall(r"[a-z0-9]+", s.casefold())
    )


def between(text, matches):
    for i, m in enumerate(matches):
        stop = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        yield m, (m.start(), m.start() + len(text[m.start() : stop].rstrip()))


def us_index(text):
    """Index paragraphs and glossary heads. Keep lead sentence and subtree separate."""
    spans = list(between(text, list(re.finditer(r"(?m)^.+$", text))))
    fields = defaultdict(list)
    stack, nodes = [], []
    for i, (m, interval) in enumerate(spans):
        line = m[0]
        marker = re.match(r"^\((\w+)\)", line)
        if not marker:
            stack = []
            head = re.match(
                r"([A-Z][^.:;—]{0,82}?) (?:generally )?(?:means\b|has the meaning\b)", line
            )
            if head:
                end = i
                while end + 1 < len(spans) and spans[end + 1][0][0].startswith(("(", "Note ")):
                    end += 1
                label = re.sub(r" \([A-Z]+\)$", "", head[1])
                label = label.split(" or ")[0]
                fields[("term", words(label))].append(((interval[0], spans[end][1][1]), None))
            continue
        tag = marker[1]
        if tag.isdigit():
            level = 1
        elif tag.isupper():
            level = 3
        else:
            level = 2 if tag in ROMAN and len(stack) >= 2 else 0
        if level > len(stack):
            continue
        stack = stack[:level]
        key = tuple(item[0] for item in stack) + (tag,)
        lead = stack[-1][1] if stack else None
        stack.append((tag, interval))
        nodes.append((key, i, lead))
    for j, (key, start, lead) in enumerate(nodes):
        end = start
        for child, i, _ in nodes[j + 1 :]:
            if i != end + 1 or len(child) <= len(key) or child[: len(key)] != key:
                break
            end = i
        fields[("path", key)].append(((spans[start][1][0], spans[end][1][1]), lead))
    return fields


def eu_index(text):
    fields = defaultdict(list)
    head = re.match(r"Article \d+ Definitions (1\. )?", text)
    if head:
        prefix = ("1",) if head[1] else ()
        starts = list(re.finditer(r"(?<!\d)\((\d+[a-z]?)\) ‘", text))
        for m, interval in between(text, starts):
            fields[("path", prefix + (m[1],))].append((interval, None))
    else:
        # Consecutive numbered paragraphs only. "50. Member States ..." is not §50.
        starts = []
        for m in re.finditer(r"\b(\d+)\. (?=[A-Z])", text):
            if int(m[1]) == len(starts) + 1:
                starts.append(m)
        for m, interval in between(text, starts):
            fields[("path", (m[1],))].append((interval, None))
            for k, part, lead in criteria(text, interval):
                fields[("child", (m[1], k))].append((part, lead))
    return fields


def criteria(text, interval):
    """Optional granular view; do not add children to main task counts."""
    left, right = interval
    pos = text.find(": (a) ", left, right)
    if pos < 0:
        return
    lead_end = pos + 1
    pos += 2
    for token in "abcdefghijklmnopqrstuvwxyz":
        m = re.compile(r"\(([a-z])\) [^;]+?(;|\.(?= |$))").match(text, pos, right)
        if not m or m[1] != token:
            return
        yield token, m.span(), (left, lead_end)
        if m[2] == ".":
            return
        pos = m.end() + 1


@lru_cache(maxsize=64)
def index(doc, text):
    if " CFR " in doc:
        return us_index(text)
    if "#" in doc:
        if not text.startswith("Article " + doc.split("#")[1] + " "):
            return {}
        return eu_index(text)
    fields = defaultdict(list)
    for m, interval in between(text, list(re.finditer(rf"第({ZH})条", text))):
        fields[("path", (m[1],))].append((interval, None))
    return fields


def named(a, fields):
    """Require a literal noun phrase, preferring maximal over nested terms."""
    cue = CFR.search(a)
    if not cue:
        return set()
    left = a[max(0, cue.start() - 165) : cue.start()]
    right = a[cue.end() : cue.end() + 85]
    # A leading section reference may precede the name instead.
    region = left if len(words(left)) >= 5 else right
    phrase = " " + words(re.sub(r"\([A-Z]{2,}\)", "", region)) + " "
    matched = {key for kind, key in fields if kind == "term" and " " + key + " " in phrase}
    return {
        ("term", key)
        for key in matched
        if not any(key != other and " " + key + " " in " " + other + " " for other in matched)
    }


def coordinated(a, text, fields):
    # Bare article with a coordinated phrase, e.g. ‘red, green and blue boxes’.
    m = re.search(r"([\w-]+(?:, [\w-]+)* and [\w-]+) (\w+) as defined in Article \d+ of ", a)
    if not m:
        return set()
    terms = [words(term + " " + m[2]) for term in re.split(r", | and ", m[1])]
    result = set()
    for key, values in fields.items():
        if key[0] == "path" and len(values) == 1:
            start, stop = values[0][0]
            head = " " + words(text[start : min(start + 135, stop)]) + " "
            if any(" " + term + " " in head for term in terms):
                result.add(key)
    return result


def field_hit(old, new, pair, kind):
    cores, contexts, values, leads = [], [], [], []
    for (interval, parent), text in zip((old, new), pair):
        cores.append(list(interval))
        contexts.append(list(parent) if parent else None)
        values.append(clean(text[slice(*interval)]))
        leads.append(clean(text[slice(*parent)]) if parent else None)
    return {
        "by": kind,
        "at": cores,
        "lead": contexts,
        "changed": values[0] != values[1],
        "context": leads[0] != leads[1],
    }


def project(a, doc, pair, mentions, unique):
    """Request from A + old B only. Require unique evidence at both ends."""
    exact = any(item[0] for item in mentions)
    applicable = [m for m in mentions if m[0] == exact]
    modes = {m[1] for m in applicable}
    mode = modes.pop() if len(modes) == 1 else "scope"
    summary = {
        "match": "section" if exact else "parent",
        "time": mode,
        "parent": clean(pair[0]) != clean(pair[1]),
        "gaps": [],
        "hits": [],
    }
    if not exact:
        summary["gaps"] = ["parent-only"]
        return summary
    before, after = (index(doc, text) for text in pair)
    selected = set()
    for _, _, path in applicable:
        names = named(a, before) if unique and len(path) < 2 else set()
        if path and ("path", path) in before:
            selected.add(("path", path))
        elif names and (not path or not any(k[0] == "path" for k in before)):
            selected.update(names)
        elif path:
            selected.add(("path", path))
        elif unique and "#" in doc:
            selected.update(coordinated(a, pair[0], before))
    if not selected:
        summary["gaps"].append("no-field")
    requested = {path for kind, path in selected if kind == "path"}
    selected.update(key for key in before if key[0] == "child" and key[1][:-1] in requested)
    for key in sorted(selected):
        first, second = before.get(key, ()), after.get(key, ())
        if len(first) != 1 or len(second) != 1:
            if key[0] != "child":
                summary["gaps"].append(
                    "ambiguous" if max(len(first), len(second)) > 1 else "missing"
                )
            continue
        summary["hits"].append(field_hit(first[0], second[0], pair, key[0]))
    return summary


def locate(excerpt, registry):
    if not excerpt.strip() or any(
        len(values) != 2 or not all(t.strip() for t in values) for values in registry.values()
    ):
        raise ValueError("missing evidence")
    a = clean(excerpt)
    refs = list(references(a))
    unique = len({r[0] for r in refs if r[1]}) == 1
    offered = defaultdict(list)
    for key, exact, mode, options in refs:
        for doc in sorted(registry):
            sep = "." if " CFR " in key else "#"
            if doc == key or (not exact and doc.startswith(key + sep)):
                offered[doc].extend((exact, mode, path) for path in options)
    return {
        "recognized": len({r[0] for r in refs}),
        "contract": bool(re.search(r"\bcontracts?\b|合同", a, re.IGNORECASE)),
        "docs": {
            doc: project(a, doc, registry[doc], offered[doc], unique) for doc in sorted(offered)
        },
    }
