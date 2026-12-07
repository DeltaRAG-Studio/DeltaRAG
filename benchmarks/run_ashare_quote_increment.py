"""Compare DeltaRAG RAG vs exact quote routing before and after additive index writes."""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from collect_ashare_history import read_rows, save, sha, write_rows

from deltarag.config import DailyQuotesConfig, DeltaRAGConfig
from deltarag.engine.benchmark_metrics import mrr_at_k, ndcg_at_k, recall_at_k
from deltarag.engine.service import DeltaRAGService

NAME = "ashare"
FIELDS = ("open", "close", "high", "low")
CODE_DATES = ("2024", "2025", "2026")


def quarter(day):
    return f"{day[:4]}Q{(int(day[5:7]) + 2) // 3}"


def price_id(code, day):
    return f"price:{code}:{quarter(day)}"


def quarter_docs(bars, companies):
    grouped = defaultdict(list)
    for r in bars:
        grouped[(r["code"], quarter(r["date"]))].append(r)
    for (code, qr), rows in sorted(grouped.items()):
        dates = [r["date"] for r in rows]
        iso_range = f"{dates[0]} 至 {dates[-1]}"
        title = f"{companies[code]}（{code}）日线行情 · {qr}"
        lines = [f"{iso_range} 人民币未复权。交易日 | 开盘价 | 收盘价 | 最高价 | 最低价 | 成交量（股）。"]
        # Blank lines give the generic text parser clean places to split without clipping rows.
        for i, r in enumerate(rows, 1):
            lines.append(" | ".join([r["date"], *(r[k] for k in FIELDS), r["volume_shares"] or ""]))
            if i % 12 == 0:
                lines.append("")
        yield {"_id": f"price:{code}:{qr}", "kind": "price", "companies": [code], "title": title,
               "trade_dates": dates, "published": dates[-1], "source_url": rows[0]["source_url"],
               "text": "\n".join(lines)}


def history_questions(reports, news, bars, companies):
    rng = random.Random(20241207)
    out = []
    by_q = defaultdict(list)
    by_code = defaultdict(list)
    for r in bars:
        by_q[quarter(r["date"])].append(r)
        by_code[(r["code"], quarter(r["date"]))].append(r)
    def add(query, group, relevant, values=None):
        out.append({"_id": f"hx{len(out)+1:03d}", "text": query, "slice": group,
                    "qrels": dict.fromkeys(relevant, 2), "expected_facts": values or {}})

    for qr, rows in sorted(by_q.items()):
        selected = rng.sample(rows, 2)
        for n, bar in enumerate(selected):
            code, day = bar["code"], bar["date"]
            key, prompt = (("close", "收盘价"), ("high", "最高成交价"))[n]
            add(f"{code} 在 {day} 的{prompt}是多少？", "price", [price_id(code, day)],
                {"field": key, "date": day, "value": bar[key]})

    revenue = "营业总收入（元）"
    fn = defaultdict(list)
    for r in reports:
        if revenue in r["card_metrics"]:
            fn[r["period"]].append(r)
    report_examples = {}
    period_label = {"03-31": "一季度", "06-30": "上半年", "09-30": "前三季度", "12-31": "全年"}
    for period, rows in sorted(fn.items()):
        for r in rng.sample(rows, 3):
            code = r["companies"][0]
            phr = f"{period[:4]}年{period_label[period[5:]]}"
            add(f"{companies[code]} {phr}的财报里累计营业总收入是多少？", "report", [r["_id"]],
                {"value": r["card_metrics"][revenue], "field": revenue})
            if (code, quarter(period)) in by_code:
                report_examples.setdefault(quarter(period), r)
    for qr, r in sorted(report_examples.items()):
        code = r["companies"][0]
        bar = by_code[code, qr][-1]
        month = period_label[r["period"][5:]]
        add(f"{companies[code]} {r['period'][:4]}年{month}累计营业总收入是多少？"
            f" 另请给出 {bar['date']} 的收盘价。", "cross",
            [r["_id"], price_id(code, bar["date"])],
            {"value": bar["close"], "field": "close", "date": bar["date"]})

    news_groups = defaultdict(list)
    for r in news:
        news_groups[quarter(r["published"])].append(r)
    for qr, rows in sorted(news_groups.items()):
        r = rng.choice(rows)
        code = r["companies"][0]
        peers = [story["_id"] for story in rows if code in story["companies"]
                 and story["published"] == r["published"]]
        add(f"{companies[code]}在{r['published']}有哪些公司新闻？", "news", peers)
        if (code, qr) in by_code:
            bar = by_code[code, qr][-1]
            add(f"{companies[code]}在{r['published']}有哪些公司新闻？"
                f" 另请给出{bar['date']}的收盘价。", "cross",
                [*peers, price_id(code, bar["date"])],
                {"value": bar["close"], "field": "close", "date": bar["date"]})
    return out


