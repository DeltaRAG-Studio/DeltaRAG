"""DR-DEP-01: paired snapshot evidence and offline impact controls, not a detector."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService

START = datetime(2024, 1, 1, tzinfo=UTC)
CHANGE = datetime(2024, 2, 1, tzinfo=UTC)
# valid time, transaction receipt, expected B revision
CLOCKS = ((START, 2, 1), (CHANGE, 1, 1), (CHANGE, 2, 2))
FIELDS = {
    "en": {
        "retention": ("Retention Period", "30 days", "45 days"),
        "threshold": ("Approval Threshold", "USD 500", "USD 800"),
        "role": ("Responsible Officer", "the registrar", "the treasurer"),
    },
    "zh": {
        "retention": ("存档期限", "30天", "45天"),
        "threshold": ("审批门槛", "500元", "800元"),
        "role": ("责任岗位", "登记专员", "财务专员"),
    },
}
STYLES = ("direct", "edit", "sibling", "definition", "definition_sibling")


@dataclass(frozen=True)
class Case:
    lang: str
    moved: bool
    changed: bool
    field: str
    style: str

    @property
    def key(self):
        return f"{self.lang}-{int(self.moved)}{int(self.changed)}-{self.field}-{self.style}"

    @property
    def values(self):
        return FIELDS[self.lang][self.field]

    def source(self):
        term = self.values[0]
        if self.lang == "zh":
            return f"# 甲手册\n\nORCHID_KEY {term}参见《白桦办法》第十二条。"
        return f"# Alpha\n\nORCHID_KEY For {term}, see Section 12 of Birch Policy."

    def target(self, revision):
        """Change the unrelated footer even in the stable, no-move control."""
        new = revision == 2
        zh = self.lang == "zh"
        title = "白桦办法" if zh else "Birch Policy"
        heading = "第十二条" if zh else "Section 12"
        if new and self.moved:
            heading = "第十五条（原第十二条）" if zh else "Section 15 (formerly Section 12)"
        term, before, after = self.values
        value = after if new and self.changed else before
        definition = ""
        body = f"{term}为{value}。" if zh else f"The {term} is {value}."
        if self.style == "edit" and new:
            body = f"{term}规定为{value}。" if zh else f"The {term} shall be {value}."
        if self.style.startswith("definition"):
            body = f"执行本办法定义的{term}。" if zh else f"Apply the defined {term}."
            definition = (
                f"## 定义\n\n{term}是指{value}。"
                if zh
                else f"## Definitions\n\n{term} means {value}."
            )
        if self.style.endswith("sibling"):
            code = "B" if new else "A"
            body += f"登记表编号为{code}。" if zh else f" Use form {code}."
        footer = f"## 附记\n\n版次{revision}。" if zh else f"## Notes\n\nEdition {revision}."
        parts = [f"# {title}", f"## {heading}", body, definition, footer]
        return "\n\n".join(filter(None, parts)), f"{title} > {heading}", body


def cases():
    return [
        Case(*args) for args in product(FIELDS, (False, True), (False, True), FIELDS["en"], STYLES)
    ]


def inspect_hits(case, hits, source, target, revision, facts):
    """Check identity, snapshot and evidence independently of the alert rules."""
    if not hits or hits[0].chunk.lineage_id != source.lineage_id or hits[0].chunk.version != 1:
        return "wrong_first"
    first, *extra = hits
    if first.chunk.text_content != case.source().split("\n\n")[1]:
        return "wrong_first"
    if not extra:
        return "empty"
    hit = extra[0]
    chunk = hit.chunk
    if (
        len(extra) != 1
        or hit.hop_index != 2
        or hit.expanded_from_chunk_id != first.chunk.chunk_id
        or chunk.lineage_id != target.lineage_id
    ):
        return "wrong_target"
    _, path, body = case.target(revision)
    # A reused chunk may predate the document revision. Check visibility and
    # the independent edition marker rather than equating the two versions.
    marker = f"版次{revision}。" if case.lang == "zh" else f"Edition {revision}."
    visible = {(c.chunk_id, c.version) for c in facts if c.lineage_id == target.lineage_id}
    if (chunk.chunk_id, chunk.version) not in visible or not any(
        c.text_content == marker for c in facts
    ):
        return "wrong_snapshot"
    if chunk.section_path != path or chunk.text_content != body:
        return f"wrong_clause:{chunk.section_path}"
    prefix = f"B{revision}:{15 if case.moved and revision == 2 else 12}@{chunk.version}"
    term, before, after = case.values
    value = after if revision == 2 and case.changed else before
    if value in chunk.text_content:
        return prefix + "/text"
    glossary = "白桦办法 > 定义" if case.lang == "zh" else "Birch Policy > Definitions"
    for definition in hit.definitions:
        if (
            definition.term == term.casefold()
            and (definition.chunk_id, definition.version) in visible
            and definition.section_path == glossary
            and definition.definition.rstrip(".。") == value
        ):
            return prefix + f"/definition@{definition.version}"
    return prefix + "/insufficient"


def outcome(gold, alert):
    if alert is None:
        return "abstain"
    return ("TP" if gold else "FP") if alert else ("FN" if gold else "TN")


async def measure(svc, case):
    async def write(name, text, valid):
        return await svc.upsert_text(
            collection_name="default", external_id=name, text_content=text, valid_from=valid
        )

    source = await write("a", case.source(), START)
    old = await write("b", case.target(1)[0], START)
    new = await write("b", case.target(2)[0], CHANGE)
    if old.lineage_id != new.lineage_id or (source.version, old.version, new.version) != (1, 1, 2):
        raise ValueError("Unexpected ingest sequence")
    row = {"id": case.key, "gold": case.changed}
    snapshots_at = []
    for valid, tx, revision in CLOCKS:
        known = (old if tx == 1 else new).committed_at
        facts = await svc.storage.get_lineage_chunks_at(old.lineage_id, valid, known)
        snapshots_at.append((valid, known, revision, facts))
    for arm in ("Q1", "Q2"):
        # Same service and receipts, only query-time evidence differs.
        svc.cfg.lab.term_dependencies = arm == "Q2"
        snapshots, sources, clauses = [], [], []
        for valid, known, revision, facts in snapshots_at:
            response = await svc.search(
                collection_name="default",
                query="ORCHID_KEY",
                top_k=1,
                latency_mode="fast",
                temporal_mode="point_in_time",
                at_time=valid,
                at_tx_time=known,
                structural_hop=True,
                max_hop2_chunks=1,
            )
            hits = response.hits
            binding = inspect_hits(case, hits, source, old, revision, facts)
            snapshots.append(binding)
            if arm == "Q1" and binding.startswith("B"):
                sources.append(hits[0].chunk.text_content)
                chunk = hits[1].chunk
                clauses.append((chunk.section_path, chunk.text_content))
        row[arm] = snapshots
        if arm == "Q1":
            # Offline exhaustive scan: one registered link per isolated pair.
            complete = len(clauses) == len(CLOCKS)
            for name, texts in (("I0", sources), ("I2", clauses)):
                alert = texts[1] != texts[2] if complete else None
                row[name] = outcome(case.changed, alert)
    return row


async def run_case(case):
    with TemporaryDirectory(prefix="dr-dep-01-") as root:
        cfg = DeltaRAGConfig()
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(Path(root) / "test.db")
        cfg.storage.cas_dir = str(Path(root) / "blobs")
        cfg.models.embedding.provider = "mock"
        cfg.models.reranker.provider = "none"
        svc = DeltaRAGService(cfg)
        await svc.storage.init()
        try:
            return await measure(svc, case)
        finally:
            await svc.storage.close()


def summarize(rows):
    expected = {case.key: case for case in cases()}
    if len(rows) != len(expected) or {row["id"] for row in rows} != set(expected):
        raise ValueError("Duplicate, missing or unknown pair")
    total = Counter(
        {f"{arm}.{kind}": 0 for arm in ("I0", "I2") for kind in ("TP", "FP", "FN", "TN", "abstain")}
    )
    for arm in ("Q1", "Q2"):
        total.update(
            {
                f"{arm}.{key}": 0
                for key in ("located", "failed", "text", "definition", "insufficient")
            }
        )
    for row in rows:
        case = expected[row["id"]]
        if row["gold"] is not case.changed:
            raise ValueError("Wrong label")
        total[case.key.split("-")[1]] += 1
        for arm in ("Q1", "Q2"):
            if len(row[arm]) != len(CLOCKS):
                raise ValueError("Missing clock")
            for binding, (_, _, revision) in zip(row[arm], CLOCKS, strict=True):
                number = 15 if revision == 2 and case.moved else 12
                if not binding.startswith("B"):
                    total[arm + ".failed"] += 1
                    continue
                match = re.fullmatch(
                    rf"B{revision}:{number}@[1-{revision}]/(text|insufficient|definition@[1-{revision}])",
                    binding,
                )
                if not match:
                    raise ValueError("Wrong snapshot label")
                total[arm + ".located"] += 1
                total[arm + "." + match[1].split("@")[0]] += 1
        for arm in ("I0", "I2"):
            missing = any(not s.startswith("B") for s in row["Q1"])
            if (row[arm] == "abstain") != missing:
                raise ValueError("Unresolved reference scored as a decision")
            allowed = {"TP", "FN"} if case.changed else {"FP", "TN"}
            if not missing and row[arm] not in allowed:
                raise ValueError("Decision disagrees with label")
            total[arm + "." + row[arm]] += 1
    return dict(sorted(total.items()))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="Full matrix JSONL")
    action.add_argument("--case", help="Replay one pair by ID, printing its inputs and evidence")
    args = parser.parse_args()
    if args.case:
        selected = {case.key: case for case in cases()}.get(args.case)
        if not selected:
            parser.error(f"Unknown pair: {args.case}")
        print(selected.source(), selected.target(1)[0], selected.target(2)[0], sep="\n---\n")
        print(json.dumps(await run_case(selected), ensure_ascii=False))
        return
    rows = [await run_case(case) for case in cases()]
    print(json.dumps(summarize(rows), sort_keys=True))
    args.output.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


if __name__ == "__main__":
    asyncio.run(main())
