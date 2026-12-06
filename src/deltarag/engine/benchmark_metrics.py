"""Document-level retrieval metrics using the BEIR/trec_eval gain convention."""

import math


def dcg_at_k(relevances: list[float], k: int) -> float:
    return sum(max(rel, 0.0) / math.log2(idx + 2.0) for idx, rel in enumerate(relevances[:k]))


def ndcg_at_k(ranked: list[str], qrels: dict[str, int], k: int) -> float:
    actual = [float(qrels.get(doc_id, 0)) for doc_id in ranked[:k]]
    ideal = sorted((float(v) for v in qrels.values() if v > 0), reverse=True)[:k]
    idcg = dcg_at_k(ideal, k)
    return dcg_at_k(actual, k) / idcg if idcg > 0 else 0.0


def mrr_at_k(ranked: list[str], qrels: dict[str, int], k: int) -> float:
    for idx, doc_id in enumerate(ranked[:k], start=1):
        if qrels.get(doc_id, 0) > 0:
            return 1.0 / idx
    return 0.0


def recall_at_k(ranked: list[str], qrels: dict[str, int], k: int) -> float:
    positives = {doc_id for doc_id, rel in qrels.items() if rel > 0}
    if not positives:
        return 0.0
    return sum(1 for doc_id in ranked[:k] if doc_id in positives) / len(positives)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def dataset_fingerprint(documents: list[dict], queries: list[dict]) -> str:
    import hashlib
    import json

    payload = json.dumps([documents, queries], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
