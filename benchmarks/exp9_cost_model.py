"""Price the reuse saving instead of timing it, with time and money kept apart.

The first Exp 9 budget expressed break-even as a multiple of the *mock* per-item embedding
time. That is a time ratio, not a price, and the review was right to call it out: a provider
bills per token, batches requests, and charges for neither memory nor parsing. This module
computes the two quantities separately.

Time model
    ΔT = overhead − saved_items × (t_embed + t_call / batch)
    overhead is the order-controlled non-embedding difference between the incremental and rebuild
    arms, taken from `exp9_timing_repeats.py` medians rather than a single run.

Money model
    ΔC = saved_items × tokens_per_item × p / 1e6 − overhead × r / 3600
    p is a published list price per million tokens, r an hourly compute rate. The break-even
    unit price p* = overhead × r / 3600 / (saved_tokens / 1e6) is directly comparable to a
    vendor's price list, which the earlier multiplier was not.

Inputs: the Exp 7A budget (reuse and relocation), the repeat-run medians, the parsed corpus
(token counts), and `exp9_prices.json`. Output: per-family numbers plus the verdict at each
published price.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))
BUDGET = ROOT / "benchmarks/evidence/exp9-citation-budget-2026-12-12/budget.json"
REPEATS = ROOT / "benchmarks/evidence/exp9-timing-repeats-2026-12-12/repeats.json"
CORPUS = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12/corpus/manifest.json"
PRICES = BENCH / "exp9_prices.json"
OUT = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12"
CNY_PER_USD = 7.10
BATCH_SIZE = 8
CALL_OVERHEAD_S = 0.15


def _tokens_per_item(corpus: Path) -> dict[str, float]:
    """Exact token counts with the embedding model's own tokenizer, not chars/4."""
    from exp9_encoder import MODEL, REVISION
    from transformers import AutoTokenizer

    manifest = json.loads(corpus.read_text())
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
    ratios = {}
    for family in manifest["families"]:
        cache = ROOT / family["editions"][1]["cache"]
        total, count = 0, 0
        with cache.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                total += len(tokenizer(row["text"], truncation=True, max_length=512)["input_ids"])
                count += 1
        ratios[family["family"]] = total / count if count else 0.0
    return ratios


def _repeats(repeats: Path) -> dict[str, dict]:
    """Order-controlled medians per family, plus the non-embedding difference they imply."""
    if not repeats.exists():
        return {}
    payload = json.loads(repeats.read_text())
    result = {}
    for family in payload["families"]:
        arms = family.get("arms", {})
        if "rebuild" not in arms or "incremental" not in arms:
            continue
        rebuild, incremental = arms["rebuild"], arms["incremental"]
        row = {
            "wall_delta_ms": incremental["wall_ms"]["median"] - rebuild["wall_ms"]["median"],
            "ci95": family.get("incremental_minus_rebuild_wall_ms", {}).get("ci95"),
            "rebuild_wall_ms": rebuild["wall_ms"]["median"],
            "incremental_wall_ms": incremental["wall_ms"]["median"],
            "parse": {arm: values["stages"]["parse_ms"]["median"]
                      for arm, values in arms.items() if "stages" in values},
        }
        for name, arm in (("rebuild", rebuild), ("incremental", incremental)):
            row[f"{name}_non_embed_ms"] = round(
                arm["wall_ms"]["median"] - arm["stages"]["embed_ms"]["median"], 1)
        row["overhead_ms"] = round(row["incremental_non_embed_ms"] - row["rebuild_non_embed_ms"], 1)
        result[family["family"]] = row
    return result


def _prices(path: Path) -> tuple[list[dict], list[dict]]:
    payload = json.loads(path.read_text())
    prices = []
    for entry in payload["prices"]:
        if entry.get("usd_per_million_tokens"):
            prices.append({"id": entry["id"], "usd_per_million_tokens":
                           entry["usd_per_million_tokens"], "source": entry["source"]})
        if entry.get("cny_per_million_tokens"):
            prices.append({"id": entry["id"],
                           "usd_per_million_tokens": round(entry["cny_per_million_tokens"]
                                                           / CNY_PER_USD, 5),
                           "source": entry["source"]})
    return prices, payload["compute_rates_usd_per_hour"]