def metric_trace(query, hits, timing, channels, degradations):
    ids = list(dict.fromkeys(h.chunk.external_id for h in hits))
    relevant = set(query["qrels"])
    desired_types = {k.split(":")[0] for k in relevant}
    ids10 = set(ids[:10])
    present_types = {k.split(":")[0] for k in relevant & ids10}
    structured = [h.daily_quote.model_dump(mode="json") for h in hits if h.daily_quote]
    desired = query.get("expected_facts") or {}
    correct_value = None
    if "date" in desired and "field" in desired:
        correct_value = any(
            x["trade_date"] == desired["date"] and x["requested_field"] == desired["field"]
            and Decimal(x["requested_value"]) == Decimal(str(desired["value"]))
            for x in structured
        )
    return {"qid": query["_id"], "slice": query["slice"], "query": query["text"],
            "expected": sorted(relevant), "retrieved": ids[:20],
            **{f"recall@{k}": recall_at_k(ids, query["qrels"], k) for k in (1, 5, 10, 20)},
            "mrr@10": mrr_at_k(ids, query["qrels"], 10),
            "ndcg@10": ndcg_at_k(ids, query["qrels"], 10),
            "all_types@10": desired_types == present_types,
            "all_documents@10": relevant <= ids10,
            "latency_ms": round(timing, 3), "channels": channels, "degradations": degradations,
            "structured": structured, "exact_quote_value": correct_value}


def summary(rows):
    groups = {"all": rows}
    for name in sorted({row["slice"] for row in rows}):
        groups[name] = [row for row in rows if row["slice"] == name]
    output = {}
    for group, items in groups.items():
        metrics = {name: round(statistics.fmean(r[name] for r in items), 6)
                   for name in ("recall@1", "recall@5", "recall@10", "recall@20", "mrr@10",
                                "ndcg@10", "all_types@10", "all_documents@10")}
        exact = [row["exact_quote_value"] for row in items if row["exact_quote_value"] is not None]
        output[group] = {"n": len(items), **metrics,
                         "exact_value_total": len(exact), "exact_value_correct": sum(exact),
                         "latency_p50_ms": round(statistics.median(i["latency_ms"] for i in items), 3)}
    return output


async def evaluate(svc, queries, out, label):
    traces = []
    for i, q in enumerate(queries, 1):
        started = time.perf_counter()
        res = await svc.search(collection_name=NAME, query=q["text"], latency_mode="accurate",
                               fusion_mode="rrf", top_k=50)
        traces.append(metric_trace(
            q, res.hits, (time.perf_counter() - started) * 1000, res.channels.model_dump(),
            [d.code for d in res.degradations],
        ))
        if i % 25 == 0:
            print(f"{label}: {i}/{len(queries)}", flush=True)
    write_rows(out / f"traces_{label}.jsonl", traces)
    output = summary(traces)
    save(out / f"metrics_{label}.json", output)
    print(label, json.dumps(output, ensure_ascii=False), flush=True)
    return output


async def ingest(svc, docs, label):
    counts = Counter()
    started = time.perf_counter()
    for i, doc in enumerate(docs, 1):
        receipt = await svc.upsert_text(
            collection_name=NAME, external_id=doc["_id"], title=doc["title"],
            text_content=f"{doc['title']}\n{doc['text']}", source_format="md",
        )
        if receipt.version != 1:
            raise RuntimeError(f"increment attempted to reindex a baseline document: {doc['_id']}")
        counts[doc["kind"]] += 1
        if i % 500 == 0:
            print(label, i, flush=True)
    return {"documents": dict(counts), "seconds": round(time.perf_counter() - started, 3)}


async def anchor_state(svc, ids):
    col = await svc.storage.get_collection(NAME)
    lineages = await svc.storage.list_lineages(col.collection_id, include_deleted=False)
    return {r.external_id: [r.lineage_id, r.current_version] for r in lineages if r.external_id in ids}


