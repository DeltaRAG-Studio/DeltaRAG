"""DR-DEP-02D: paired over-filtering audit of frozen #74 decisions, not retrieval."""

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02d"
ARMS = ("I3-D", "I4", "I4-Binding")


# Frozen verbatim from 69c6ad0:benchmarks/run_dr_dep_02c.py. No dependency on an open PR.
def predict(arm, req, pair):
    """Same candidates, same two snapshots. No reference, batch or family features."""
    if arm not in ARMS:
        raise ValueError("unknown arm")
    if req["cue"] == "absent":
        return "miss"
    if len(pair) != 2 or any(not x or not x.get("doc") for x in pair):
        return "review"
    old, new = pair
    if old["doc"] != new["doc"]:
        return "review"
    if (old.get("start") or new.get("start")) and (
        not old.get("start") or not new.get("start") or old["start"] >= new["start"]
    ):
        return "review"
    if arm == "I4-Binding":
        if req["cue"] in ("contract", "literal", "mention"):
            return "exclude"
        if req["doc"] == "-" or req["cue"] != "use":
            return "review"
        if req["doc"] != old["doc"]:
            return "exclude"
        if req["at"] != "-":
            if not old.get("start") or not new.get("start"):
                return "review"
            before, at, after = (
                date.fromisoformat(x) for x in (old["start"], req["at"], new["start"])
            )
            # Only the interval closed by the next dated observation is supported.
            return "exclude" if before <= at < after else "review"

    signatures = []
    for snapshot in pair:
        clause = snapshot.get("clauses", {}).get(req["clause"])
        if not clause or not clause.get("body"):
            return "review"
        sig = clause["body"] if arm == "I3-D" else clause.get("fields", {}).get(req["slot"])
        if not sig:
            return "review"
        signatures.append(sig)
    return "alert" if signatures[0] != signatures[1] else "clear"


def index(rows):
    items = {}
    for row in rows:
        key = row["id"]
        if not key or key in items:
            raise ValueError("blank or duplicate id")
        items[key] = row
    return items


def adjudicate(votes, n):
    old = {f"D{i + 1}" for i in range(n)} | {"X-", "P-", "U-"}
    pair = {x + y for x in old if x.startswith("D") for y in "CE?"} | {"X--", "P--", "U-?"}
    if not all(votes[x] in old for x in ("old56", "old61")) or not all(
        votes[x] in pair for x in ("pair56", "pair61", "independent62")
    ):
        raise ValueError("invalid ballot or candidate")
    disputed = votes["old56"] != votes["old61"] or votes["pair56"] != votes["pair61"]
    verdict = votes["decision62"]
    if (disputed and verdict not in pair) or (not disputed and verdict != "."):
        raise ValueError("missing or unsolicited adjudication")
    return verdict if disputed else votes["pair56"]


def diagnostics(req, pairs):
    """Post-protocol stress probes. Disable one guard everywhere without seeing the votes."""

    def run(pair, **overrides):
        return predict("I4-Binding", req | overrides, pair)

    return {
        "no_doc": [run(p, doc=p[0]["doc"]) if p and p[0] else "review" for p in pairs],
        "no_cue": [run(p, cue="use") if req["cue"] != "absent" else "miss" for p in pairs],
        "no_date": [run(p, at="-") for p in pairs],
    }


def same_number_decoy(pairs, target, section):
    """The correct clause is stable, a different document changes the same clause."""
    if target is None or len(pairs) < 2:
        return False

    def valid(pair):
        return (
            len(pair) == 2
            and all(x and section in x["clauses"] for x in pair)
            and pair[0]["doc"] == pair[1]["doc"]
        )

    def moved(pair):
        return pair[0]["clauses"][section] != pair[1]["clauses"][section]

    primary = pairs[target]
    if not valid(primary) or moved(primary):
        return False
    return any(valid(p) and p[0]["doc"] != primary[0]["doc"] and moved(p) for p in pairs)


def replay(path=EVIDENCE):
    inputs = index(
        json.loads(line)
        for line in (path / "features.jsonl").read_text(encoding="utf-8").splitlines()
    )
    actions = {}
    for key, row in inputs.items():
        if not row["pairs"]:
            raise ValueError("empty candidate pool")
        actions[key] = {a: [predict(a, row["request"], p) for p in row["pairs"]] for a in ARMS}
        actions[key].update(diagnostics(row["request"], row["pairs"]))
    # Join only after all methods have emitted their actions on identical inputs.
    with (path / "votes.tsv").open(encoding="utf-8") as f:
        ballots = index(csv.DictReader(f, delimiter="\t"))
    if inputs.keys() != ballots.keys() or not inputs:
        raise ValueError("unpaired inputs and votes")
    trace = []
    for key, row in inputs.items():
        n = len(row["pairs"])
        label = adjudicate(ballots[key], n)
        source = int(label[1]) - 1 if label[0] == "D" else None

        trace.append(
            {
                "id": key,
                "block": row["block"],
                "family": row["family"],
                "origin": row["origin"],
                "label": label,
                "target": source,
                "changing_decoy": same_number_decoy(row["pairs"], source, row["request"]["clause"]),
                "cue": row["request"]["cue"],
                "actions": actions[key],
            }
        )
    return trace, list(ballots.values())


