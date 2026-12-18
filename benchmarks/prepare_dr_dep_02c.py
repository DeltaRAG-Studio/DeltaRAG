"""Optional custodian-side projection of the two locked AI development batches.

No text, free-form answers or original task IDs are exported. This is a small set
of source-specific adapters, not a general extractor or a new blind evaluation.
"""

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from datetime import date
from pathlib import Path

US = {"K7": "size", "Q4": "income", "V2": "acquisition"}
SECOND = {"p": "rates1", "q": "rates2", "w": "wages", "u": "accounts", "v": "contracts"}
FAMILY = {"size": "far", "acquisition": "far", "rates1": "rates", "rates2": "rates"}
TERMS = {
    "size standard": ("sba", "size", "schedule"),
    "poverty guidelines": ("hhs", "income", "schedule"),
    "micro-purchase threshold": ("far", "micro", "limit"),
    "simplified acquisition threshold": ("far", "simplified", "limit"),
}


def digest(text):
    normalized = " ".join(unicodedata.normalize("NFKC", text).split())
    if not normalized:
        raise ValueError("empty projection")
    return hashlib.sha256(normalized.encode()).hexdigest()


def clause(text, **fields):
    return {"body": digest(text), "fields": {k: digest(v) for k, v in fields.items()}}


def one(pattern, text):
    (match,) = re.findall(pattern, text, re.MULTILINE)
    return match


def snapshot(doc, clauses, start=None):
    return {"doc": doc, "clauses": clauses, "start": start}


def us_snapshot(text):
    if "NAICS codes |" in text:
        table = text.split("\n", 1)[1]
        if "Footnotes" not in table:
            raise ValueError("incomplete schedule")
        return snapshot("sba", {"size": clause(table, schedule=table)})
    if "Poverty Guidelines for Alaska" in text:
        tables = re.findall(r"\d{4} Poverty Guidelines for [\s\S]+?each additional person\.", text)
        if len(tables) != 3:
            raise ValueError("incomplete regions")
        rows = "\n".join(tables)
        # Keep region, household size and increment, strip running page/year markers.
        schedule = re.sub(r"\[\[Page \d+\]\]|\d{4} (?=Poverty Guidelines)", "", rows)
        return snapshot("hhs", {"income": clause(schedule, schedule=schedule)})
    definitions = {}
    for term, (_, key, _) in TERMS.items():
        if term.endswith("threshold"):
            body = one(rf"(?i:^{term} means) ([\s\S]+?)(?=\n\n[A-Z])", text)
            definitions[key] = clause(body, limit=body)
    return snapshot("far", definitions)


def eu_snapshot(text, locator):
    doc = locator.split()[0]
    if "Article 3 Categories" in text:
        article = one(r"^Article 3 Categories .+$", text)
        parts = re.split(r" (?=(?:[1-9]|1[0-3])\. [A-Z])", article)
        if len(parts) != 14:
            raise ValueError("incomplete Article 3")
        conditions = " ".join(parts[9:])
        fields = {"sme": " ".join(parts[1:4]) + " " + conditions, "2": parts[2] + " " + conditions}
        return snapshot(doc, {"3": clause(article, **fields)})
    lead, *rows = re.split(r" (?=\([a-d]\) EUR )", text)
    if [row[1] for row in rows] != list("abcd"):
        raise ValueError("incomplete or ambiguous Article 4")
    # The common tax/scope preamble applies to every row, not just the first.
    return snapshot(doc, {"4": clause(text, **{r[1]: lead + " " + r for r in rows})})


def second_snapshot(item):
    text = item["text"]
    if "LPR" in text:
        y, m, d = one(r"^(\d+)年(\d+)月(\d+)日", text)
        rates = re.findall(r"(\d+年期(?:以上)?)LPR为([\d.]+%)", text)
        if len(rates) != 2 or len(dict(rates)) != 2:
            raise ValueError("ambiguous tenor")
        # Exclude the announcement dateline and issuer for both field and full-clause arms.
        quote = text[text.index(rates[0][0] + "LPR为") :]
        fields = {term: term + value for term, value in rates}
        return snapshot(
            "lpr", {"quote": clause(quote, **fields)}, date(int(y), int(m), int(d)).isoformat()
        )
    if "月计薪天数" in text:
        _, body = text.split("二、")
        formula = one(r"月计薪天数[：＝](.+)$", body)
        return snapshot("labour", {"conversion": clause(body, paid_days=formula)})
    return eu_snapshot(text, item["locator"])


