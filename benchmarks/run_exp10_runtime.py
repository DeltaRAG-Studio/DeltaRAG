"""Exercise the opt-in service on cached E/F vectors without new provider calls."""

import argparse
import asyncio
import json
from collections import Counter
from functools import partial
from types import SimpleNamespace

from run_exp10d import run
from run_exp10e import BASE, replay
from run_exp10g import vectors

from benchmarks.exp10d_score import gold, questions, score, summary
from benchmarks.exp10e_compare import PROVIDERS
from benchmarks.prepare_exp10_lifecycle import digest, encode
from deltarag.config import LabConfig


class ChatPath:
    def __init__(self, service, compact):
        self.compact = compact
        self.service = service
        self.upsert_text = service.upsert_text

    async def search(self, **kwargs):
        if self.compact:
            kwargs["top_k"] = 1
        collection = kwargs.pop("collection_name")
        pairs, _, _ = await self.service.search_multi(collection_names=[collection], **kwargs)
        return SimpleNamespace(hits=[h for _, h in pairs])


async def enabled(svc, *, compact, expanded, federated):
    from deltarag.models import SystemSettingsUpdateRequest

    await svc.update_settings(
        SystemSettingsUpdateRequest(
            lab=LabConfig(
                intent_routing_default=federated,
                term_dependencies=federated,
                adaptive_outline_rerank=federated,
                snapshot_citation_binding=True,
                exact_identifier_retrieval=True,
                structural_recall_rescue=True,
                adaptive_reranking=True,
                search_model_cache=True,
                adaptive_tree_weight=expanded,
                exact_query_bypass=expanded,
                reuse_leaf_vectors=expanded,
            )
        )
    )
    entry = ChatPath(svc, compact) if federated else svc
    if not compact:
        return await run(entry)
    original = svc.search
    skipped = []

    async def single(**kwargs):
        if not federated:
            kwargs["top_k"] = 1
        result = await original(**kwargs)
        skipped.append(result.embedding_skipped_exact)
        return result

    svc.search = single
    try:
        output = await run(entry)
        for row, bypass in zip(output["rows"], skipped, strict=True):
            row["bypass"] = bypass
        return output
    finally:
        svc.search = original


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--expanded", action="store_true")
    parser.add_argument("--federated", action="store_true")
    args = parser.parse_args()
    compact = args.compact
    expanded = compact or args.expanded or args.federated
    qs = questions()
    refs = gold(qs)
    out = BASE.parent.parent / "evidence/exp10-runtime"
    out.mkdir(exist_ok=True)
    for p in PROVIDERS:
        raw = json.loads((BASE / p / "results.out").read_bytes())
        calls, output = await replay(
            p,
            vectors(p, raw),
            partial(enabled, compact=compact, expanded=expanded, federated=args.federated),
        )
        results = []
        for r in output["rows"]:
            if r["arm"] != "pit":
                continue
            q = qs[r["id"]]
            matches = []
            for rank, h in enumerate(r["hits"], 1):
                cycle, start, end = json.loads(h["text"].removeprefix("Record: "))
                if cycle == q["cycle"]:
                    matches.append([rank, start, end])
            supported = matches[0][1] <= q["valid_at"] < matches[0][2] if matches else None
            results.append(score(r, refs[r["id"]], {"matches": matches, "supported": supported}))
        report = {
            "model": raw["embedding"],
            "metrics": summary(results),
            "cached_inputs": dict(Counter(k for k, _ in calls)),
            "items": results,
        }
        if compact:
            report["top_k"] = 1
            report["metrics"].pop("top5", None)
            report["bypass"] = [[row["id"], row["arm"]] for row in output["rows"] if row["bypass"]]
        print(p, report["metrics"], report["cached_inputs"], flush=True)
        data = encode(report)
        prefix = "compact-" if compact else "expanded-" if expanded else ""
        if args.federated:
            prefix = "federated-" + prefix
            # Match the single-entry schema for byte-level comparisons.
        (out / f"{prefix}{p}-{digest(data)[:10]}.json").write_bytes(data)


if __name__ == "__main__":
    asyncio.run(main())
