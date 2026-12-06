"""Render the complete paired retrieval results from an archived summary."""

DATASET_LABELS = {
    "scifact": "BEIR SciFact",
    "nfcorpus": "BEIR NFCorpus",
    "tatdqa": "ViDoRe TAT-DQA",
}
ARM_LABELS = {
    "bm25": "BM25",
    "dense": "Dense",
    "rrf": "RRF",
    "potas": "PoTAS",
    "potas_rerank": "PoTAS + rerank",
}


def render_full_retrieval(summary: dict, evidence_link: str) -> str:
    runs = summary["datasets"]
    protocol = runs["tatdqa"]["protocol"]
    ep, embedding, dimensions = protocol["embedding"]
    rp, reranker = protocol["reranker"]
    groups = runs["tatdqa"]["bootstrap_groups"]
    budget = protocol["rerank_candidates"]
    top_k = protocol["top_k"]
    lines = [
        "## Full-corpus retrieval, paired comparison",
        "",
        (
            f"These runs use `{ep}/{embedding}` ({dimensions} dimensions), "
            f"`{rp}/{reranker}`, SQLite exact dense search, and DeltaRAG's SQLite BM25 scorer. "
            f"TOC boosting is disabled. Each arm searches the entire dataset. The two PoTAS arms "
            f"share one query embedding and the same ordered pool of up to {budget} candidates, "
            f"with up to {top_k} results returned. ViDoRe uses page images with OCR disabled and "
            "reuses the validated full-split embedding index. BEIR uses one text chunk per document, "
            "capped at 3,500 characters including its title."
        ),
        "",
        (
            "Scores are means across test queries. nDCG uses the BEIR/TREC linear relevance gain. "
            f"Paired 95% percentile bootstrap intervals use {summary['bootstrap_draws']:,} repetitions "
            f"with seed `{summary['seed']}`. BEIR resamples test queries, and ViDoRe resamples the "
            f"{groups} labeled-page groups to preserve dependence between questions about the same page. "
            "Each estimate weights individual queries equally. The intervals are pointwise. "
            "Latency is the sum of the stages used by each arm during the concurrent run."
        ),
        "",
        (
            f"[Machine-readable results]({evidence_link}/summary.json) · "
            "[Reproduction commands](README.md#beir-和-vidore-检索基准)"
        ),
        "",
    ]
    for dataset, label in DATASET_LABELS.items():
        run = runs[dataset]
        meta = run["protocol"]
        unit = "pages" if dataset == "tatdqa" else "documents"
        label_count = f"{meta['documents']:,} {unit}, {meta['queries']:,} queries"
        metrics = [metric for metric in run["arms"]["potas"] if "@" in metric]
        lines.extend(
            [
                f"### {label} ({label_count})",
                "",
                "| Configuration | " + " | ".join(metrics) + " | P50 latency | P95 latency |",
                "| :--- | " + " | ".join(["---:"] * (len(metrics) + 2)) + " |",
            ]
        )
        for arm, values in run["arms"].items():
            scores = [f"{values[metric]:.2f}%" for metric in metrics]
            latency = [f"{values[key]:,.1f} ms" for key in ("p50_ms", "p95_ms")]
            lines.append("| " + " | ".join([ARM_LABELS[arm], *scores, *latency]) + " |")
        lines.extend(
            [
                "",
                "Paired differences in percentage points, with 95% confidence intervals.",
                "",
                "| Treatment minus control | " + " | ".join(metrics) + " |",
                "| :--- | " + " | ".join(["---:"] * len(metrics)) + " |",
            ]
        )
        for pair in run["paired"]:
            comparison = f"{ARM_LABELS[pair['treatment']]} − {ARM_LABELS[pair['control']]}"
            cells = []
            for metric in metrics:
                values = pair["metrics"][metric]
                low, high = values["ci95_pp"]
                cells.append(f"{values['difference_pp']:+.2f} [{low:+.2f}, {high:+.2f}]")
            lines.append("| " + " | ".join([comparison, *cells]) + " |")
        lines.extend(
            [
                "",
                (
                    f"[Per-query rankings and qrels]({evidence_link}/{dataset}/per_query.jsonl.gz) · "
                    f"[Dataset hashes and run protocol]({evidence_link}/{dataset}/protocol.json)"
                ),
                "",
            ]
        )
    return "\n".join(lines)
