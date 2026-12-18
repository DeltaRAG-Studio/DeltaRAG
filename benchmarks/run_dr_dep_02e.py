"""Offline three-way binding on prior AI development panels. Review is not a hit."""

import argparse
import csv
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02e"
ARMS = ("I4", "Binding", "Tri", "Tri+ID", "Tri+Evidence", "Tri+Watch")
WITH_TEXT = {"Tri+ID", "Tri+Evidence", "Tri+Watch"}
FULL_ID = r"\d{4}/\d+/EU"
CITATION = re.compile(
    rf"\bpoint \(([a-z])\) of Article (\d+) of Directive\s+(?:(?:\(EU\)|No\.)\s+)?({FULL_ID})(?=\s|[.,;]|$)"
)


def resolve_id(req, text):
    """Only the requested point of a single explicit directive can repair a fallback."""
    original = req["doc"]
    if not text or "Directive" not in text:
        return original
    if re.search(r"\b(?:not|never|unless|ignore|except|repealed|formerly)\b", text, re.IGNORECASE):
        return None
    matches = CITATION.findall(text)
    if len(matches) != 1 or text.count("Directive") != 1 or len(re.findall(FULL_ID, text)) != 1:
        return None
    point, section, doc = matches[0]
    if point != req["slot"] or section != req["clause"]:
        return None
    if re.fullmatch(FULL_ID, original) and doc != original:
        return None
    return doc


def explicit_use(req, text):
    """Narrow, post-hoc grammar for weak cues. Never override a contract marker."""
    if req["cue"] == "literal" and req["doc"] == "labour" and req["slot"] == "paid_days":
        return bool(
            re.fullmatch(
                r"[^。；]*月计薪天数[^。；]*(?:依|以)国家[^。；]*折算[^。；]*(?:为准|动态确定)[^。；]*。?",
                text,
            )
        ) and not re.search(r"不依|不以|不得|并非|仅供|不按|无需", text)
    if req["cue"] == "mention" and req["doc"] == "sba" and req["slot"] == "schedule":
        line = text.lower()
        return bool(
            re.match(r"^(?:use|apply|read|determine \w+ using) (?:the )?(?:current|latest) ", line)
            and "size standard" in line
            and re.search(r"\bsba\b", line)
            and not re.search(r"[.;].+|\b(?:not|never|unless|if|except|ignore|instead)\b", line)
        )
    return False


def binding(arm, req, doc, text):
    """Return the relationship decision and its evidence, not the impact action."""
    if arm == "I4":
        return "match", "unbound"
    if arm == "Binding":
        if req["cue"] in ("literal", "mention", "contract"):
            return "reject", "weak-cue"
        if req["doc"] == "-" or req["cue"] != "use":
            return "unknown", "no-binding"
        return ("match", "identity") if req["doc"] == doc else ("reject", "identity")
    source = resolve_id(req, text) if arm in WITH_TEXT else req["doc"]
    if not source or source == "-":
        return "unknown", "ambiguous-source"
    if source != doc:
        if re.fullmatch(FULL_ID, source) and re.fullmatch(FULL_ID, doc):
            return "reject", "different-directive"
        return "unknown", "unverified-source"
    if req["cue"] == "use":
        return "match", "identity" if source == req["doc"] else "explicit-id"
    if arm in ("Tri+Evidence", "Tri+Watch") and explicit_use(req, text):
        return "match", "explicit-use"
    return "unknown", "weak-cue"


def decide(arm, req, candidate, text=""):
    if arm not in ARMS:
        raise ValueError("unknown arm")
    if req["cue"] == "absent":
        return "miss", "not-discovered"
    doc = candidate.get("doc")
    if not doc:
        return "review", "missing-source"
    dates = candidate.get("dates")
    if not isinstance(dates, list) or len(dates) != 2:
        return "review", "missing-clock"
    pinned = arm != "I4" and req["at"] != "-"
    if any(dates) or pinned:
        try:
            old, new = map(date.fromisoformat, dates)
            at = date.fromisoformat(req["at"]) if pinned else None
        except (ValueError, TypeError):
            return "review", "missing-clock"
        if old >= new:
            return "review", "invalid-order"
        if pinned:
            if old <= at < new:
                return "exclude", "pinned"
            return "review", "uncovered-date"
    state, why = binding(arm, req, doc, text)
    if state != "match":
        return ("exclude" if state == "reject" else "review"), why
    if any(candidate.get(k) not in ("changed", "same") for k in ("body", "field")):
        return "review", "missing-field"
    if candidate["field"] == "changed":
        return "alert", why
    if arm == "Tri+Watch" and candidate["body"] == "changed":
        return "review", "parent-only-change"
    return "clear", why


