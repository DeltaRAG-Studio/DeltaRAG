"""Offline replay: matched tree ablation, snapshot checks and exact-key routing."""

import asyncio
import json
from collections import Counter
from datetime import UTC, datetime

import run_exp10d as d
from run_exp10e import BASE, key, replay

from benchmarks.exp10b import freeze
from benchmarks.exp10d_blind import questions
from benchmarks.exp10e_compare import PROVIDERS
from benchmarks.prepare_exp10_lifecycle import digest, encode

OUT = d.ROOT / "evidence/exp10g"


def vectors(p, raw):
    plan = json.loads((BASE / "plan.json").read_bytes())
    cache = {}
    for role in ("document", "query"):
        pending = [x for x in plan if x[0] == role]
        sizes = [1] if p == "dashscope" else ([16, 128] if role == "document" else [128])
        for size in sizes:
            rest = []
            for i in range(0, len(pending), size):
                batch = pending[i : i + size]
                path = (
                    BASE / p / (key([raw["embedding"], raw["rerank"], 1024, role, batch]) + ".json")
                )
                if not path.exists():
                    rest.extend(batch)
                    continue
                values = json.loads(path.read_bytes())["value"]
                for name, v in zip(batch, values, strict=True):
                    if len(v) != 1024:
                        raise ValueError("dimension mismatch")
                    cache[tuple(name)] = v
            pending = rest
        if pending:
            raise ValueError("missing frozen vectors")
    return cache


def paths(nodes):
    for n in nodes:
        yield n.section_path
        yield from paths(n.children)


def route(query, hits, outline, chunks):
    if not query.startswith("Cycle ") or not query.endswith(" Record"):
        return "rerank", None
    section = query.removesuffix(" Record")
    if outline.count(section) != 1:
        return "rerank", None
    candidates = [c for c in chunks if c.section_path == section]
    if len(candidates) != 1:
        return "rerank", None
    c = candidates[0]
    if not c.text_content.startswith("Record: "):
        return "rerank", None
    cycle, start, end = json.loads(c.text_content.removeprefix("Record: "))
    if section != "Cycle " + cycle or start >= end:
        return "rerank", None
    return ("local" if any(h["text"] == c.text_content for h in hits) else "rescue"), c


async def experiment(svc, p, raw):
    qs = questions()
    collection = await svc.ensure_collection(d.COLLECTION)
    sources = {}
    for name, folder in (("exp10-lifecycle", "exp10"), ("exp10b", "exp10b")):
        for family in json.loads((d.ROOT / "fixtures" / f"{name}.json").read_bytes())["families"]:
            path = family["path"]
            sources[path] = []
            for v in family["versions"]:
                content = d.normalize(d.ROOT / "datasets" / folder, v)
                clock = datetime.fromisoformat(v["recorded"])
                with d.freeze_commit_clock(clock):
                    await d._upsert(svc, "incremental", path, path, content, d.VALID_FROM)
                sources[path].append((clock, content, v["ref"]))
    results = []
    for r in raw["rows"]:
        if r["arm"] != "pit":
            continue
        q = qs[r["id"]]
        path = q["path"]
        valid = datetime.fromisoformat(q["valid_at"]).replace(tzinfo=UTC)
        tx = datetime.fromisoformat(q["known_at"])
        expected = 1 + int(tx >= sources[path][1][0])
        _, content, ref = sources[path][expected - 1]
        outlines = await svc.storage.list_visible_outlines(collection.collection_id, valid, tx)
        [(lid, version, _, nodes)] = [o for o in outlines if o[2] == path]
        outline = list(paths(nodes))
        chunks = await svc.storage.get_lineage_chunks_at(lid, valid, tx)
        wanted = [tuple(part.removeprefix("# ").split("\n\n")) for part in content.split("\n\n# ")]
        actual = [(c.section_path, c.text_content) for c in chunks]
        consistent = (
            version == expected
            and Counter(wanted) == Counter(actual)
            and Counter(outline) == Counter(s for s, _ in wanted)
        )
        rankings = {}
        for enabled in (False, True):
            response = await svc.search(
                collection_name=d.COLLECTION,
                lineage_ids=[path],
                query=r["query"],
                top_k=5,
                latency_mode="fast",
                temporal_mode="point_in_time",
                at_time=valid,
                at_tx_time=tx,
                tree_boost_enabled=enabled,
                historical_tree_boost=enabled,
            )
            rankings["tree" if enabled else "plain"] = [
                {
                    "section": h.chunk.section_path,
                    "text": h.chunk.text_content,
                    "version": h.chunk.version,
                }
                for h in response.hits
            ]
        hits = rankings["tree"]
        same = hits == [{k: h[k] for k in ("section", "text", "version")} for h in r["hits"]]
        if not consistent:
            raise ValueError("snapshot mismatch")
        mode, c = route(r["query"], hits, outline, chunks)
        fixed_mode, _ = route(r["query"], r["hits"], outline, chunks)
        if fixed_mode == "local":
            rankings["gate"] = sorted(r["hits"], key=lambda h: h["section"] != c.section_path)
        else:
            rankings["gate"] = r["reranked"]
        if c is None:
            if r["query"].removesuffix(" Record") in outline:
                raise ValueError("ambiguous cycle")
            mode = "no_record"
            chosen = []
        else:
            first = {"section": c.section_path, "text": c.text_content, "version": c.version}
            chosen = [first] + [h for h in hits if h != first][:4]
        rankings["adaptive"] = [
            {
                **h,
                "origin": h["version"],
                "version": version if (h["section"], h["text"]) in actual else h["version"],
            }
            for h in chosen
        ]
        results.append(
            {
                "id": r["id"],
                "provider": p,
                "mode": mode,
                "gate_remote": fixed_mode != "local" and len(r["hits"]) > 1,
                "consistent": consistent,
                "same": same,
                "ref": ref,
                "snapshot": version,
                "count": len(chunks),
                "rankings": rankings,
            }
        )
    return results


async def main(repeat=0):
    OUT.mkdir(exist_ok=True)
    meta = json.loads((d.ROOT / "evidence/exp10e/result.json").read_bytes())
    for p in PROVIDERS:
        data = (BASE / p / "results.out").read_bytes()
        if digest(data) != meta["runs"][p]["sha256"]:
            raise ValueError("frozen data drift")
        raw = json.loads(data)
        calls, rows = await replay(
            p, vectors(p, raw), lambda svc, p=p, raw=raw: experiment(svc, p, raw)
        )
        print(
            p,
            len(calls),
            Counter((r["consistent"], r["same"], r["mode"]) for r in rows),
            flush=True,
        )
        target = BASE / p / ("routed.out" if repeat == 0 else f"repeat-{repeat}.out")
        freeze(target, encode(rows))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=0)
    asyncio.run(main(parser.parse_args().repeat))