def request(text, query="", locator=""):
    """A and question only. No result, evidence locators, new B or task ID."""
    lower = text.lower()
    for term, (doc, section, slot) in TERMS.items():
        if term in lower:
            if "designated in the contract" in lower:
                cue = "contract"
            elif doc == "sba" and not re.search(r"121\.201|\b(assign|apply|amend)\b", lower):
                cue = "mention"
            else:
                cue = "use"
            return doc, section, slot, cue, "-"
    if "贷款市场报价利率" in text:
        term = one(r"([一二三四五\d]年期(?:以上)?)贷款市场报价利率", text.split("。")[0])
        dates = re.findall(r"\d{4}-\d{2}-\d{2}", query)
        return (
            "lpr",
            "quote",
            term.translate(str.maketrans("一二三四五", "12345")),
            "use",
            dates[0] if dates else "-",
        )
    if "月计薪天数" in text:
        cue = "use" if re.search("按照国家.*规定执行", text) else "literal"
        return "labour", "conversion", "paid_days", cue, "-"
    if "Article " in text:
        points = re.findall(r"只评 \(([a-z])\)", query)
        if points:
            text = one(rf"\({points[0]}\) for ([^;]+)", text)
        docs = re.findall(r"Directive (\d+/\d+/EU)", text)
        if len(docs) > 1:
            raise ValueError("ambiguous source document")
        doc = docs[0] if docs else locator.split()[0]
        section, sub = re.findall(r"Article (\d+)(?:\((\d+)\))?", text)[-1]
        row = re.findall(r"point \(([a-z])\)", text)
        slot = row[0] if row else sub or ("sme" if "SMEs" in text else "-")
        return doc, section, slot, "use", "-"
    return "-", "-", "-", "absent", "-"


def reference(label, anchor):
    """Independent translation of adjudicated locators for scoring only."""
    if label not in ("changed", "equivalent", "internal"):
        return label, "-", "-", "-"
    for marker, target in [
        ("NAICS", ("sba", "size", "schedule")),
        ("三地区表", ("hhs", "income", "schedule")),
        ("Micro-purchase threshold", ("far", "micro", "limit")),
        ("Simplified acquisition threshold", ("far", "simplified", "limit")),
        ("一年期", ("lpr", "quote", "1年期")),
        ("月计薪天数", ("labour", "conversion", "paid_days")),
        ("第3(1", ("2013/34/EU", "3", "sme")),
        ("第3(2", ("2013/34/EU", "3", "2")),
    ]:
        if marker in anchor:
            return label, *target
    return label, "2014/24/EU", "4", one(r"第4\(([a-z])\)", anchor)


def results(path):
    with path.open(encoding="utf-8-sig") as source:
        return list(csv.DictReader(source))


def prepare(root, out):
    first, second = root / "ai-v1", root / "ai-v2"
    windows, requests, targets = {}, [], []

    def add_reference(uid, label, old, new):
        target = reference(label, old)
        if target != reference(label, new):
            raise ValueError("inconsistent old/new reference")
        targets.append((uid, *target))

    def window(event, batch, pair):
        windows[event] = {"batch": batch, "family": FAMILY.get(event, event), "pair": pair}

    for packet, event in US.items():
        folder = first / "J" / packet
        window(event, 1, [us_snapshot((folder / f"B{i}.txt").read_text()) for i in (0, 1)])
        paragraphs = re.findall(r"^(P\d+) \| (.+)$", (folder / "A.txt").read_text(), re.MULTILINE)
        for anchor, text in paragraphs:
            # Preserve the original sampling frame, not all 239 FAR-related paragraphs.
            n = int(anchor[1:])
            if packet == "V2" and not (174 <= n <= 188 or 217 <= n <= 231):
                continue
            key = packet + anchor
            requests.append((digest(key)[:12], event, digest(key)[:12], *request(text)))
    for r in results(first / "AI-盲评-逐段结果.csv"):
        uid = digest(r["packet"] + r["anchor"])[:12]
        label = {"not_applicable": "outside", "unknown": "unresolved"}.get(
            r["final_meaning"], r["final_meaning"]
        )
        add_reference(uid, label, r["old_anchor"], r["new_anchor"])

    extracts = json.loads((second / "control/extracts.json").read_text())
    tasks = json.loads((second / "control/tasks.json").read_text())
    for b, event in SECOND.items():
        window(event, 2, [second_snapshot(extracts[b + i]) for i in "01"])
    labels = {
        "目标变化": "changed",
        "困难负例": "equivalent",
        "同文不变对照": "internal",
        "待核": "unresolved",
        "无依赖": "outside",
        "历史锁定": "outside",
        "仅提及": "outside",
    }
    answers = results(second / "AI-盲评-逐题结果.csv")
    for i, ((a, b, query, _), r) in enumerate(zip(tasks, answers, strict=True)):
        item = extracts[a]
        if (
            r["题号"] != ("CN" if i < 6 else "EU") + f"{i % 6 + 1:02}"
            or query != r["问题"]
            or item["locator"] != r["甲定位"]
            or any(
                extracts[b + j]["locator"] != r[k] for j, k in zip("01", ["乙旧定位", "乙新定位"])
            )
        ):
            raise ValueError("misaligned task and answer")
        uid = digest(a + b + query)[:12]
        features = request(item["text"], query, item["locator"])
        requests.append((uid, SECOND[b], digest(a)[:12], *features))
        add_reference(uid, labels[r["类别"]], r["旧证据"], r["新证据"])

    if (
        len(requests) != 72
        or len(targets) != 72
        or len({r[0] for r in requests} & {r[0] for r in targets}) != 72
    ):
        raise ValueError("incomplete or duplicated AI development units")
    out.mkdir(parents=True, exist_ok=False)
    (out / "windows.json").write_text(
        json.dumps(windows, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    for name, header, rows in [
        ("requests", "id event paragraph doc clause slot cue at", requests),
        ("references", "id label doc clause slot", targets),
    ]:
        with (out / f"{name}.tsv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter="\t", lineterminator="\n")
            writer.writerow(header.split())
            writer.writerows(sorted(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    prepare(args.root, args.out)
