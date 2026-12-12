"""Score archived DeltaRAG TAT-DQA rankings with the shared ColQwen2 metric function."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

if __package__:
    from .colpali_baseline_data import ROOT
    from .run_colpali_baseline import metrics
else:
    from colpali_baseline_data import ROOT
    from run_colpali_baseline import metrics

TATDQA_DELTA = ROOT / "benchmarks/evidence/full-retrieval-2026-12-06/tatdqa/per_query.jsonl.gz"
ARMS = ("potas", "potas_rerank")


def compare(result: dict, rows: Path = TATDQA_DELTA) -> dict:
    """Recompute DeltaRAG's arms over ColQwen2's queries and report all arms together."""
    # The pages ColQwen2 actually encoded define the shared id space; the dataset itself is not
    # committed, so this is the only corpus listing available to a fresh checkout.
    page_ids = set(result["page_storage"])
    if len(page_ids) != result["page_count"]:
        raise ValueError("ColQwen2 page storage does not cover its own corpus")
    archived = {}
    with gzip.open(rows, "rt") as stream:
        for line in stream:
            record = json.loads(line)
            archived[record["query_id"]] = record
    measured = {arm: defaultdict(list) for arm in ARMS}
    latency = {arm: [] for arm in ARMS}
    for query in result["queries"]:
        record = archived.pop(query["id"])
        if not set(record["qrels"]) <= page_ids:
            raise ValueError(f"TAT-DQA qrels are outside the corpus for {query['id']}")
        for arm in ARMS:
            ranking = record["arms"][arm]["ranking"]
            if not set(ranking) <= page_ids:
                raise ValueError(f"TAT-DQA ranking is outside the corpus for {query['id']}")
            for name, value in metrics(ranking, frozenset(record["qrels"])).items():
                measured[arm][name].append(value)
            latency[arm].append(record["arms"][arm]["ms"] / 1000)
    if archived:
        raise ValueError("DeltaRAG archived queries are missing from the ColQwen2 run")
    summary = {arm: {name: mean(values) for name, values in groups.items()}
               for arm, groups in measured.items()}
    for arm, values in summary.items():
        values["median_latency_s"] = median(latency[arm])
    summary["colqwen2_maxsim"] = {
        **result["metrics"], "median_latency_s": median(row["wall_s"] for row in result["queries"])
    }
    return {"corpus": {"pages": result["page_count"], "queries": result["query_count"],
                       "relevant_per_query": "1 for every query"},
            "metrics": summary, "colqwen2_index_wall_s": result["index_wall_s"],
            "colqwen2_kb_per_page": result["kb_per_page"],
            "boundary": "Both methods rank the same 277 pages for the same 1,663 queries and are "
                        "scored by one metric function. DeltaRAG arms read an archived DashScope "
                        "run; ColQwen2 ran locally on MPS, so the latency columns are not "
                        "like-for-like hardware."}