async def run(args):
    base, hist, out = args.base, args.history, args.out
    out.mkdir(parents=True, exist_ok=True)
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(out / "deltarag-evaluation.db")
    config.storage.cas_dir = str(out / "blobs")
    config.models.embedding.provider = "mock"
    config.models.embedding.model = "ashare-mock-vl-1024"
    config.models.reranker.provider = "none"
    config.models.llm.provider = "none"
    config.models.embedding.dimensions = 1024
    source_file = base / "rag_corpus.jsonl"
    question_file = base / "queries.jsonl"
    original = json.loads((base / "metrics.json").read_bytes())
    base_hashes = {p.name: sha(p) for p in (source_file, question_file, base / "qrels.tsv")}
    assert base_hashes == original["sha256"], "baseline corpus and qrels must be byte-identical"
    base_docs, qs = read_rows(source_file), read_rows(question_file)
    assert len(qs) == 114
    ids = {r["_id"] for r in base_docs}
    assert len(ids) == 3098

    def route(svc, db=None):
        cfg = None if db is None else DailyQuotesConfig(database=str(out / db), tenant_id="default",
                                                        collection=NAME)
        svc.cfg.daily_quotes = cfg
        svc.load_daily_quotes()

    svc = DeltaRAGService(config)
    await svc.start()
    try:
        if args.phase == "baseline":
            data = await ingest(svc, base_docs, "baseline ingest")
            save(out / "baseline_lineages.json", await anchor_state(svc, ids))
            before = await evaluate(svc, qs, out, "baseline_rag")
            route(svc, "quotes-baseline.sqlite")
            after = await evaluate(svc, qs, out, "baseline_routed")
            route(svc)
            # An opt-out sends identical questions through the original model path again.
            control = read_rows(out / "traces_baseline_rag.jsonl")
            for name in ("price", "report", "news", "cross"):
                sample = next(q for q in qs if q["slice"] == name)
                res = await svc.search(collection_name=NAME, query=sample["text"], top_k=50)
                expected = next(r for r in control if r["qid"] == sample["_id"])
                ids20 = list(dict.fromkeys(h.chunk.external_id for h in res.hits))[:20]
                assert ids20 == expected["retrieved"] and res.channels.daily_quote == 0
            save(out / "baseline_comparison.json", {"base_hashes": base_hashes, "indexing": data,
                                                   "rag": before, "routed": after, "rollback_checks": 4})
            return

        seed = json.loads((out / "baseline_lineages.json").read_bytes())
        assert len(seed) == len(ids) and await anchor_state(svc, ids) == seed
        company_names = {r["code"]: r["name"] for r in read_rows(base / "companies.jsonl")}
        bars = read_rows(hist / "prices_increment.jsonl")
        report_rows = read_rows(hist / "reports_increment.jsonl")
        archive_news = read_rows(hist / "news_increment.jsonl")
        supplement = hist / "news_sina_increment.jsonl"
        if supplement.is_file():
            archive_news += read_rows(supplement)
        unique_news = {}
        for r in archive_news:
            if r["_id"] in ids:
                continue
            if r["_id"] in unique_news:
                prev = unique_news[r["_id"]]
                prev["companies"] = sorted(set(prev["companies"] + r["companies"]))
            else:
                unique_news[r["_id"]] = r
        archive_news = list(unique_news.values())
        quotes = list(quarter_docs(bars, company_names))
        increments = report_rows + archive_news + quotes
        inc_ids = {r["_id"] for r in increments}
        assert not ids & inc_ids and len(increments) == len(inc_ids)
        write_rows(out / "rag_increment.jsonl", increments)
        historical_qs = history_questions(report_rows, archive_news, bars, company_names)
        assert all(set(q["qrels"]).issubset(inc_ids) for q in historical_qs)
        write_rows(out / "history_queries.jsonl", historical_qs)
        if args.replay:
            live = await anchor_state(svc, inc_ids)
            assert live.keys() == inc_ids and all(version == 1 for _, version in live.values())
            data = {"documents": dict(Counter(d["kind"] for d in increments)), "seconds": 0.0,
                    "mode": "replay_on_copy_of_incremental_index"}
        else:
            data = await ingest(svc, increments, "historical increment")
        assert await anchor_state(svc, ids) == seed
        original_rag = await evaluate(svc, qs, out, "increment_rag")
        historical_rag = await evaluate(svc, historical_qs, out, "history_rag")
        route(svc, "quotes-increment.sqlite")
        original_routed = await evaluate(svc, qs, out, "increment_routed")
        historical_routed = await evaluate(svc, historical_qs, out, "history_routed")
        assert await anchor_state(svc, ids) == seed
        save(out / "increment_comparison.json", {
            "base_hashes": base_hashes, "unchanged_original_lineages_and_versions": len(seed),
            "ingest": data, "new_bar_count": len(bars),
            "all_history_documents": len(increments), "original": {"rag": original_rag, "routed": original_routed},
            "historical": {"rag": historical_rag, "routed": historical_routed},
            "sha256": {p: sha(out / p) for p in ("rag_increment.jsonl", "history_queries.jsonl")},
        })
    finally:
        await svc.stop()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase", choices=("baseline", "increment"))
    cli.add_argument("--base", type=Path, required=True)
    cli.add_argument("--history", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--replay", action="store_true",
                     help="evaluate a copy of the already-expanded index without reingesting")
    args = cli.parse_args()
    if args.replay and args.phase != "increment":
        cli.error("--replay requires the increment phase")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
