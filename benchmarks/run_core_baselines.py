"""Reproduce the built-in DeltaRAG Core lexical baselines.

uv run --with llama-index-retrievers-bm25==0.9.0 --with haystack-ai==3.5.0 \
    python benchmarks/run_core_baselines.py
"""

from __future__ import annotations

import json
from importlib.metadata import version
from statistics import fmean

from haystack import Document
from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
from haystack.document_stores.in_memory import InMemoryDocumentStore
from llama_index.core.schema import TextNode
from llama_index.retrievers.bm25 import BM25Retriever

from deltarag.engine.benchmark_core import CORE_DOCS, CORE_QUERIES
from deltarag.engine.benchmark_metrics import dataset_fingerprint, ndcg_at_k


def main() -> None:
    haystack_store = InMemoryDocumentStore()
    haystack_store.write_documents([
        Document(id=doc["external_id"], content=doc["content"]) for doc in CORE_DOCS
    ])
    haystack = InMemoryBM25Retriever(document_store=haystack_store, top_k=10)

    llama = BM25Retriever.from_defaults(
        nodes=[TextNode(id_=doc["external_id"], text=doc["content"]) for doc in CORE_DOCS],
        similarity_top_k=10,
    )
    runs = []
    for case in CORE_QUERIES:
        haystack_rank = [doc.id for doc in haystack.run(query=case["query"])["documents"]]
        llama_rank = [hit.node.node_id for hit in llama.retrieve(case["query"])]
        runs.append({
            "query": case["query"],
            "qrels": case["qrels"],
            "haystack": haystack_rank,
            "llamaindex": llama_rank,
        })
    print(json.dumps({
        "dataset": "deltarag_core",
        "fingerprint": dataset_fingerprint(CORE_DOCS, CORE_QUERIES),
        "versions": {
            "haystack": version("haystack-ai"),
            "llamaindex": version("llama-index-retrievers-bm25"),
        },
        "ndcg@10": {
            name: round(fmean(ndcg_at_k(row[name], row["qrels"], 10) for row in runs), 4)
            for name in ("haystack", "llamaindex")
        },
        "rankings": runs,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
