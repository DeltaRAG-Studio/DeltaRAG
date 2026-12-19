"""DR-DEP-02G: offline, fixed-budget replay on AI development panels."""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02g"
ARMS = ("Parent", "Parent+Time", "Field", "Field+Word", "Field+Time", "Field+Lead", "Field+Watch")
LIMITS = (0, 5, 10, 20)
PIN = {"lock", "date"}


def act(arm, doc, contract):
    """One source decision. An alarm and an unresolved path may coexist."""
    timed = arm not in {"Parent", "Field", "Field+Word"}
    if timed and doc["time"] in PIN:
        return {"state": "hold", "why": doc["time"], "rank": 0, "flags": []}
    if timed and doc["time"] != "open":
        return {"state": "review", "why": doc["time"], "rank": 2, "flags": []}
    if arm.startswith("Parent"):
        if doc["parent"]:
            return {"state": "alert", "why": "section", "rank": 3, "flags": []}
        return {"state": "quiet", "why": "section", "rank": 0, "flags": []}
    if arm == "Field+Word" and contract:
        return {"state": "review", "why": "word", "rank": 2, "flags": []}
    hits = doc["hits"]
    flags = [i for i, h in enumerate(hits) if h["changed"]]
    main = [hits[i] for i in flags if hits[i]["by"] != "child"]
    why = set(doc["gaps"])
    if arm in {"Field+Lead", "Field+Watch"} and any(
        h["context"] and h["by"] != "child" for h in hits
    ):
        why.add("lead")
    if arm == "Field+Watch" and doc["parent"] and not main:
        why.add("section")
    if main:
        state = "alert"
        rank = 4 if any(h["by"] == "path" for h in main) else 3
        why.add("body")
    elif why:
        state, rank = "review", 1 if why == {"section"} else 2
    else:
        state, rank = "quiet", 0
    return {"state": state, "why": "+".join(sorted(why)) or "same", "rank": rank, "flags": flags}


def plan(observations, arm):
    """Freeze the queue before joining any questions, target ranges or votes."""
    if arm not in ARMS:
        raise ValueError("unknown policy")
    jobs = {}
    for row in observations:
        key, signals = row["key"], row["signals"]
        docs = {doc: act(arm, info, signals["contract"]) for doc, info in signals["docs"].items()}
        jobs[key] = {"docs": docs, "rank": max((d["rank"] for d in docs.values()), default=0)}
    queue = sorted((k for k, j in jobs.items() if j["rank"]), key=lambda k: (-jobs[k]["rank"], k))
    return jobs, queue


def check_vote(row, size):
    """A/B and all three independent ballots use canonical source indices."""
    for key in ("old56", "old61", "pair56", "pair61", "independent62", "decision62"):
        val = row[key]
        if key == "decision62" and val == ".":
            continue
        old = key.startswith("old")
        if len(val) != (3 if old else 4) or val[0] not in "DXUP" or val[-1] not in "LSN?":
            raise ValueError(f"bad ballot: {row['id']}")
        if val[1] not in ("12"[:size] if val[0] == "D" else "-"):
            raise ValueError("invalid source vote")
        if not old and val[2] not in {"D": "CE?", "U": "?", "X": "-", "P": "-"}[val[0]]:
            raise ValueError("invalid impact")
    dispute = any(row[k + "56"] != row[k + "61"] for k in ("old", "pair"))
    if dispute != (row["decision62"] != "."):
        raise ValueError("arbitration must cover exactly the disputes")
    return row["decision62"] if dispute else row["pair56"]


def agreement(rows, phase, subset):
    pairs = [(subset(row[phase + "56"]), subset(row[phase + "61"])) for row in rows]
    n = len(pairs)
    a, b = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    expected = sum(count * b[k] for k, count in a.items())
    identical = sum(x == y for x, y in pairs)
    return {
        "n": n,
        "equal": identical,
        "kappa": round((n * identical - expected) / (n * n - expected), 4)
        if n * n != expected
        else None,
    }


