"""Blind structural baseline for paired PEP snapshots. Uses only Exp 10C A inputs."""

import itertools
import json
import re
import string
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "datasets/exp10c/A"
OUTPUT = ROOT / "evidence/exp10h/predictions.json"


def headings(lines):
    """Index unindented RST headings by one-based title line."""
    result = {}
    for line, (title, rule) in enumerate(itertools.pairwise(lines), 1):
        rule = rule.rstrip()
        if (
            title
            and not title[0].isspace()
            and len(rule) >= 3
            and rule[0] in string.punctuation
            and len(set(rule)) == 1
        ):
            result[line] = (title.strip(), rule[0])
    return result


def compare(before, after, target):
    old = before[target - 1].strip()
    field = re.match(r"^(Title|Status):", old, re.IGNORECASE)
    if field:
        key = field[0].lower()
        for line, text in enumerate(after, 1):
            if not text.strip():
                break
            if text.lower().startswith(key):
                value = text[len(key) :].strip()
                previous = old[len(key) :].strip()
                if key == "status:":
                    withdrawn = value.lower() == "withdrawn" and previous.lower() != "withdrawn"
                    return ("withdrawn" if withdrawn else "unchanged"), line
                return ("renamed" if previous != value else "unchanged"), line
        return "removed", None

    left, right = headings(before), headings(after)
    a, b = list(left), list(right)
    i = a.index(target)
    # Match ordered runs first so that repeated titles stay with their neighbors.
    matcher = SequenceMatcher(
        None, [left[n][0] for n in a], [right[n][0] for n in b], autojunk=False
    )
    pairs = {x + k: y + k for x, y, size in matcher.get_matching_blocks() for k in range(size)}
    if i not in pairs:
        remaining = [j for j, n in enumerate(b) if right[n][0] == old and j not in pairs.values()]
        if remaining:
            j = min(remaining, key=lambda j: abs(i - j))
            return "moved", b[j]
        # Infer renames only for a single replacement between aligned runs.
        for op, x, end, y, stop in matcher.get_opcodes():
            if (
                op == "replace"
                and x == i
                and end - x == stop - y == 1
                and right[b[y]][0] not in {v[0] for v in left.values()}
            ):
                return "renamed", b[y]
        return "removed", None

    j = pairs[i]
    if left[target][1] != right[b[j]][1]:
        return "moved", b[j]
    # An aligned heading can also cross another heading during a reorder.
    for k, n in enumerate(a):
        if k not in pairs:
            for h, m in enumerate(b):
                if h not in pairs.values() and left[n][0] == right[m][0] and (k - i) * (h - j) < 0:
                    return "moved", b[j]
    return "unchanged", b[j]


def main():
    sources = json.loads((DATA / "sources.json").read_text(encoding="utf-8"))
    versions = {f["path"]: f["versions"] for f in sources["families"]}
    predictions = []
    for q in json.loads((DATA / "questions.json").read_text(encoding="utf-8")):
        before, after = [
            (DATA / (v["blob"] + ".raw")).read_text(encoding="utf-8").splitlines()
            for v in versions[q["path"]]
        ]
        kind, line = compare(before, after, q["target"])
        predictions.append(
            {"id": q["id"], "kind": kind, "before_line": q["target"], "after_line": line}
        )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(predictions, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