def analyse(budget: dict, repeats: dict, tokens_per_item: dict[str, float],
            prices: list[dict], rates: list[dict], t_embed_s: float) -> dict:
    families = []
    for row in budget["families"]:
        family = row["family"]
        saved_items = row["embedded_items"]["saved"]
        tokens = tokens_per_item.get(family, 0.0)
        saved_tokens = saved_items * tokens
        repeat = repeats.get(family)
        if not repeat or repeat.get("overhead_ms") is None:
            overhead_s = row["timings_ms"]["non_embedding_overhead"] / 1000.0
            overhead_source = "single-shot Exp 7A run (no repeat evidence)"
        else:
            overhead_s = repeat["overhead_ms"] / 1000.0
            overhead_source = "median of order-randomised repeats"
        calls = saved_items / BATCH_SIZE
        delta_t = overhead_s - saved_items * (t_embed_s + CALL_OVERHEAD_S / BATCH_SIZE)
        record = {
            "family": family,
            "saved_items": saved_items,
            "tokens_per_item": round(tokens, 1),
            "saved_tokens": round(saved_tokens),
            "relocation_ms": row["timings_ms"]["relocation"],
            "overhead_s": round(overhead_s, 3),
            "overhead_source": overhead_source,
            "delta_time_s": round(delta_t, 3),
            "time_verdict": "incremental_faster" if delta_t < 0 else "incremental_slower",
            "api_calls_saved": round(calls),
            "break_even": {},
        }
        for rate in rates:
            overhead_cost = overhead_s * rate["usd_per_hour"] / 3600.0
            break_even_price = ((overhead_cost / (saved_tokens / 1e6))
                                if saved_tokens else None)
            record["break_even"][rate["id"]] = {
                "usd_per_hour": rate["usd_per_hour"],
                "overhead_cost_usd": round(overhead_cost, 8),
                "break_even_usd_per_million_tokens": (float(break_even_price)
                                                     if break_even_price is not None else None),
            }
        record["price_verdicts"] = [
            {
                "price": price["id"],
                "usd_per_million_tokens": price["usd_per_million_tokens"],
                "saved_usd": round(saved_tokens / 1e6 * price["usd_per_million_tokens"], 8),
                "net_usd_by_rate": {
                    rate["id"]: round(saved_tokens / 1e6 * price["usd_per_million_tokens"]
                                      - overhead_s * rate["usd_per_hour"] / 3600.0, 8)
                    for rate in rates
                },
            }
            for price in prices
        ]
        families.append(record)
    total_saved_items = sum(row["saved_items"] for row in families)
    total_saved_tokens = sum(row["saved_tokens"] for row in families)
    total_overhead = sum(row["overhead_s"] for row in families)
    baseline = next((rate for rate in rates if rate["id"] == "laptop-cpu"), rates[0])
    return {
        "schema_version": 1,
        "experiment": "exp9-cost-model",
        "status": "draft_only",
        "formal_truth": False,
        "model": {
            "delta_time": "overhead - saved_items * (t_embed + t_call / batch)",
            "delta_cost": "saved_tokens/1e6 * p - overhead_hours * r",
            "break_even_price": "overhead_hours * r / (saved_tokens / 1e6)",
            "t_embed_s_per_item": t_embed_s,
            "batch_size": BATCH_SIZE,
            "call_overhead_s": CALL_OVERHEAD_S,
            "cny_per_usd": CNY_PER_USD,
        },
        "families": families,
        "aggregate": {
            "saved_items": total_saved_items,
            "saved_tokens": total_saved_tokens,
            "overhead_s": round(total_overhead, 3),
            "delta_time_s": round(total_overhead - total_saved_items * t_embed_s, 3),
            "break_even_usd_per_million_tokens": {
                rate["id"]: (float(total_overhead * rate["usd_per_hour"] / 3600.0
                                   / (total_saved_tokens / 1e6))
                             if total_saved_tokens else None)
                for rate in rates
            },
            "cheapest_published_price": min(
                (price["usd_per_million_tokens"] for price in prices), default=None),
            "most_expensive_published_price": max(
                (price["usd_per_million_tokens"] for price in prices), default=None),
        },
        "baseline_rate": baseline["usd_per_hour"],
        "caveats": [
            ("Published prices are list prices per input token; batching discounts, retries, "
             "rate limits and storage are excluded."),
            ("Compute rates cover the machine, not engineering time, and a server that stays up "
             "for other work does not attribute its idle hours to this comparison."),
            ("Token counts come from the bge-m3 tokenizer on the parsed chunks, so a different "
             "vendor tokenizer will move saved_tokens by its own ratio."),
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=Path, default=BUDGET)
    parser.add_argument("--repeats", type=Path, default=REPEATS)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--prices", type=Path, default=PRICES)
    parser.add_argument("--decoupling", type=Path, default=OUT / "decoupling.json")
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    budget = json.loads(args.budget.read_text())
    repeats = _repeats(args.repeats)
    tokens = _tokens_per_item(args.corpus)
    prices, rates = _prices(args.prices)
    t_embed_s = 0.0
    if args.decoupling.exists():
        payload = json.loads(args.decoupling.read_text())
        totals = [(family["arms"]["A"]["index_seconds"], family["arms"]["A"]["vectors_embedded"])
                  for family in payload["families"] if "A" in family["arms"]]
        if totals:
            t_embed_s = sum(seconds for seconds, _ in totals) / sum(vectors for _, vectors in totals)
    if not t_embed_s:
        raise SystemExit("run_exp9_decoupling.py must finish before the cost model is meaningful")
    payload = analyse(budget, repeats, tokens, prices, rates, t_embed_s)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "cost.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for row in payload["families"]:
        print(f"{row['family']:<32} saved={row['saved_items']:>6} items "
              f"({row['saved_tokens']:>9} tokens)  overhead={row['overhead_s']:>7}s  "
              f"dT={row['delta_time_s']:>8}s  "
              f"p*={row['break_even']['laptop-cpu']['break_even_usd_per_million_tokens']}")
    aggregate = payload["aggregate"]
    print(f"aggregate p* per 1M tokens: {aggregate['break_even_usd_per_million_tokens']} "
          f"vs published {aggregate['cheapest_published_price']}–"
          f"{aggregate['most_expensive_published_price']} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