def panel_votes(rows):
    return {
        "old_relation_source": agreement(rows, "old", lambda v: v[:2]),
        "paired_source_impact": agreement(rows, "pair", lambda v: v[:3]),
        "paired_contract_role": agreement(rows, "pair", lambda v: v[-1]),
        "adjudicated": sum(row["decision62"] != "." for row in rows),
        "role_only_disputes": sum(
            r["decision62"] != "."
            and r["old56"][:2] == r["old61"][:2]
            and r["pair56"][:3] == r["pair61"][:3]
            for r in rows
        ),
    }


def match(ref, hits, lens):
    """Match both complete cores, not just one endpoint, an article or any overlap."""
    core = ref["core"]
    if len(core[0]) != len(core[1]):
        return [], False
    selected = []
    for left, right in zip(*core):
        which = [
            i
            for i, h in enumerate(hits)
            if (h["by"] == "child") == lens and h["at"] == [left, right]
        ]
        if len(which) != 1:
            return [], False
        selected.extend(which)
    lead = ref.get("lead", [[], []])
    covered = all(
        all(any(hits[i]["lead"][j] == want for i in selected) for want in required)
        for j, required in enumerate(lead)
    )
    return selected, covered


def budget_points(jobs, queue, useful, limits=LIMITS):
    """Exact tie-block hypergeometric mean and support, not a sampling CI."""
    points = {}
    tiers = [list(group) for _, group in groupby(queue, key=lambda k: jobs[k]["rank"])]
    for label, limit in [(str(k), k) for k in limits] + [("all", len(queue))]:
        low = high = expected = used = 0
        for block in tiers:
            m = min(len(block), limit - used)
            n = len(block)
            hits = sum(k in useful for k in block)
            used += m
            low += max(0, m - (n - hits))
            high += min(m, hits)
            expected += m * hits / n
        actual = sum(k in useful for k in queue[:limit])
        points[label] = {
            "used": used,
            "reachable": actual,
            "tie_min": low,
            "tie_max": high,
            "tie_mean": round(expected, 4),
        }
    return points


def unique(rows, field):
    table = {row[field]: row for row in rows}
    if len(table) != len(rows) or not all(table):
        raise ValueError(f"missing or duplicate {field}")
    return table


def label_view(ballot, decision, view):
    """Post-hoc stress test, never an edit to the locked ballots or the decisions."""
    if view == "decision":
        return decision
    if view == "pinned_as_dynamic":
        # Only a P ruling disputed between a P and a D+C on the paired ballot.
        left, right = ballot["pair56"], ballot["pair61"]
        if decision[0] == "P" and {left[0], right[0]} == {"D", "P"}:
            dynamic = left if left[0] == "D" else right
            if dynamic[2] == "C":
                return dynamic
        return decision
    if view in {"pair56", "pair61", "independent62"}:
        return ballot[view]
    raise ValueError("unknown label view")


def classify(refs, ballots, observations, *, view="decision"):
    """Join only after inference. Keep unresolved, pinned and wrong-source rows."""
    keys = unique(observations, "key")
    by_id = unique(ballots, "id")
    if unique(refs, "id").keys() != by_id.keys() or {r["key"] for r in refs} != keys.keys():
        raise ValueError("incomplete evaluation panel")
    result = []
    for row in refs:
        data = keys[row["key"]]
        targets = row["targets"]
        if not 1 <= len(targets) <= 2 or row["unit"] not in {"main", "lens"}:
            raise ValueError("bad reference")
        ballot = by_id[row["id"]]
        code = label_view(ballot, check_vote(ballot, len(targets)), view)
        dynamic = code[0] == "D"
        src = targets[int(code[1]) - 1] if dynamic else None
        doc = src["doc"] if src else None
        signal = data["signals"]["docs"].get(doc)
        slots, full = match(src, signal["hits"], row["unit"] == "lens") if signal else ([], False)
        item = {
            "id": row["id"],
            "key": row["key"],
            "family": data["family"],
            "panel": data["panel"],
            "unit": row["unit"],
            "label": code[2] if dynamic else code[0],
            "code": code,
            "source": doc,
            "seen": bool(signal),
            "located": bool(slots),
            "complete": full,
            "indices": slots,
            "disputed": ballot["decision62"] != ".",
            "other": [t["doc"] for t in targets if dynamic and t["doc"] != doc],
        }
        result.append(item)
    return result


