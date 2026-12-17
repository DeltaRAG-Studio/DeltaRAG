"""DR-DEP-02F: offline replay on a new, targeted AI development panel."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02f"
# Frozen decision functions from #76, 86cf673; no new syntax learned on this panel.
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


def document(locator):
    # US documents are identified at Title + Part; section and line are provided slots.
    return re.sub(r"^(\d+ CFR \d+)\..+$", r"\1", locator)


def scenarios(row):
    """Inputs shared by the portable replay and the unredacted policy check."""
    f = row["features"]
    new = date.fromisoformat(row["day"])
    dates = [(new - timedelta(days=1)).isoformat(), new.isoformat()]
    for track in ("native", "window", "no_marker", "quantity"):
        doc, clause, slot, cue, at = f["native"]
        if track != "native":
            doc = f["doc"]
            clause, slot = (
                row["sources"][0]["slot"].split(".", 1)
                if "." in row["sources"][0]["slot"]
                else (row["sources"][0]["slot"], "-")
            )
            cue = "contract" if f["contract"] and track != "no_marker" else "use"
            at = "-"
        req = {"doc": doc, "clause": clause, "slot": slot, "cue": cue, "at": at}
        candidates = []
        for source, (body, field, qty) in zip(row["sources"], f["deltas"], strict=True):
            if track == "native":
                body = field = "missing"
            if track == "quantity" and qty is not None:
                field = qty
            candidates.append(
                {"doc": document(source["doc"]), "dates": dates, "body": body, "field": field}
            )
        yield track, req, candidates


def index(rows):
    out = {}
    for row in rows:
        uid = row["id"]
        if not uid or uid in out:
            raise ValueError("missing or duplicate case")
        out[uid] = row
    return out


def panel(row):
    return "paired" if len(row["a"]) == 2 else "probe"


def check_clock(pair, day, doc=None):
    """The supplied index may align slots, but must never swap documents or dates."""
    for pos, (filename, _) in enumerate(pair):
        cutoff = day - timedelta(days=1 - pos)
        if filename.endswith(".xml"):
            if not filename.endswith(f"-{cutoff}.xml"):
                raise ValueError("wrong snapshot date or reversed pair")
            if doc and filename != f"t{doc.replace(' CFR ', '-')}-{cutoff}.xml":
                raise ValueError("section does not match candidate")
        elif filename.startswith("0"):
            celex, stamp = Path(filename).stem.split("-")
            if date.fromisoformat(stamp) > cutoff or celex != pair[0][0].split("-")[0]:
                raise ValueError("wrong CELEX identity or future snapshot")
            if doc:
                year, kind, num = celex[1:5], celex[5], int(celex[6:])
                names = (
                    {f"{year}/{num}/EU", f"Directive (EU) {year}/{num}"}
                    if kind == "L"
                    else {f"Regulation (EU) No {num}/{year}"}
                )
                if doc not in names:
                    raise ValueError("CELEX does not match candidate")
        elif doc and [item[0] for item in pair] != ["cn-2020.pdf", "cn-2025.pdf"]:
            raise ValueError("unrecognized version pair")


def validate(rows, files):
    """Fail closed on missing sources, repeated units, or impossible transitions."""
    seen, referenced, windows, anchors = set(), set(), {}, {}
    for row in rows.values():
        f, sources, day = row["features"], row["sources"], row["day"]
        key = row["event"], row["anchor"]
        unit = (*key, row["focus"])
        version = (row["family"], date.fromisoformat(day))
        if not all(unit) or unit in seen:
            raise ValueError("missing or repeated target")
        seen.add(unit)
        if windows.setdefault(row["event"], version) != version:
            raise ValueError("inconsistent event")
        if anchors.setdefault(key, row["a"]) != row["a"]:
            raise ValueError("inconsistent consumer")
        if len(row["a"]) not in (1, 2) or len(sources) not in (1, 2):
            raise ValueError("incomplete window")
        if len({document(c["doc"]) for c in sources if c["doc"]}) != len(sources):
            raise ValueError("duplicate or missing candidate document")
        if len({c["slot"] for c in sources}) != 1 or not sources[0]["slot"]:
            raise ValueError("unaligned slots")
        if len(f["native"]) != 5 or not f["doc"]:
            raise ValueError("invalid request")
        check_clock(row["a"], version[1])
        for c, (body, field, qty) in zip(sources, f["deltas"], strict=True):
            if len(c["pair"]) != 2 or body not in ("same", "changed"):
                raise ValueError("incomplete pair")
            check_clock(c["pair"], version[1], c["doc"])
            if field not in ("same", "changed") or qty not in (None, "same", "changed"):
                raise ValueError("unknown transition")
            if (body == "same" and field == "changed") or (field == "same" and qty == "changed"):
                raise ValueError("inconsistent transition")
        for pair in [row["a"], *(c["pair"] for c in sources)]:
            for filename, spans in pair:
                if not spans or filename not in files:
                    raise ValueError("unknown file or missing span")
                referenced.add(filename)
    if not rows or referenced != files:
        raise ValueError("unmatched manifest")


def predict(rows):
    """Finish all candidate actions before reading any labels."""
    traces = {}
    for uid, row in rows.items():
        text = "Directive" if row["features"]["directive"] else ""
        traces[uid] = {
            track: {arm: [decide(arm, req, c, text) for c in candidates] for arm in ARMS}
            for track, req, candidates in scenarios(row)
        }
    return traces


def disputed(vote):
    return vote["old56"] != vote["old61"] or vote["pair56"] != vote["pair61"]


def reference(vote, n):
    """A code = relationship, 1-based source (or -), [impact], contract role."""
    for label in ("old56", "old61", "pair56", "pair61", "independent62", "decision62"):
        code = vote[label]
        if label == "decision62":
            if (code != ".") != disputed(vote):
                raise ValueError("missing or unsolicited adjudication")
            if code == ".":
                continue
        if not code or code[-1] not in "SLN?":
            raise ValueError("invalid contract role")
        prefix = code[:-1]
        if label.startswith("old"):
            valid = re.fullmatch(r"D[12]|[PXU]-", prefix)
        else:
            valid = re.fullmatch(r"D[12][CE?]|[PX]--|U-\?", prefix)
        if not valid or (prefix.startswith("D") and int(prefix[1]) > n):
            raise ValueError("invalid relation, candidate, or impact")
    return vote["decision62"] if disputed(vote) else vote["pair56"]


def agreement(pairs):
    n = len(pairs)
    if not n:
        return {"agree": 0, "n": 0, "kappa": None}
    same = sum(a == b for a, b in pairs)
    left, right = (Counter(col) for col in zip(*pairs, strict=True))
    chance = sum(left[k] * right[k] for k in left)
    den = n * n - chance
    return {"agree": same, "n": n, "kappa": round((n * same - chance) / den, 4) if den else None}


def reliability(votes):
    out = {}
    for phase in ("old", "pair"):
        pairs = [(v[phase + "56"], v[phase + "61"]) for v in votes]
        out[phase] = {
            "full": agreement(pairs),
            "relation_source": agreement([(a[:2], b[:2]) for a, b in pairs]),
            "contract": agreement([(a[-1], b[-1]) for a, b in pairs]),
        }
        if phase == "pair":
            out[phase]["relation_source_impact"] = agreement([(a[:3], b[:3]) for a, b in pairs])
    out["adjudicated"] = sum(disputed(v) for v in votes)
    out["judge_revisions"] = sum(
        disputed(v) and v["independent62"] != v["decision62"] for v in votes
    )
    out["relation_revisions"] = {
        model: sum(v["old" + model][:2] != v["pair" + model][:2] for v in votes)
        for model in ("56", "61")
    }
    return out


def rate(num, den):
    return round(num / den, 6) if den else None


def classify(code):
    return (
        {"C": "changed", "E": "equal"}.get(code[2], "unknown")
        if code[0] == "D"
        else {"P": "pinned", "X": "outside", "U": "unknown"}[code[0]]
    )


def correct_index(code):
    return int(code[1]) - 1 if code[0] == "D" else None


def score(cases, track, arm):
    """Source-sensitive hits, any-alert errors and unioned review work are different."""
    counts = Counter()
    jobs, alerted, reviewed = set(), set(), set()
    for row, code, traces in cases:
        task = row["event"], row["anchor"]
        jobs.add(task)
        actions = [action for action, _ in traces[track][arm]]
        alert, review = "alert" in actions, "review" in actions
        counts["alert_pairs"] += actions.count("alert")
        counts["review_pairs"] += actions.count("review")
        if alert:
            alerted.add(task)
        if review:
            reviewed.add(task)
        category = classify(code)
        counts[category] += 1
        counts[category + "_alerts"] += alert
        counts[category + "_reviews"] += review
        idx = correct_index(code)
        if idx is None or category == "unknown":
            continue
        action = actions[idx]
        counts[category + "_" + action] += 1
        if len(actions) == 2:
            counts["wrong_source_alerts"] += actions[1 - idx] == "alert"
            counts["wrong_source_reviews"] += actions[1 - idx] == "review"
        if category == "equal":
            counts["verified_clean"] += action == "clear" and not (alert or review)
    tp, possible = counts["changed_alert"], counts["changed_review"]
    pos, neg, fp = counts["changed"], counts["equal"], counts["equal_alerts"]
    return {
        "tp": tp,
        "fn": pos - tp,
        "fp": fp,
        "recall": rate(tp, pos),
        "fpr": rate(fp, neg),
        "positive_review": possible,
        "ceiling": rate(tp + possible, pos),
        "uncovered": pos - tp - possible,
        "verified_clean": counts["verified_clean"],
        "negative_review": counts["equal_reviews"],
        "wrong_source_alerts": counts["wrong_source_alerts"],
        "wrong_source_reviews": counts["wrong_source_reviews"],
        "non_scored": {
            name: {"alerts": counts[name + "_alerts"], "reviews": counts[name + "_reviews"]}
            for name in ("pinned", "outside", "unknown")
        },
        "pairs": {"alert": counts["alert_pairs"], "review": counts["review_pairs"]},
        "jobs": {
            "n": len(jobs),
            "alert": len(alerted),
            "review_only": len(reviewed - alerted),
            "both": len(reviewed & alerted),
            "sent": len(alerted | reviewed),
        },
    }


def summarize(cases):
    counts = Counter(classify(code) for _, code, _ in cases)
    counts["two_sources_scored"] = sum(
        len(row["sources"]) == 2 and classify(code) in ("changed", "equal")
        for row, code, _ in cases
    )
    return {
        "n": len(cases),
        "counts": dict(counts),
        "tracks": {
            track: {arm: score(cases, track, arm) for arm in ARMS}
            for track in ("native", "window", "no_marker", "quantity")
        },
    }


def slices(cases):
    split = {"contract": [], "same_quantity": [], "changed_decoy": [], "dual": []}
    for item in cases:
        row, code, _ = item
        f = row["features"]
        if f["contract"]:
            split["contract"].append(item)
        idx = correct_index(code)
        if idx is None:
            continue
        if f["deltas"][idx][2] == "same":
            split["same_quantity"].append(item)
        if len(row["sources"]) == 2:
            split["dual"].append(item)
            if classify(code) == "equal" and f["deltas"][1 - idx][1] == "changed":
                split["changed_decoy"].append(item)
    return {
        k: {"ids": [r["id"] for r, _, _ in group], **summarize(group)} for k, group in split.items()
    }


def read_table(file):
    with file.open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def report(rows, traces, votes):
    if rows.keys() != votes.keys() or rows.keys() != traces.keys():
        raise ValueError("unpaired input, vote, or trace")
    panels = {}
    for name in ("paired", "probe"):
        cases = [
            (row, reference(votes[k], len(row["sources"])), traces[k])
            for k, row in rows.items()
            if panel(row) == name
        ]
        if not cases:
            continue
        ballot = [votes[row["id"]] for row, _, _ in cases]
        unanimous = [case for case in cases if not disputed(votes[case[0]["id"]])]
        families = sorted({row["family"] for row, _, _ in cases})
        panels[name] = {
            **summarize(cases),
            "agreement": reliability(ballot),
            "unanimous": summarize(unanimous),
            "slices": slices(cases),
            "contract_roles": dict(
                Counter(code[-1] for row, code, _ in cases if row["features"]["contract"])
            ),
            "native_cues": dict(Counter(row["features"]["native"][3] for row, _, _ in cases)),
            "leave_one_out": {
                family: summarize([c for c in cases if c[0]["family"] != family])
                for family in families
            },
        }
    return {
        "n": len(rows),
        "pairs": sum(len(row["sources"]) for row in rows.values()),
        "agreement": reliability(list(votes.values())),
        "panels": panels,
        "cases": {
            k: {
                "panel": panel(r),
                "event": r["event"],
                "anchor": r["anchor"],
                "slot": r["sources"][0]["slot"],
                "docs": [s["doc"] for s in r["sources"]],
                "deltas": r["features"]["deltas"],
                "adjudicated": disputed(votes[k]),
                "reference": reference(votes[k], len(r["sources"])),
                "actions": traces[k],
            }
            for k, r in rows.items()
        },
    }


def replay(folder=EVIDENCE):
    manifest = read_table(folder / "sources.tsv")
    files = {r["file"] for r in manifest}
    if len(files) != len(manifest):
        raise ValueError("duplicate source")
    rows = index(
        json.loads(line)
        for line in (folder / "inputs.jsonl").read_text(encoding="utf-8").splitlines()
    )
    validate(rows, files)
    traces = predict(rows)
    return report(rows, traces, index(read_table(folder / "votes.tsv")))


def write_audit(result, output):
    """One row per offered source. This ledger is not a denominator of tasks."""
    columns = [
        ("native", "Tri+Evidence"),
        *(("window", arm) for arm in ARMS),
        ("no_marker", "Tri+Evidence"),
        ("quantity", "Tri+Evidence"),
    ]
    with output.open("w", encoding="utf-8", newline="") as file:
        table = csv.writer(file, delimiter="\t", lineterminator="\n")
        table.writerow(
            [
                "case",
                "panel",
                "event",
                "anchor",
                "slot",
                "source",
                "document",
                "reference",
                "adjudicated",
                "body",
                "field",
                "quantity",
                *(arm if track == "window" else f"{track}:{arm}" for track, arm in columns),
            ]
        )
        for key, case in result["cases"].items():
            for i, (doc, signature) in enumerate(zip(case["docs"], case["deltas"], strict=True)):
                table.writerow(
                    [
                        key,
                        case["panel"],
                        case["event"],
                        case["anchor"],
                        case["slot"],
                        i + 1,
                        doc,
                        case["reference"],
                        int(case["adjudicated"]),
                        *signature,
                        *(":".join(case["actions"][track][arm][i]) for track, arm in columns),
                    ]
                )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, help="write full JSON results")
    cli.add_argument(
        "--audit", type=Path, help="write candidate-level decisions and reasons as TSV"
    )
    args = cli.parse_args()
    if args.output and args.audit and args.output.resolve() == args.audit.resolve():
        cli.error("use separate output and audit paths")
    result = replay()
    if args.output:
        payload = json.dumps(result, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        args.output.write_bytes(payload.encode())
        print(
            f"{result['n']} cases; {result['pairs']} candidates; sha256={hashlib.sha256(payload.encode()).hexdigest()}"
        )
    if args.audit:
        write_audit(result, args.audit)
    for name, stats in result["panels"].items():
        labels = stats["counts"]
        print(f"{name}: {stats['n']} cases, native cues={stats['native_cues']}")
        for arm in ARMS:
            s = stats["tracks"]["window"][arm]
            j = s["jobs"]
            print(
                f"  window {arm}: auto={s['tp']}/{labels.get('changed', 0)} "
                f"review+={s['positive_review']} FP={s['fp']}/{labels.get('equal', 0)} "
                f"review-only={j['review_only']} jobs={j['sent']}/{j['n']}"
            )
