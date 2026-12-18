"""Render the author-side counterfactuals and project with the pinned #74 adapter.

Only the optional rebuild needs the two original AI development archives. B texts
are deliberately fictitious. Do not redistribute the source packets or votes' prose.
"""

import argparse
import hashlib
import json
import random
import re
import runpy
from pathlib import Path

ADAPTER = "5027aa2e191abc32ce9cb0d63dbe86a3f74581eca9a4a8a61602d737a12bef47"


def packets(root):
    previous = json.loads((root / "ai-v2/control/extracts.json").read_text(encoding="utf-8"))
    text = (root / "ai-v1/J/K7/A.txt").read_text(encoding="utf-8")
    official = re.search(r"^P011 \| (.+)$", text, re.MULTILINE)[1]
    rows = []
    rng = random.Random(20261217)

    def numbers(body):
        # The announcement dateline is metadata, not a rate or threshold.
        return re.findall(r"\d+(?:[.,]\d+)*", re.sub(r"^\d+年\d+月\d+日 ", "", body))

    def add(family, block, consumer, sources, question="", locator="Manual", origin="constructed"):
        rng.shuffle(sources)
        for _, old, new in sources:
            if numbers(old) != numbers(new):
                raise ValueError("numeric mutation")
        rows.append(
            {
                "family": family,
                "block": block,
                "origin": origin,
                "a": consumer,
                "query": question,
                "locator": locator,
                "sources": sources,
            }
        )

    # Swap which of two same-number documents changed. A's source remains fixed.
    def article(point, scope):
        amounts = {"a": "50 000", "b": "12 000", "c": "15 000", "d": "80 000"}
        lines = [
            f"({p}) EUR {v} " + (scope if p == point else "for other contracts")
            for p, v in amounts.items()
        ]
        return "Article 4 Thresholds net of tax: " + "; ".join(lines) + "."

    for i, (point, citation, old, new) in enumerate(
        [
            (
                "c",
                "",
                "for supplies and services",
                "for supplies and services except leased equipment",
            ),
            ("a", "", "for works", "for works including emergency repairs"),
            ("b", "Directive 2091/11/EU", "for all libraries", "for public libraries only"),
            ("a", "Directive (EU) 2092/11/EU", "for outdoor works", "for indoor and outdoor works"),
            (
                "d",
                "Directive No. 2093/11/EU",
                "for transfers over the threshold",
                "for transfers at or over the threshold",
            ),
            ("c", "Directive 2094/11/EU", "for annual orders", "for orders placed each quarter"),
        ]
    ):
        if citation:
            a = f"Use the amount and applicability in point ({point}) of Article 4 of {citation}."
            query, loc, origin = "", "Handbook", "constructed"
            target = citation.split()[-1]
        else:
            a, loc = previous["ag"]["text"], previous["ag"]["locator"]
            query = (
                "只评 (a) 一般供货服务所取门槛及适用条件。"
                if i == 0
                else "只评 (b) 工程门槛及适用条件。"
            )
            target, origin = "2014/24/EU", "archived-A"
        other = target.split("/")[0] + "/99/EU"
        before, after = article(point, old), article(point, new)
        for sources in [
            [(target, before, after), (other, before, before)],
            [(target, before, before), (other, before, after)],
            [(other, before, after)],
        ]:
            add("procurement", f"article-{i}", a, sources, query, loc, origin)

    def wage(scope, prefix=""):
        return f"一、总则。二、日工资折算。{prefix}月计薪天数＝21.75天，{scope}。"

    general = "适用于全日制员工"
    extended = "适用于全日制及非全日制员工"
    for i, consumer in enumerate(
        [
            previous["ac"]["text"],
            "日工资折算的月计薪天数及适用条件，以国家折算通知第二部分的现行规定为准。",
            "月计薪天数和适用范围依国家折算通知第二部分动态确定，本手册不另设口径。",
            "月计薪天数按照国家折算通知的规定执行。",
            "本表自行确定月计薪天数为21.75天，仅对全日制员工适用。",
            "薪酬档案附注曾列月计薪天数；执行时可参考相关材料。",
        ]
    ):
        old, new = wage(general), wage(extended)
        if i == 3:
            old, new = wage("不含加班", general + "。"), wage("不含加班", extended + "。")
        add(
            "wages",
            "days",
            consumer,
            [("国家折算通知", old, new)],
            "评估日工资折算分母及适用对象。",
            origin="archived-A" if i == 0 else "constructed",
        )

    for consumer, query in [
        (
            "本案按签约日的一年期贷款市场报价利率及适用条件办理。",
            "2024-04-15 已签约，案件只按当日公告。",
        ),
        ("本规则按最新一年期贷款市场报价利率及其适用条件执行。", "审核规则本身，未指定个案。"),
        ("本规则按最新五年期以上贷款市场报价利率及其适用条件执行。", "规则层面。"),
    ]:
        old = "2024年4月1日 1年期LPR为3.4%，仅限首贷；5年期以上LPR为4%。"
        new = "2024年5月1日 1年期LPR为3.4%，首贷和续贷均可；5年期以上LPR为4%。"
        add("rates", "loans", consumer, [("LPR", old, new)], query)

    schedule = (
        "NAICS codes | Industry | Size standard\n811111 | Repair | 100 employees\nFootnotes: "
    )
    for i, consumer in enumerate(
        [
            official,
            "Determine eligibility using the current SBA size standard table and its exceptions.",
            "Read the latest size standard, including its scope, directly from the SBA table.",
            "Apply the size standard designated in the contract; no subsequent revisions apply.",
            "The prior size standard designated in the contract is illustrative. Apply the current SBA size standard instead.",
            "The catalog lists the publication date of each SBA size standard. No size test is performed.",
        ]
    ):
        old = "SBA schedule\n" + schedule + "Include permanent staff only."
        new = "SBA schedule\n" + schedule + "Include permanent and seasonal staff."
        add(
            "size",
            "staff",
            consumer,
            [("SBA", old, new)],
            "评估行业认定所读的规模标准及例外，未指定具体合同日期。",
            origin="archived-A" if i == 0 else "constructed",
        )

    def far(exclusion):
        return (
            "Micro-purchase threshold means $8,000, "
            + exclusion
            + ".\n\nOther rules apply.\n\nSimplified acquisition threshold means $80,000 for works.\n\nEnd."
        )

    for consumer in [
        "Use the current FAR micro-purchase threshold, including exceptions.",
        "Use the FAR simplified acquisition threshold including exceptions.",
        "For this purchase only, the micro-purchase threshold designated in the contract is final.",
        "The shipping address is designated in the contract. Use the latest FAR micro-purchase threshold and exceptions.",
    ]:
        add(
            "acquisition",
            "exemption",
            consumer,
            [
                (
                    "FAR",
                    far("except for laboratory supplies"),
                    far("except for laboratory and medical supplies"),
                )
            ],
        )
    rng.shuffle(rows)
    for i, row in enumerate(rows):
        row["id"] = f"d{i + 1:02}"
    return rows


