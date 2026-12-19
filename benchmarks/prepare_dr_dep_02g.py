"""Offline verification of DR-DEP-02G against locally held historical records.

The locator gets one unchanged A and a dated registry of full B sections, never
the references, ballots, IDs, file names or a question. No network or model.
"""

import argparse
import csv
import hashlib
import json
import re
import runpy
import unicodedata
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "evidence/dr-dep-02g"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


# Keep #77's extraction byte-compatible, including page and footnote cleanup.
class ArticleText(HTMLParser):
    """Only for the two Chinese HTML snapshots in the manifest."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden -= 1

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append("".join(text.split()))


def eu_page(text):
    # Same line-based cleanup throughout the English definition articles.
    text = re.sub(r"\xad\s*", "", text)
    text = re.sub(r"(?<=\w)-[ \t]*\n(?=[a-z])", "-", text)
    text = re.sub(r"(?m)^0\d{4}[RL]\d+ — EN — [0-9.]+ — [0-9.]+ — \d+ *$", "", text)
    text = re.sub(r"(?m)^[▼►◄][A-Z0-9 ]+$", "", text)
    text = re.sub(r"(?m)^ ?\( \d+ \) .+[\s\S]*", "", text)
    text = re.sub(r"(?m)^EN\s*Official Journal of the European Union[\s\S]*", "", text)
    text = re.sub(r"(?m)^(?:EN *)?\n*L \d+/\d+ +\n\s*.*?$", "", text)
    text = re.sub(r"\( \d+ \)", "", text)
    return normalized(re.sub(r" +([;:,.])", r"\1", text))


def extract(filename, raw, mode):
    if filename.endswith(".xml"):
        return "\n".join(
            " ".join("".join(node.itertext()).split())
            for node in ElementTree.fromstring(raw).iter("P")
        )
    if filename.endswith(".html"):
        reader = ArticleText()
        reader.feed(raw.decode("utf-8"))
        return "".join(reader.parts)
    import pymupdf

    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if filename.startswith("cn-"):
            return "".join(re.sub(r"^-\d+-", "", "".join(page.get_text().split())) for page in pdf)
        pages = [page.get_text() for page in pdf[:36]]
        if mode.startswith("journal"):
            # OJ running footer alternates date and page on facing pages.
            pages = [
                re.split(r"(?m)^EN *$\n(?=\d{1,2}\.\d{1,2}\.\d{4}|L \d+/)", p)[0] for p in pages
            ]
        text = " ".join(eu_page(p) for p in pages)
    if mode in {"journal", "consolidated"}:
        return text
    if mode.endswith("-definitions"):
        start = text.index("Article 3 Definitions")
        return text[start : text.index("Article 4 ", start)].strip()
    if mode == "categories":
        start = text.index("Article 3 Categories of undertakings and groups")
        return text[start : text.index("CHAPTER 2 GENERAL PROVISIONS", start)].strip()
    n = 4 if filename[1:10] in ("2013R0575", "2014L0065") else (3 if "R1805" in filename else 2)
    start = f"Article {n} Definitions"
    return re.split(rf"Article {n + 1} (?=[A-Z])", text[text.index(start) :])[0]


def span(text, offsets):
    pieces = []
    cursor = 0
    for start, stop in offsets:
        if not cursor <= start < stop <= len(text):
            raise ValueError("invalid or overlapping span")
        pieces.append(text[start:stop])
        cursor = stop
    value = "\n".join(pieces)
    if not value.strip():
        raise ValueError("empty span")
    return value


def load_sources(folders, evidence=EVIDENCE):
    texts = {}
    with (evidence / "sources.tsv").open(encoding="utf-8") as fp:
        for row in csv.DictReader(fp, delimiter="\t"):
            name = row["file"]
            if name in texts or Path(name).name != name:
                raise ValueError("invalid or duplicate source")
            file = next((d / name for d in folders if (d / name).is_file()), None)
            if file is None:
                raise FileNotFoundError(name)
            raw = file.read_bytes()
            if digest(raw) != row["sha256"]:
                raise ValueError(f"source drift: {name}")
            text = extract(name, raw, row["mode"])
            if digest(text.encode()) != row["text_sha256"]:
                raise ValueError(f"extraction drift: {name}")
            texts[name] = text
    return texts


def task_key(text, days, locations):
    # Labels, manually selected B fields, task IDs and input order cannot break ties.
    payload = json.dumps([days, locations, text], ensure_ascii=False, separators=(",", ":"))
    return digest(payload.encode())[:16]


def check_pair(files, dates):
    if (
        len(files) != 2
        or len(dates) != 2
        or not date.fromisoformat(dates[0]) < date.fromisoformat(dates[1])
    ):
        raise ValueError("expected two ordered snapshots")
    for file, day in zip(files, dates):
        if file.endswith(".xml") and not file.endswith(f"-{day}.xml"):
            raise ValueError(f"wrong archive day: {file}")
        match = re.fullmatch(r"0\d{4}[LR]\d+-(\d{8})\.pdf", file)
        if match and date.fromisoformat(match[1]) > date.fromisoformat(day):
            raise ValueError(f"future consolidation: {file}")


def inputs(texts, catalog):
    for task in catalog["tasks"]:
        window = catalog["windows"][task["window"]]
        dates = window["dates"]
        if task["panel"] == "probe":
            if len(task["a"]) != 1:
                raise ValueError("probe needs one fixed A")
        else:
            check_pair([name for name, _ in task["a"]], dates)
        excerpts = [span(texts[name], cuts) for name, cuts in task["a"]]
        if len(set(excerpts)) != 1 or task_key(excerpts[0], dates, task["a"]) != task["key"]:
            raise ValueError("unstable or misidentified A")
        registry = {}
        for doc, files in window["pool"].items():
            check_pair(files, dates)
            registry[doc] = tuple(texts[name] for name in files)
        yield task, excerpts[0], registry


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def verify(folders, evidence=EVIDENCE):
    texts = load_sources(folders, evidence)
    catalog = json.loads((evidence / "catalog.json").read_text(encoding="utf-8"))
    locate = runpy.run_path(str(ROOT / "dr_dep_02g_locator.py"))["locate"]
    actual, registries = [], {}
    for task, excerpt, registry in inputs(texts, catalog):
        signals = locate(excerpt, registry)
        if signals != locate(excerpt, dict(reversed(registry.items()))):
            raise ValueError("candidate order affected prediction")
        registries[task["key"]] = registry
        actual.append(
            {
                "key": task["key"],
                "panel": task["panel"],
                "family": task["family"],
                "window": task["window"],
                "signals": signals,
            }
        )
    if actual != read_rows(evidence / "observations.jsonl"):
        raise ValueError("locator output drift")
    # Only after inference: verify every independently curated field against both originals.
    count = 0
    for row in read_rows(evidence / "references.jsonl"):
        for ref in row["targets"]:
            pair = registries[row["key"]][ref["doc"]]
            for i, text in enumerate(pair):
                lead = ref.get("lead", [[], []])[i]
                body = ref["core"][i]
                value = span(text, lead + body)
                if not body or digest(value.encode()) != ref["hash"][i]:
                    raise ValueError(f"wrong target offsets: {row['id']}")
                count += 1
    return {"sources": len(texts), "tasks": len(actual), "checked_endpoints": count}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    print(json.dumps(verify(parser.parse_args().folders)))