def unique(rows):
    out = {}
    for row in rows:
        key = row["id"]
        if not key or key in out:
            raise ValueError("blank or duplicate id")
        out[key] = row
    return out


def replay(path=EVIDENCE):
    cases = unique(
        json.loads(s) for s in (path / "inputs.jsonl").read_text(encoding="utf-8").splitlines()
    )
    traces = []
    for key, row in cases.items():
        pairs = row["candidates"]
        if not pairs or not row["task"]:
            raise ValueError("empty task")
        actions = {
            arm: [decide(arm, row["request"], c, row.get("sentence", "")) for c in pairs]
            for arm in ARMS
        }
        traces.append(
            {
                "id": key,
                "pool": row["pool"],
                "task": row["task"],
                "origin": row["origin"],
                "actions": actions,
            }
        )
    # All arms and candidates are frozen before joining any scored source or label.
    with (path / "references.tsv").open(encoding="utf-8") as f:
        refs = unique(csv.DictReader(f, delimiter="\t"))
    if not cases or cases.keys() != refs.keys():
        raise ValueError("unpaired labels")
    for row in traces:
        ref = refs[row["id"]]
        label = ref["label"]
        if label not in ("changed", "equivalent", "pinned", "outside", "internal", "unknown"):
            raise ValueError("unknown label")
        source = ref["source"]
        if label in ("changed", "equivalent"):
            if (
                not source
                or not source.isdecimal()
                or not 1 <= int(source) <= len(cases[row["id"]]["candidates"])
            ):
                raise ValueError("invalid adjudicated source")
        elif source != "-":
            raise ValueError("control cannot select a target")
        row.update(label=label, target=None if source == "-" else int(source) - 1)
    return traces


def ratio(n, d):
    return n / d if d else None


def score(rows, arm):
    c = Counter()
    tasks, alerts, reviews = set(), set(), set()
    recovered, diverted = [], []
    for row in rows:
        task = (row["pool"], row["task"])
        tasks.add(task)
        actions = [a for a, _ in row["actions"][arm]]
        c["review_candidates"] += actions.count("review")
        alert, pending = "alert" in actions, "review" in actions
        if alert:
            alerts.add(task)
        if pending:
            reviews.add(task)
        label = row["label"]
        c[label] += 1
        if label not in ("changed", "equivalent"):
            c[label + "_alert"] += alert
            c[label + "_review"] += pending
            continue
        i = row["target"]
        actual = actions[i]
        c["wrong_source_alert"] += any(j != i and a == "alert" for j, a in enumerate(actions))
        if label == "changed":
            c["TP"] += actual == "alert"
            c["review_positive"] += actual == "review"
            c["missed"] += actual not in ("alert", "review")
            old = row["actions"]["Binding"][i][0]
            if old != "alert" and actual == "alert":
                recovered.append(row["id"])
            if old not in ("alert", "review") and actual == "review":
                diverted.append(row["id"])
        else:
            c["FP"] += alert
            c["negative_queued"] += alert or pending
            c["negative_verified"] += actual == "clear" and not (pending or alert)
            if len(actions) > 1:
                c["decoy_tasks"] += 1
                c["decoy_alert"] += alert
                c["decoy_review"] += pending
    return {
        "counts": dict(c),
        "tasks": len(tasks),
        "alerts": len(alerts),
        "review_only": len(reviews - alerts),
        "queued": len(alerts | reviews),
        "automatic_recall": ratio(c["TP"], c["changed"]),
        "reachable_ceiling": ratio(c["TP"] + c["review_positive"], c["changed"]),
        "fpr": ratio(c["FP"], c["equivalent"]),
        "recovered": recovered,
        "diverted": diverted,
    }


def summarize(rows):
    result = {a: score(rows, a) for a in ARMS}
    base = result["Binding"]
    for s in result.values():
        delta = s["queued"] - base["queued"]
        gain = s["counts"].get("TP", 0) - base["counts"].get("TP", 0)
        s["extra_tasks"] = delta
        s["tasks_per_auto_gain"] = delta / gain if gain > 0 else None
    return result


def report(path=EVIDENCE):
    rows = replay(path)
    return {
        "panels": {
            name: summarize([r for r in rows if r["pool"] == name]) for name in ("02C", "02D")
        },
        "by_origin": {
            name: summarize([r for r in rows if r["origin"] == name])
            for name in sorted({r["origin"] for r in rows})
        },
        "trace": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report()
    if args.output:
        args.output.write_text(
            json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
    for panel, scores in result["panels"].items():
        for name, s in scores.items():
            c = s["counts"]
            print(
                f"{panel} {name}: auto={c['TP']}/{c['changed']} review+={c['review_positive']} "
                f"FP={c['FP']}/{c['equivalent']} review-only={s['review_only']} "
                f"queue={s['queued']}/{s['tasks']}"
            )