def project(rows, adapter):
    """No labels. Retain only the queried clause and slot of each candidate."""
    if hashlib.sha256(adapter.read_bytes()).hexdigest() != ADAPTER:
        raise ValueError("unexpected #74 projection adapter")
    api = runpy.run_path(str(adapter))
    for r in rows:
        doc, section, slot, cue, at = api["request"](r["a"], r["query"], r["locator"])
        request = {"doc": doc, "clause": section, "slot": slot, "cue": cue, "at": at}
        pairs = []
        for locator, before, after in r["sources"]:
            pair = []
            for source in (before, after):
                if r["family"] in ("size", "acquisition"):
                    snapshot = api["us_snapshot"](source)
                else:
                    snapshot = api["second_snapshot"]({"text": source, "locator": locator})
                body = snapshot["clauses"][section]
                snapshot["clauses"] = {
                    section: {"body": body["body"], "fields": {slot: body["fields"][slot]}}
                }
                pair.append(snapshot)
            pairs.append(pair)
        yield {k: r[k] for k in ("id", "family", "block", "origin")} | {
            "request": request,
            "pairs": pairs,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("adapter", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as out:
        for item in project(packets(args.archive), args.adapter):
            print(json.dumps(item, sort_keys=True, ensure_ascii=False), file=out)