def audit_row(sample, arm, job, pos):
    docs = job["docs"]
    chosen = docs.get(sample["source"])
    states = {d["state"] for d in docs.values()}
    field_alarm = bool(chosen and set(sample["indices"]).intersection(chosen["flags"]))
    return {
        **{k: v for k, v in sample.items() if k not in ("indices", "other")},
        "arm": arm,
        "position": pos,
        "rank": job["rank"],
        "action": chosen["state"] if chosen else "-",
        "reason": chosen["why"] if chosen else "-",
        "field_alarm": field_alarm,
        "task_alarm": "alert" in states,
        "task_hold": "hold" in states,
        "other_alarm": any(docs.get(d, {}).get("state") == "alert" for d in sample["other"]),
        "other_review": any(docs.get(d, {}).get("state") == "review" for d in sample["other"]),
    }


def field_summary(rows):
    pos = [r for r in rows if r["label"] == "C"]
    neg = [r for r in rows if r["label"] == "E"]
    return {
        "positive": len(pos),
        "negative": len(neg),
        "exact_tp": sum(r["field_alarm"] for r in pos),
        "exact_fp": sum(r["field_alarm"] for r in neg),
        "tp_with_lead": sum(r["field_alarm"] and r["complete"] for r in pos),
        "any_alarm_negative": sum(r["task_alarm"] for r in neg),
        "verified_quiet": sum(
            r["complete"]
            and r["action"] == "quiet"
            and not r["position"]
            and not r["arm"].startswith("Parent")
            for r in neg
        ),
        "other_alarm": sum(r["other_alarm"] for r in pos + neg),
        "other_review": sum(r["other_review"] for r in pos + neg),
        "pinned_alarm": sum(r["task_alarm"] for r in rows if r["label"] == "P"),
        "pinned_held": sum(r["task_hold"] and not r["position"] for r in rows if r["label"] == "P"),
        "dynamic_held": sum(r["action"] == "hold" for r in pos + neg),
        "excluded_alarm": sum(r["task_alarm"] for r in rows if r["label"] == "X"),
    }


def workload(samples, rows, jobs, queue, by_key):
    labels = defaultdict(set)
    aligned = set()
    for r in samples:
        labels[r["key"]].add(r["label"])
        if r["label"] in {"C", "E"}:
            aligned.update((r["key"], r["source"], idx) for idx in r["indices"])
    positive = {k for k, v in labels.items() if "C" in v}
    negative = {k for k, v in labels.items() if v == {"E"}}
    alert = {r["key"] for r in rows if r["task_alarm"]}
    correct = {r["key"] for r in rows if r["label"] == "C" and r["action"] == "alert"}
    reachable = {r["key"] for r in rows if r["label"] == "C" and r["action"] in {"alert", "review"}}
    exact = {r["key"] for r in rows if r["label"] == "C" and r["field_alarm"]}
    flags = {
        (k, d, i)
        for k in jobs
        for d, output in jobs[k]["docs"].items()
        for i in output["flags"]
        if by_key[k]["signals"]["docs"][d]["hits"][i]["by"] != "child"
    }
    result = {
        "tasks": len(labels),
        "positive_tasks": len(positive),
        "negative_only_tasks": len(negative),
        "source_alert_positive_tasks": len(correct),
        "alarm_negative_only_tasks": len(alert & negative),
        "alarm_tasks": len(alert),
        "review_only": len(queue) - len(alert),
        "positions": len(queue),
        "flagged_spans": len(flags),
        "unaligned_flags": len(flags - aligned),
        "budget": budget_points(jobs, queue, reachable),
        "queue": queue,
    }
    # Post-hoc diagnostic on the same frozen queue. Correct source alone may
    # point to a sibling; only count jobs with an exact positive field alarm.
    if not rows[0]["arm"].startswith("Parent"):
        result["exact_budget"] = budget_points(jobs, queue, exact)
    return result


