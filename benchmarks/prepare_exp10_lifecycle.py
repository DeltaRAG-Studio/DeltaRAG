"""Verify frozen product schedules and prepare two unlabelled local packets."""

import hashlib
import json
import random
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent
SOURCE = BASE / "fixtures/exp10-lifecycle.json"
ROOT = BASE / "datasets/exp10"
REPORT = BASE / "evidence/exp10-lifecycle"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def verify(data, version):
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if (blob, digest(data), len(data)) != (version["blob"], version["sha256"], version["bytes"]):
        raise ValueError("source mismatch")
    header = data.decode().split("---", 2)[1]
    rows = yaml.safe_load(header)["releases"]
    nodes = {k.value: v for k, v in yaml.compose(header).value}["releases"].value
    result = {}
    for row, node in zip(rows, nodes, strict=True):
        key = str(row["releaseCycle"])
        if key in result:
            raise ValueError("ambiguous cycle")
        lines = {k.value: v.start_mark.line + 1 for k, v in node.value}
        result[key] = (row.get("releaseDate"), row.get("eol"), lines)
    return result


def prepare(manifest, root):
    questions, audit, files = [], [], {}
    seen = set()
    for family in manifest["families"]:
        path = family["path"]
        if not re.fullmatch(r"products/[a-z0-9-]+\.md", path) or path in seen:
            raise ValueError("duplicate or invalid family")
        seen.add(path)
        old, new = family["versions"]
        start, change = [datetime.fromisoformat(v["recorded"]) for v in (old, new)]
        if old["blob"] != family["parent_blob"] or not start < change - timedelta(seconds=1):
            raise ValueError("revision mismatch")
        snapshots = []
        for v in (old, new):
            data = (root / (v["blob"] + ".md")).read_bytes()
            snapshots.append(verify(data, v))
            files[v["blob"] + ".md"] = data
        a, b = snapshots
        count = len(audit)
        for cycle in sorted(a.keys() & b.keys()):
            release, left, lines = a[cycle]
            revised, right, other = b[cycle]
            if left == right:
                continue
            if (
                not all(type(d) is date for d in (release, left, right))
                or release != revised
                or not release < min(left, right)
            ):
                raise ValueError("unverified business dates")
            evidence = []
            for v, loc in zip((old, new), (lines, other), strict=True):
                evidence.append(
                    dict(
                        ref=v["ref"], **{k: loc[k] for k in ("releaseCycle", "releaseDate", "eol")}
                    )
                )
            audit.append({"path": path, "cycle": cycle, "source_lines": evidence})
            for valid in (
                min(left, right) - timedelta(days=1),
                min(left, right),
                max(left, right) - timedelta(days=1),
                max(left, right),
            ):
                for known in (change - timedelta(seconds=1), change):
                    q = {
                        "path": path,
                        "cycle": cycle,
                        "valid_at": valid.isoformat(),
                        "known_at": known.isoformat(),
                    }
                    q["id"] = digest(encode(q))[:16]
                    questions.append(q)
        if len(audit) == count:
            raise ValueError("no dated revision")
    if len({q["id"] for q in questions}) != len(questions) or len(questions) < 20:
        raise ValueError("duplicate or insufficient probes")
    return questions, audit, files


def main():
    manifest = json.loads(SOURCE.read_bytes())
    questions, audit, files = prepare(manifest, ROOT)
    report = {
        "status": "awaiting_independent_review",
        "families": len(manifest["families"]),
        "files": len(files),
        "changes": audit,
        "queries": len(questions),
        "source_sha256": digest(SOURCE.read_bytes()),
        "query_sha256": digest(encode(questions)),
    }
    for seed, role in enumerate(("A", "B")):
        folder = ROOT / role
        folder.mkdir(exist_ok=True)
        packet = dict(files)
        packet["sources.json"] = SOURCE.read_bytes()
        packet["instructions.md"] = (BASE.parent / "docs/EXP10_ANNOTATION.md").read_bytes()
        order = questions.copy()
        random.Random(1010 + seed).shuffle(order)
        packet["blank.jsonl"] = b"".join(
            (
                json.dumps(
                    dict(
                        **q,
                        visible=None,
                        version=None,
                        before=None,
                        after=None,
                        change_type=None,
                        forbidden=None,
                        reason=None,
                    )
                )
                + "\n"
            ).encode()
            for q in order
        )
        for name, data in packet.items():
            dest = folder / name
            if dest.exists() and dest.read_bytes() != data:
                raise ValueError(f"refusing to overwrite {dest}")
            if not dest.exists():
                dest.write_bytes(data)
        report[role] = {name: digest(data) for name, data in packet.items()}
    REPORT.mkdir(exist_ok=True)
    for name, data in (("audit.json", report), ("questions.json", questions)):
        dest = REPORT / name
        if dest.exists() and dest.read_bytes() != encode(data):
            raise ValueError("frozen evidence changed")
        dest.write_bytes(encode(data))


if __name__ == "__main__":
    main()
