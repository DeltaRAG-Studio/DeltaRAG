"""Check the 02F projections against locally held, byte-pinned public records.

No network, model, response keys, or dependency on DeltaRAG. See the report for
the two exact prior scripts and the optional PDF dependency. Never use this as
a general purpose reference extractor: the span index is supplied by a curator.
"""

import argparse
import csv
import hashlib
import json
import re
import runpy
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02f"
PARSER_SHA256 = "5027aa2e191abc32ce9cb0d63dbe86a3f74581eca9a4a8a61602d737a12bef47"
POLICY_SHA256 = "7d893af197902764cd64929fe203f723a32bd9a7cee13fe094fd454abaa8eb5a"
QUANTITY = re.compile(r"\$\d[\d,]*(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:%|percent\b|days?\b|years?\b|日)")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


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


def extract(filename, raw):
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
        text = " ".join(eu_page(page.get_text()) for page in pdf[:36])
    n = 4 if filename[1:10] in ("2013R0575", "2014L0065") else (3 if "R1805" in filename else 2)
    start = f"Article {n} Definitions"
    return re.split(rf"Article {n + 1} (?=[A-Z])", text[text.index(start) :])[0]


def read_sources(folder, manifest):
    texts = {}
    for row in manifest:
        name = row["file"]
        if name in texts or Path(name).name != name:
            raise ValueError("invalid or duplicate file name")
        raw = (folder / name).read_bytes()
        if digest(raw) != row["sha256"]:
            raise ValueError(f"source bytes differ: {name}")
        texts[name] = extract(name, raw)
        if digest(texts[name].encode()) != row["text_sha256"]:
            raise ValueError(f"extraction drift: {name}")
    return texts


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


def source_id(text):
    """Parse a unique document identifier from A, never from the offered B list."""
    ids = {
        f"{title} CFR {part}"
        for title, part in re.findall(r"\b(\d{1,2}) CFR (?:part )?(\d+)\b", text)
    }
    ids.update(re.findall(r"Directive (\d{4}/\d+/EU)\b", text))
    ids.update(re.findall(r"Directive \(EU\) \d{4}/\d+\b", text))
    ids.update(re.findall(r"《(保障中小企业款项支付条例)》", text))
    return ids.pop() if len(ids) == 1 else "-"


def delta(before, after):
    return "same" if normalized(before) == normalized(after) else "changed"


def project(row, texts, parser):
    originals = [span(texts[f], cuts) for f, cuts in row["a"]]
    if len(set(originals)) != 1:
        raise ValueError(f"A changed: {row['id']}")
    a = originals[0]
    native = list(parser["request"](a, locator=row["anchor"]))
    features = {
        "native": native,
        "doc": source_id(a),
        "contract": bool(re.search(r"\bcontracts?\b|合同", a, re.IGNORECASE)),
        "directive": "Directive" in a,
        "deltas": [],
    }
    for source in row["sources"]:
        body, fields = [], []
        for filename, offsets in source["pair"]:
            parent = texts[filename]
            body.append(parent)
            fields.append(span(parent, offsets))
            # Missing support must remain visible. A future supported family needs its
            # own native projection; never replace an unsupported field by curated text.
            try:
                if filename.endswith(".xml"):
                    parser["us_snapshot"](parent)
                else:
                    parser["second_snapshot"]({"text": parent, "locator": source["doc"]})
            except ValueError:
                continue
            raise ValueError("native parser accepted a parent: check native field coverage")
        amounts = [QUANTITY.findall(normalized(text)) for text in fields]
        quantity = None
        if all(amounts):
            quantity = "same" if amounts[0] == amounts[1] else "changed"
        features["deltas"].append([delta(*body), delta(*fields), quantity])
    return features, a


def verify(folder, parser_path, policy_path, evidence=EVIDENCE):
    for path, expected in [(parser_path, PARSER_SHA256), (policy_path, POLICY_SHA256)]:
        if digest(path.read_bytes().replace(b"\r\n", b"\n")) != expected:
            raise ValueError(f"wrong frozen code: {path.name}")
    parser, policy = runpy.run_path(str(parser_path)), runpy.run_path(str(policy_path))
    with (evidence / "sources.tsv").open(encoding="utf-8") as fp:
        texts = read_sources(folder, csv.DictReader(fp, delimiter="\t"))
    replay = runpy.run_path(str(Path(__file__).with_name("run_dr_dep_02f.py")))
    if replay["ARMS"] != policy["ARMS"]:
        raise ValueError("policy set changed")
    checks = 0
    for line in (evidence / "inputs.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        features, text = project(row, texts, parser)
        if features != row["features"]:
            raise ValueError(f"projection drift: {row['id']}")
        for track, req, candidates in replay["scenarios"](row):
            for candidate in candidates:
                for arm in policy["ARMS"]:
                    decide = policy["decide"]
                    redacted = "Directive" if features["directive"] else ""
                    if decide(arm, req, candidate, text) != replay["decide"](
                        arm, req, candidate, redacted
                    ):
                        raise ValueError(f"redaction changed action or reason: {row['id']} {track}")
                    checks += 1
    return {"files": len(texts), "identical_actions_and_reasons": checks}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("parser", type=Path)
    cli.add_argument("policy", type=Path)
    args = cli.parse_args()
    print(json.dumps(verify(args.folder, args.parser, args.policy)))