def summarize(observations, samples, plans, audit=None):
    by_key = unique(observations, "key")
    groups = {k: [s for s in samples if s["label"] == k] for k in ("C", "E", "P", "X", "U", "?")}
    report = {
        "n": len(samples),
        "labels": {k: len(v) for k, v in groups.items()},
        "disputed": sum(s["disputed"] for s in samples),
        "coverage": {
            k: {f: sum(r[f] for r in groups[k]) for f in ("seen", "located", "complete")}
            for k in ("C", "E")
        },
        "dual_dynamic": sum(bool(s["other"]) for s in groups["C"] + groups["E"]),
        "arms": {},
    }
    for arm, (jobs, queue) in plans.items():
        positions = {k: i + 1 for i, k in enumerate(queue)}
        rows = [audit_row(s, arm, jobs[s["key"]], positions.get(s["key"], 0)) for s in samples]
        if audit is not None:
            audit.extend(rows)
        stats = field_summary(rows)
        if samples[0]["unit"] == "main":
            stats.update(workload(samples, rows, jobs, queue, by_key))
        report["arms"][arm] = stats
    return report


def subset(samples, plans, keep):
    """Fixed rankings; removing whole families never changes relative order."""
    reduced = [s for s in samples if keep(s)]
    keys = {s["key"] for s in reduced}
    stats = {"cases": len(reduced), "tasks": len(keys)}
    for arm in ("Parent+Time", "Field+Time", "Field+Lead"):
        jobs, queue = plans[arm]
        pos = {k: i + 1 for i, k in enumerate(k for k in queue if k in keys)}
        rows = [audit_row(s, arm, jobs[s["key"]], pos.get(s["key"], 0)) for s in reduced]
        useful = {
            r["key"] for r in rows if r["label"] == "C" and r["action"] in {"alert", "review"}
        }
        stats[arm] = field_summary(rows) | {
            "positions": len(pos),
            "positive_tasks": len({r["key"] for r in rows if r["label"] == "C"}),
            "budget10": budget_points(jobs, list(pos), useful, [10])["10"],
        }
    return stats


def sensitivity(panel, observations, plans, alternate):
    """Reuse identical dispatches and ranking. Change only how they are graded."""
    compact = {}
    for view, cases in alternate.items():
        rows = [s for s in cases if s["panel"] == panel and s["unit"] == "main"]
        pair = {a: plans[a] for a in ("Field", "Field+Time")}
        graded = summarize(observations, rows, pair)
        item = {"labels": graded["labels"]}
        for arm, values in graded["arms"].items():
            item[arm] = {
                k: values[k]
                for k in ("exact_tp", "exact_fp", "dynamic_held", "positions", "positive_tasks")
            }
            item[arm]["reachable_all"] = values["budget"]["all"]["reachable"]
        compact[view] = item
    return compact