def ratio(a, b):
    return a / b if b else None


def score(rows, arm):
    totals = Counter(
        {
            k: 0
            for k in (
                "P",
                "N",
                "TP",
                "FN",
                "FP",
                "same_number_N",
                "same_number_FP",
                "wrong_doc_only",
                "wrong_doc_only_alerts",
            )
        }
    )
    for r in rows:
        actions = r["actions"][arm]
        alert = "alert" in actions
        pending = "review" in actions
        totals["queued"] += alert or pending
        relation, _, effect = r["label"]
        if relation != "D" or effect == "?":
            name = {"P": "pinned", "X": "outside", "U": "unknown", "D": "unknown"}[relation]
            totals[name] += 1
            totals[name + "_alerts"] += alert
            if name == "outside" and r["family"] == "procurement":
                totals["wrong_doc_only"] += 1
                totals["wrong_doc_only_alerts"] += alert
            continue
        idx = r["target"]
        exact = actions[idx]
        totals["target_review"] += exact == "review"
        totals["target_excluded"] += exact == "exclude"
        totals["other_doc_alerts"] += any(x == "alert" and j != idx for j, x in enumerate(actions))
        if effect == "C":
            totals["P"] += 1
            totals["TP"] += exact == "alert"
            totals["FN"] += exact != "alert"
        else:
            totals["N"] += 1
            totals["FP"] += alert
            totals["target_clear_no_alert"] += not alert and exact == "clear"
            totals["negative_not_cleared"] += not alert and exact != "clear"
            if r["changing_decoy"]:
                totals["same_number_N"] += 1
                totals["same_number_FP"] += alert
                totals["same_number_clear"] += not alert and exact == "clear"
    return {
        **totals,
        "recall": ratio(totals["TP"], totals["P"]),
        "fpr": ratio(totals["FP"], totals["N"]),
    }


def losses(rows):
    groups = {
        "binding_exclude": [],
        "binding_review": [],
        "field_clear": [],
        "all_miss": [],
        "other": [],
    }
    for row in rows:
        if row["label"][-1] != "C":
            continue
        first, field, bound = (row["actions"][a][row["target"]] for a in ARMS)
        if bound == "alert":
            continue
        if field == "alert" and bound in ("exclude", "review"):
            reason = "binding_" + bound
        elif first == "alert" and field == "clear":
            reason = "field_clear"
        elif first != "alert" and field != "alert":
            reason = "all_miss"
        else:
            reason = "other"
        groups[reason].append(row["id"])
    return groups


def compare(rows):
    scores = {a: score(rows, a) for a in ARMS}
    groups = losses(rows)
    missed = len(groups["binding_exclude"]) + len(groups["binding_review"])
    return {
        "scores": scores,
        "misses": groups,
        "extra_misses": missed,
        "extra_miss_fraction_of_i4_hits": ratio(missed, scores["I4"]["TP"]),
    }


def report(path=EVIDENCE):
    rows, ballots = replay(path)

    def split(axis, omit=False):
        return {
            k: compare([r for r in rows if (r[axis] == k) != omit])
            for k in sorted({r[axis] for r in rows})
        }

    return {
        "units": len(rows),
        "diagnostics": {a: score(rows, a) for a in ("no_doc", "no_cue", "no_date")},
        "agreement": {
            stage: sum(v[stage + "56"] == v[stage + "61"] for v in ballots)
            for stage in ("old", "pair")
        },
        "arbitrated": sum(v["decision62"] != "." for v in ballots),
        **compare(rows),
        "by_family": split("family"),
        "by_origin": split("origin"),
        "without_block": split("block", omit=True),
        "trace": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = report()
    if args.output:
        args.output.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"AI development / counterfactual: {data['units']} units; arbitration: {data['arbitrated']}"
    )
    for arm, s in data["scores"].items():
        print(
            f"{arm}: recall={s['TP']}/{s['P']} FPR={s['FP']}/{s['N']} "
            f"same-number FP={s['same_number_FP']}/{s['same_number_N']} "
            f"wrong-doc-only alerts={s['wrong_doc_only_alerts']}/{s['wrong_doc_only']}"
        )
    print(f"Extra misses after binding: {data['extra_misses']}")
