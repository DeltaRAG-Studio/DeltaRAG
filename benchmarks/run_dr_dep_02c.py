"""DR-DEP-02C: paired signature replay on AI development data, not engine retrieval."""

import argparse
import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, quantiles

EVIDENCE = Path(__file__).resolve().parent / "evidence/dr-dep-02c"
ARMS = ("I3-D", "I4", "I4-Binding")
SEED = 20261216
DRAWS = 10_000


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


def supported(arm, req, pair, ref):
    """Locator coverage proxy, NOT independent human certification of the evidence."""
    if req["doc"] != ref["doc"] or req["clause"] != ref["clause"]:
        return False
    if arm != "I3-D" and req["slot"] != ref["slot"]:
        return False
    return len(pair) == 2 and all(
        s
        and s["doc"] == ref["doc"]
        and s["clauses"].get(ref["clause"], {}).get("fields", {}).get(ref["slot"])
        for s in pair
    )


def index(rows):
    result = {}
    for row in rows:
        key = row["id"]
        if not key or key in result or not all(row.values()):
            raise ValueError("duplicate or empty unit")
        result[key] = row
    return result


def read_table(path):
    with path.open(encoding="utf-8") as f:
        return index(csv.DictReader(f, delimiter="\t"))


def distinct(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate window, clause or field key")
    return result


def replay(path=EVIDENCE):
    windows = json.loads(
        (path / "windows.json").read_text(encoding="utf-8"), object_pairs_hook=distinct
    )
    reqs = read_table(path / "requests.tsv")
    actions = {}
    for key, req in reqs.items():
        pair = windows[req["event"]]["pair"]
        actions[key] = {arm: predict(arm, req, pair) for arm in ARMS}

    refs = read_table(path / "references.tsv")
    if (
        not reqs
        or reqs.keys() != refs.keys()
        or set(windows) != {r["event"] for r in reqs.values()}
    ):
        raise ValueError("unpaired requests, windows or references")
    trace = []
    for key, req in reqs.items():
        event = req["event"]
        window = windows[event]
        ref = refs[key]
        evidence = {
            a: supported(a, req, window["pair"], ref)
            for a in ARMS
            if actions[key][a] in ("alert", "clear")
        }
        trace.append(
            {
                "id": key,
                "paragraph": req["paragraph"],
                "event": event,
                "family": window["family"],
                "batch": window["batch"],
                "label": ref["label"],
                "actions": actions[key],
                "supported": evidence,
            }
        )
    return trace


def count(rows, arm):
    c = Counter(
        {
            k: 0
            for k in (
                "P",
                "N",
                "TP",
                "TN",
                "FN",
                "FP_negative",
                "unsupported_alert",
                "negative_queued",
                "negative_paragraphs",
                "positive_not_queued",
            )
        }
    )
    groups = defaultdict(set)
    queue = set()
    controls = defaultdict(Counter)
    for row in rows:
        label = row["label"]
        action = row["actions"].get(arm, "miss")
        if action not in ("alert", "clear", "miss", "exclude", "review"):
            raise ValueError("unknown action")
        # One predefined clock pair per event. Some paragraphs have multiple questions.
        paragraph = row["event"], row["paragraph"]
        groups[paragraph].add(label)
        if action in ("review", "alert"):
            queue.add(paragraph)
        if label in ("outside", "internal", "unresolved"):
            controls[label][action] += 1
            continue
        ok = row["supported"].get(arm) is True
        c["review"] += action == "review"
        c["no_decision"] += action in ("miss", "exclude")
        if label == "changed":
            c["P"] += 1
            hit = action == "alert" and ok
            c["TP" if hit else "FN"] += 1
            c["unsupported_alert"] += action == "alert" and not ok
        elif label == "equivalent":
            c["N"] += 1
            c["FP_negative"] += action == "alert"
            c["TN"] += action == "clear" and ok
        else:
            raise ValueError("unknown label")
    c["FP"] = c["FP_negative"] + c["unsupported_alert"]
    c["paragraphs"] = len(groups)
    c["queued"] = len(queue)
    for key, labels in groups.items():
        if labels == {"equivalent"}:
            c["negative_paragraphs"] += 1
            c["negative_queued"] += key in queue
        if "changed" in labels:
            c["positive_not_queued"] += key not in queue
    return c, dict(controls)


def ratio(n, d):
    return n / d if d else None


def metrics(c):
    return {
        "recall": ratio(c["TP"], c["P"]),
        "fpr": ratio(c["FP_negative"], c["N"]),
        "decided_fpr": ratio(c["FP_negative"], c["FP_negative"] + c["TN"]),
        "precision": ratio(c["TP"], c["TP"] + c["FP"]),
        "f1": ratio(2 * c["TP"], 2 * c["TP"] + c["FP"] + c["FN"]),
        "negative_queue_rate": ratio(c["negative_queued"], c["negative_paragraphs"]),
    }


def summarize(rows, arm):
    totals, controls = count(rows, arm)
    families = defaultdict(list)
    for row in rows:
        families[row["family"]].append(row)
    by_family = {k: count(group, arm)[0] for k, group in families.items()}
    return dict(total=totals, controls=controls, by_family=by_family, **pool(by_family.values()))


def pool(counts):
    total = Counter()
    scores = []
    for c in counts:
        total.update(c)
        if c["P"]:
            scores.append(metrics(c)["f1"])
    return dict(macro_f1=mean(scores) if scores else None, **metrics(total))


def contrasts(scores, draws=DRAWS):
    """Cluster resampling describes this development mix only, not population uncertainty."""
    names = sorted(scores[ARMS[0]]["by_family"])
    if not names or any(sorted(scores[a]["by_family"]) != names for a in ARMS):
        raise ValueError("unpaired families")

    def delta(sample):
        m = {arm: pool(scores[arm]["by_family"][name] for name in sample) for arm in ARMS}
        out = {}
        for left, right in (("I4", "I3-D"), ("I4-Binding", "I4"), ("I4-Binding", "I3-D")):
            for metric in ("fpr", "recall", "macro_f1", "negative_queue_rate"):
                x, y = m[left][metric], m[right][metric]
                out[f"{left} minus {right}: {metric}"] = None if x is None or y is None else x - y
        return out

    rng = random.Random(SEED)
    estimates = delta(names)
    omit = {f: delta([g for g in names if g != f]) for f in names}
    samples = defaultdict(list)
    for _ in range(draws):
        for k, v in delta(rng.choices(names, k=len(names))).items():
            if v is not None:
                samples[k].append(v)
    out = {}
    for k, v in estimates.items():
        obs = samples[k]
        interval = None
        if len(names) >= 2 and len(obs) >= max(2, 0.95 * draws):
            q = quantiles(obs, n=40, method="inclusive")
            interval = [q[0], q[-1]]
        out[k] = {
            "delta": v,
            "valid_draws": len(obs),
            "interval": interval,
            "without": {f: d[k] for f, d in omit.items()},
        }
    return out


def report(path=EVIDENCE):
    rows = replay(path)
    scores = {a: summarize(rows, a) for a in ARMS}
    batches = {
        i: {a: summarize([r for r in rows if r["batch"] == i], a) for a in ARMS} for i in (1, 2)
    }
    return {
        "dataset": "AI blind review / development only",
        "inputs": {
            f: hashlib.sha256((path / f).read_bytes()).hexdigest()
            for f in ("requests.tsv", "windows.json", "references.tsv")
        },
        "scores": scores,
        "batches": batches,
        "seed": SEED,
        "draws": DRAWS,
        "paired": contrasts(scores),
        "trace": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional full report with paired trace and diagnostic resampling.",
    )
    args = parser.parse_args()
    data = report()
    if args.output:
        args.output.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{data['dataset']}: {len(data['trace'])} units")
    for arm, s in data["scores"].items():
        c = s["total"]
        print(
            f"{arm}: FPR={c['FP_negative']}/{c['N']} recall={c['TP']}/{c['P']} "
            f"outside alerts={s['controls']['outside']['alert']} queue={c['queued']}/{c['paragraphs']}"
        )
