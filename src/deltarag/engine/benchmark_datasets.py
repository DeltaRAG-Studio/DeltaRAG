"""Built-in benchmark suites and official BEIR dataset loading."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from deltarag.engine.benchmark_core import CORE_DOCS, CORE_QUERIES

CORE_FINGERPRINT = "1f131043c0f0fa448c14e71b2c8201e58319d7249b51156165b8b163fa43bf9c"
CORE_BASELINES = [
    {
        "system": "LlamaIndex · BM25",
        "metric": "ndcg@10",
        "value": 1.0,
        "source": "DeltaRAG Core · llama-index-retrievers-bm25 0.9.0",
        "url": "https://developers.llamaindex.ai/python/framework/integrations/retrievers/bm25_retriever/",
    },
    {
        "system": "Haystack · InMemoryBM25",
        "metric": "ndcg@10",
        "value": 0.9385,
        "source": "DeltaRAG Core · haystack-ai 3.5.0",
        "url": "https://docs.haystack.deepset.ai/docs/inmemorybm25retriever",
    },
]
_BEIR_FILES = ("corpus.jsonl", "queries.jsonl", "qrels/test.tsv")
_BEIR_DIGESTS = {
    "beir_scifact": (
        "dec31c8182f3d744c7d2c09423756fd1d17cbef75808db13ba01cc0aab4d1ac6",
        "8ff84a7c903f722981cd8d595c022660140c51867b27608a6d4910db86080313",
        "0864bb985e0ca2367ba217977e72004d549054b2b06666ed9d4825ac7c21284c",
    ),
    "beir_nfcorpus": (
        "10cc83ef1826b1425e6a87090b5140b39b27755d5a27e48215a88611c899991f",
        "d024e6621b84925d485ae473d316a0c3af31c62c8068a59fb29d22f7613aef2a",
        "f8fba6ef3d4dd9c3a242a8ba4ae38276fc3622fce7dcbae764766d564542fd2a",
    ),
    "beir_fiqa": (
        "ff593e4df9933955dc3af83be0c3fa28ac7465f627e08c2e53593e734d506517",
        "eede1e61d4a0188940239b53ebc2da91f577a6a34679c812d1eb9090c29877bc",
        "6adc2a640dcdd22bb8b3858f89107adef2a7c3db20a63550dfa7a0f71e379e44",
    ),
}

BENCH_DATASETS_DIR = Path(os.environ.get("DELTARAG_SAMPLE_DATASETS_DIR") or (Path(__file__).resolve().parents[3] / "benchmarks" / "datasets"))

# BEIR paper, Table 2, nDCG@10 on the official test splits.
_BEIR_SCORES = {
    "beir_scifact": (0.665, 0.318, 0.671, 0.688),
    "beir_nfcorpus": (0.325, 0.189, 0.305, 0.350),
    "beir_fiqa": (0.236, 0.112, 0.317, 0.347),
}
PUBLISHED_BASELINES = {
    dataset: [
        {
            "system": system,
            "metric": "ndcg@10",
            "value": value,
            "source": "Thakur et al., BEIR, Table 2",
            "url": "https://arxiv.org/pdf/2104.08663#page=7",
        }
        for system, value in zip(("BM25", "DPR", "ColBERT", "BM25 + Cross-Encoder"), values, strict=True)
    ]
    for dataset, values in _BEIR_SCORES.items()
}
BEIR_TEST_SIZES = {
    "beir_scifact": (5183, 300),
    "beir_nfcorpus": (3633, 323),
    "beir_fiqa": (57638, 648),
}


_BEIR_UPSTREAM = {
    "beir_scifact": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
    "beir_nfcorpus": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip",
    "beir_fiqa": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/fiqa.zip",
}


def _beir_setup(dataset_id: str, directory_name: str) -> tuple[str, str]:
    url = _BEIR_UPSTREAM[dataset_id]
    place = f"benchmarks/datasets/{directory_name}"
    files = "corpus.jsonl, queries.jsonl, qrels/test.tsv"
    command = "`python benchmarks/download_benchmarks.py`"
    english = (
        f"Official archive: {url}. Extract it to {place} ({files}) or run {command}. "
        "The overview sample pack is not a substitute."
    )
    chinese = f"官方压缩包：{url}。解压到 {place}（{files}），或运行 {command}。不要用概览示例包代替全量语料。"
    return english, chinese


BEIR_DATASETS: dict[str, dict[str, str]] = {
    "beir_scifact": {
        "dir": "scifact",
        "label": "BEIR SciFact",
        "label_zh": "BEIR SciFact · 科学事实检索",
        "description": "PubMed abstracts with expert-verified claims and hard negatives.",
        "description_zh": "PubMed 摘要与专家核验的科学论断，含高度相似的干扰文献。",
    },
    "beir_nfcorpus": {
        "dir": "nfcorpus",
        "label": "BEIR NFCorpus",
        "label_zh": "BEIR NFCorpus · 医学文献检索",
        "description": "Nutrition/medical documents with graded 0/1/2 relevance.",
        "description_zh": "营养与医学文献，0/1/2 分级相关性标注。",
    },
    "beir_fiqa": {
        "dir": "fiqa",
        "label": "BEIR FiQA-2018",
        "label_zh": "BEIR FiQA-2018 · 金融问答检索",
        "description": "Financial StackExchange answers with official relevance judgments.",
        "description_zh": "金融问答社区语料与官方相关性标注。",
    },
}

def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read_qrels(path: Path) -> dict[str, dict[str, int]]:
    qrels: dict[str, dict[str, int]] = {}
    with path.open("r", encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        try:
            q_idx = header.index("query-id")
            d_idx = header.index("corpus-id")
            s_idx = header.index("score")
        except ValueError:  # header-less file
            handle.seek(0)
            q_idx, d_idx, s_idx = 0, 1, 2
        for line in handle:
            parts = line.rstrip("\n").split("\t")
            if len(parts) <= max(q_idx, d_idx, s_idx):
                continue
            qid, did, score = parts[q_idx], parts[d_idx], parts[s_idx]
            try:
                qrels.setdefault(qid, {})[did] = int(float(score))
            except ValueError:
                continue
    return qrels


def list_datasets() -> list[dict[str, Any]]:
    datasets: list[dict[str, Any]] = [
        {
            "id": "deltarag_core",
            "label": "DeltaRAG Core",
            "label_zh": "DeltaRAG 内置样例",
            "description": (
                "Ten hand-written documents and twelve queries covering product, ops, finance "
                "and security. Full runs compare with LlamaIndex and Haystack lexical baselines."
            ),
            "description_zh": (
                "十篇自建文档与十二条查询，覆盖产品、运维、财务与安全。"
                "全量运行可以与 LlamaIndex 和 Haystack 的词法检索对比。"
            ),
            "documents": len(CORE_DOCS),
            "queries": len(CORE_QUERIES),
            "available": True,
            "comparable": True,
            "source": "DeltaRAG",
            "baselines": CORE_BASELINES,
        }
    ]
    for dataset_id, meta in BEIR_DATASETS.items():
        directory = BENCH_DATASETS_DIR / meta["dir"]
        available = all((directory / part).is_file() for part in _BEIR_FILES)
        docs = queries = 0
        description, description_zh = meta["description"], meta["description_zh"]
        if available:
            docs, queries = BEIR_TEST_SIZES[dataset_id]
        else:
            setup_en, setup_zh = _beir_setup(dataset_id, meta["dir"])
            description = f"{description} {setup_en}"
            description_zh = f"{description_zh} {setup_zh}"
        datasets.append(
            {
                "id": dataset_id,
                "label": meta["label"],
                "label_zh": meta["label_zh"],
                "description": description,
                "description_zh": description_zh,
                "documents": docs,
                "queries": queries,
                "available": available,
                "comparable": available,
                "source": "BEIR (Thakur et al., 2021)",
                "source_url": _BEIR_UPSTREAM[dataset_id],
                "baselines": PUBLISHED_BASELINES.get(dataset_id, []),
            }
        )
    return datasets


def load_dataset(
    dataset: str, mode: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if dataset == "deltarag_core":
        return list(CORE_DOCS), list(CORE_QUERIES)
    meta = BEIR_DATASETS.get(dataset)
    if meta is None:
        raise ValueError(f"Unknown dataset '{dataset}'.")
    directory = BENCH_DATASETS_DIR / meta["dir"]
    if not (directory / "corpus.jsonl").exists():
        setup_en, _setup_zh = _beir_setup(dataset, meta["dir"])
        raise ValueError(f"Dataset '{dataset}' is not available locally. {setup_en}")
    if mode == "full":
        for filename, expected in zip(_BEIR_FILES, _BEIR_DIGESTS[dataset], strict=True):
            with (directory / filename).open("rb") as source:
                actual = hashlib.file_digest(source, "sha256").hexdigest()
            if actual != expected:
                raise ValueError(f"{filename} differs from the official {dataset} test data.")
    corpus = _read_jsonl(directory / "corpus.jsonl")
    queries = _read_jsonl(directory / "queries.jsonl")
    qrels_path = directory / "qrels" / "test.tsv"
    if not qrels_path.exists():
        raise ValueError(f"Dataset '{dataset}' has no qrels/test.tsv.")
    qrels = _read_qrels(qrels_path)

    by_id = {str(row["_id"]): row for row in corpus}
    query_rows = [q for q in queries if str(q["_id"]) in qrels]
    if not query_rows:
        raise ValueError("The dataset has no judged test queries.")
    if mode == "full":
        if (len(by_id), len(query_rows)) != BEIR_TEST_SIZES[dataset]:
            raise ValueError("The corpus or test split does not match the published BEIR dataset.")
        docs = [
            {
                "external_id": str(row["_id"]),
                "title": str(row.get("title") or row["_id"]),
                "content": f"# {row.get('title') or row['_id']}\n\n{row.get('text') or ''}",
            }
            for row in corpus
        ]
        return docs, [
            {
                "query": str(q.get("text") or ""),
                "qrels": qrels[str(q["_id"])],
            }
            for q in query_rows
        ]

    # Sample mode: keep every relevant document, then fill with vocabulary neighbours
    # so lexical and dense channels both have realistic distractors.
    limit_docs = 120
    limit_queries = 30
    chosen_queries = []
    wanted_set: dict[str, None] = {}
    for q in query_rows:
        relevant = {
            doc_id: None for doc_id, rel in qrels[str(q["_id"])].items()
            if rel > 0 and doc_id in by_id
        }
        if not relevant or len(wanted_set.keys() | relevant.keys()) > limit_docs:
            continue
        wanted_set.update(relevant)
        chosen_queries.append(q)
        if len(chosen_queries) == limit_queries:
            break
    if not chosen_queries:
        raise ValueError("No judged query fits in the sample document budget.")
    wanted = list(wanted_set)
    for q in chosen_queries:
        terms = set(str(q.get("text") or "").lower().split())
        scored: list[tuple[int, str]] = []
        for doc_id, row in by_id.items():
            if doc_id in wanted:
                continue
            text = f"{row.get('title') or ''} {row.get('text') or ''}".lower()
            overlap = sum(1 for term in terms if term and term in text)
            scored.append((overlap, doc_id))
        scored.sort(reverse=True)
        for _overlap, doc_id in scored[: limit_docs // len(chosen_queries) + 2]:
            if doc_id not in wanted:
                wanted.append(doc_id)
            if len(wanted) >= limit_docs:
                break
        if len(wanted) >= limit_docs:
            break
    docs = [
        {
            "external_id": doc_id,
            "title": str(by_id[doc_id].get("title") or doc_id),
            "content": (
                f"# {by_id[doc_id].get('title') or doc_id}\n\n"
                f"{by_id[doc_id].get('text') or ''}"
            ),
        }
        for doc_id in wanted[:limit_docs]
    ]
    kept = {doc["external_id"] for doc in docs}
    trimmed: list[dict[str, Any]] = []
    for q in chosen_queries:
        judged = {
            doc_id: rel for doc_id, rel in qrels[str(q["_id"])].items() if doc_id in kept
        }
        if judged:
            trimmed.append({"query": str(q.get("text") or ""), "qrels": judged})
    return docs, trimmed