def study(observations, refs, ballots):
    by_panel = defaultdict(list)
    for record in observations:
        by_panel[record["panel"]].append(record)
    plans = {p: {a: plan(items, a) for a in ARMS} for p, items in by_panel.items()}
    samples = classify(refs, ballots, observations)
    alternate = {
        view: classify(refs, ballots, observations, view=view)
        for view in ("pair56", "pair61", "independent62", "pinned_as_dynamic")
    }
    audit = []
    report = {}
    vote_index = unique(ballots, "id")
    for p, obs in by_panel.items():
        block = [r for r in samples if r["panel"] == p]
        main = [r for r in block if r["unit"] == "main"]
        if not main or {r["key"] for r in main} != {r["key"] for r in obs}:
            raise ValueError("every task needs a primary target")
        current = plans[p]
        table = summarize(obs, main, current, audit)
        table["sensitivity"] = sensitivity(p, obs, current, alternate)
        table["votes"] = panel_votes([vote_index[s["id"]] for s in main])
        families = sorted({s["family"] for s in main})
        table["family"] = {
            f: subset(main, current, lambda s, f=f: s["family"] == f) for f in families
        }
        table["without_family"] = {
            f: subset(main, current, lambda s, f=f: s["family"] != f) for f in families
        }
        table["agreed_only"] = subset(main, current, lambda s: not s["disputed"])
        report[p] = table
        lens = [r for r in block if r["unit"] == "lens"]
        if lens:
            report[p + "_lens"] = summarize(obs, lens, current, audit)
            report[p + "_lens"]["votes"] = panel_votes([vote_index[s["id"]] for s in lens])
    return report, audit


# Integrity of this development panel, including ballots and the order of both endpoints.
FILES = ("sources.tsv", "catalog.json", "observations.jsonl", "references.jsonl", "votes.tsv")
FINGERPRINT = "e23cf30891003766209d31da33e347d2953535d513d1d07f5d0910f6635954d8"


def load(evidence=EVIDENCE):
    blobs = {name: (evidence / name).read_bytes().replace(b"\r\n", b"\n") for name in FILES}
    if hashlib.sha256(b"\0".join(blobs.values())).hexdigest() != FINGERPRINT:
        raise ValueError("changed evidence; verify pinned files before replay")
    observations, refs = [
        [json.loads(line) for line in blobs[name].splitlines()]
        for name in ("observations.jsonl", "references.jsonl")
    ]
    votes = list(csv.DictReader(blobs["votes.tsv"].decode().splitlines(), delimiter="\t"))
    return observations, refs, votes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="JSON including queue order and tie envelopes")
    parser.add_argument("--audit", type=Path, help="one TSV row per unit and policy, not per job")
    args = parser.parse_args()
    if args.output and args.audit and args.output.resolve() == args.audit.resolve():
        parser.error("use two distinct output files")
    observations, refs, ballots = load()
    report, audit = study(observations, refs, ballots)
    fresh_votes = [row for row in ballots if row["id"].startswith("g")]
    print("02G AI ballots:", json.dumps(panel_votes(fresh_votes), sort_keys=True))
    if args.output:
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if args.audit:
        with args.audit.open("w", encoding="utf-8", newline="") as fp:
            writer = csv.DictWriter(
                fp, fieldnames=list(audit[0]), delimiter="\t", lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(audit)
    for panel, section in report.items():
        c = section["labels"]["C"]
        e = section["labels"]["E"]
        located = sum(s["located"] for s in section["coverage"].values())
        print(f"{panel}: n={section['n']} exact={located}/{c + e} C={c} E={e}")
        for arm, result in section["arms"].items():
            fields = (
                "parent-only"
                if arm.startswith("Parent")
                else (f"TP={result['exact_tp']}/{c} FP={result['exact_fp']}/{e}")
            )
            allocation = ""
            if "budget" in result:
                top = result["budget"]["10"]
                allocation = (
                    f" jobs={result['positions']}/{result['tasks']}"
                    f" top10={top['reachable']}/{result['positive_tasks']}"
                    f" tie_mean={top['tie_mean']}"
                )
                if "exact_budget" in result:
                    at_ten = result["exact_budget"]["10"]
                    allocation += f" exact_jobs_at_10={at_ten['reachable']}"
            print(f"  {arm} {fields}{allocation}")


if __name__ == "__main__":
    main()
