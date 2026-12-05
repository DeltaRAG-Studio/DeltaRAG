"""Same-budget single-hop vs two-hop HotpotQA supporting-fact evaluation.

The script reads a local HotpotQA JSON file (official distractor examples or a
compatible export). It does not download data and it does not call a generative
model unless the caller passes an answer function.

Official records look like::

    {"question": "...", "answer": "...",
     "supporting_facts": [["Title", 0]],
     "context": [["Title", ["sentence 0", "sentence 1"]]]}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget
from deltarag.models import SearchHit


@dataclass(frozen=True)
class SupportFact:
    title: str
    sentence: str


@dataclass
class HotpotExample:
    question_id: str
    question: str
    answer: str
    facts: list[SupportFact]
    documents: dict[str, str]


@dataclass
class RetrievalScore:
    all_supporting_recall: float
    sentence_recall: float
    sentence_precision: float
    sentence_f1: float
    doc_recall: float
    doc_precision: float
    doc_f1: float
    matched_facts: int
    gold_facts: int


@dataclass
class RunSummary:
    mode: str
    scores: RetrievalScore
    latency_ms: list[float] = field(default_factory=list)
    retrieval_calls: int = 0
    embed_calls: int = 0
    rerank_calls: int = 0
    llm_calls: int = 0
    answer_em: float | None = None
    answer_f1: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "all_supporting_facts_recall": round(self.scores.all_supporting_recall, 4),
            "sentence_recall": round(self.scores.sentence_recall, 4),
            "sentence_precision": round(self.scores.sentence_precision, 4),
            "sentence_f1": round(self.scores.sentence_f1, 4),
            "doc_recall": round(self.scores.doc_recall, 4),
            "doc_precision": round(self.scores.doc_precision, 4),
            "doc_f1": round(self.scores.doc_f1, 4),
            "p50_ms": _percentile(self.latency_ms, 50),
            "p95_ms": _percentile(self.latency_ms, 95),
            "retrieval_calls": self.retrieval_calls,
            "embed_calls": self.embed_calls,
            "rerank_calls": self.rerank_calls,
            "llm_calls": self.llm_calls,
            "answer_em": self.answer_em,
            "answer_f1": self.answer_f1,
        }


def load_hotpot_examples(path: Path) -> list[HotpotExample]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "cases" in payload and "documents" in payload:
        return _parse_studio(payload)
    if isinstance(payload, dict) and "rows" in payload:
        rows = [entry["row"] for entry in payload["rows"]]
    else:
        rows = payload.get("examples", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise TypeError("HotpotQA file must be a list, an object with 'examples', or a studio export")
    examples: list[HotpotExample] = []
    for index, row in enumerate(rows):
        examples.append(_parse_example(row, index))
    return examples


def score_support(hits: list[SearchHit], facts: list[SupportFact]) -> RetrievalScore:
    """Sentence metrics match a gold sentence when the same title's retrieved text contains it.

    Document metrics are ordinary set precision/recall over supporting titles.
    All-supporting recall is 1 only when every gold sentence is matched together.
    """
    gold_docs = {_norm(fact.title) for fact in facts if fact.title}
    gold_facts = {(_norm(fact.title), _norm(fact.sentence)) for fact in facts if fact.sentence}
    predicted_docs = {_norm(hit.chunk.doc_title or hit.chunk.external_id) for hit in hits}
    predicted_docs.discard("")
    matched: set[tuple[str, str]] = set()
    predicted_sentences: set[tuple[str, str]] = set()
    for hit in hits:
        title = _norm(hit.chunk.doc_title or hit.chunk.external_id)
        for line in _predicted_sentences(hit.chunk.text_content):
            predicted_sentences.add((title, line))
        for fact in gold_facts:
            if fact[0] == title and _contains(hit.chunk.text_content, fact[1]):
                matched.add(fact)
    sentence = _set_prf(matched, predicted_sentences, gold_facts)
    document = _set_prf(predicted_docs & gold_docs, predicted_docs, gold_docs)
    if gold_facts:
        complete = 1.0 if matched == gold_facts else 0.0
    else:
        complete = 1.0 if gold_docs and gold_docs <= predicted_docs else 0.0
    return RetrievalScore(
        all_supporting_recall=complete,
        sentence_recall=sentence[0],
        sentence_precision=sentence[1],
        sentence_f1=sentence[2],
        doc_recall=document[0],
        doc_precision=document[1],
        doc_f1=document[2],
        matched_facts=len(matched),
        gold_facts=len(gold_facts),
    )


def aggregate_scores(rows: list[RetrievalScore]) -> RetrievalScore:
    if not rows:
        return RetrievalScore(0, 0, 0, 0, 0, 0, 0, 0, 0)

    def _mean(name: str) -> float:
        return sum(getattr(row, name) for row in rows) / len(rows)

    return RetrievalScore(
        all_supporting_recall=_mean("all_supporting_recall"),
        sentence_recall=_mean("sentence_recall"),
        sentence_precision=_mean("sentence_precision"),
        sentence_f1=_mean("sentence_f1"),
        doc_recall=_mean("doc_recall"),
        doc_precision=_mean("doc_precision"),
        doc_f1=_mean("doc_f1"),
        matched_facts=sum(row.matched_facts for row in rows),
        gold_facts=sum(row.gold_facts for row in rows),
    )


def answer_em_f1(prediction: str, gold: str) -> tuple[float, float]:
    pred = _norm(prediction)
    truth = _norm(gold)
    em = 1.0 if pred == truth and truth else 0.0
    pred_tokens = pred.split()
    gold_tokens = truth.split()
    if not pred_tokens or not gold_tokens:
        return em, em
    common = 0
    pool = gold_tokens.copy()
    for token in pred_tokens:
        if token in pool:
            common += 1
            pool.remove(token)
    precision = common / len(pred_tokens)
    recall = common / len(gold_tokens)
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return em, f1


async def compare_retrievers(
    examples: list[HotpotExample],
    search_one,
    search_two,
    *,
    answer_fn: Callable[[str, list[SearchHit]], Awaitable[str]] | None = None,
) -> tuple[RunSummary, RunSummary]:
    single_rows: list[RetrievalScore] = []
    two_rows: list[RetrievalScore] = []
    single = RunSummary("single_hop", RetrievalScore(0, 0, 0, 0, 0, 0, 0, 0, 0))
    two = RunSummary("two_hop", RetrievalScore(0, 0, 0, 0, 0, 0, 0, 0, 0))
    single_answers: list[tuple[float, float]] = []
    two_answers: list[tuple[float, float]] = []
    for example in examples:
        one_hits, one_ms, one_stats = await search_one(example)
        two_hits, two_ms, two_stats = await search_two(example)
        single_rows.append(score_support(one_hits, example.facts))
        two_rows.append(score_support(two_hits, example.facts))
        single.latency_ms.append(one_ms)
        two.latency_ms.append(two_ms)
        single.retrieval_calls += one_stats.get("retrieval_calls", 1)
        single.embed_calls += one_stats.get("embed_calls", 1)
        single.rerank_calls += one_stats.get("rerank_calls", 0)
        single.llm_calls += one_stats.get("llm_calls", 0)
        two.retrieval_calls += two_stats.get("retrieval_calls", 0)
        two.embed_calls += two_stats.get("embed_calls", 0)
        two.rerank_calls += two_stats.get("rerank_calls", 0)
        two.llm_calls += two_stats.get("llm_calls", 0)
        if answer_fn is not None and example.answer:
            single_answers.append(answer_em_f1(await answer_fn(example.question, one_hits), example.answer))
            two_answers.append(answer_em_f1(await answer_fn(example.question, two_hits), example.answer))
    single.scores = aggregate_scores(single_rows)
    two.scores = aggregate_scores(two_rows)
    if single_answers:
        single.answer_em = sum(item[0] for item in single_answers) / len(single_answers)
        single.answer_f1 = sum(item[1] for item in single_answers) / len(single_answers)
        two.answer_em = sum(item[0] for item in two_answers) / len(two_answers)
        two.answer_f1 = sum(item[1] for item in two_answers) / len(two_answers)
    return single, two


def build_markdown(title: str, sentences: list[str]) -> str:
    body = "\n\n".join(sentence.strip() for sentence in sentences if sentence.strip())
    return f"# {title}\n\n{body}\n"


def _parse_studio(payload: dict[str, Any]) -> list[HotpotExample]:
    """Studio export keeps supporting titles. Sentence ids are absent, so facts have empty sentences."""
    by_title = {str(doc.get("title") or ""): str(doc.get("text") or "") for doc in payload["documents"]}
    examples: list[HotpotExample] = []
    for index, case in enumerate(payload["cases"]):
        titles = [str(title) for title in case.get("expected_sources") or []]
        examples.append(
            HotpotExample(
                question_id=str(case.get("question_id") or index),
                question=str(case.get("query") or case.get("question") or ""),
                answer=str(case.get("answer") or ""),
                facts=[SupportFact(title, "") for title in titles],
                documents={title: by_title.get(title, "") for title in titles} | by_title,
            )
        )
    return examples


def _parse_example(row: dict[str, Any], index: int) -> HotpotExample:
    context = row.get("context") or []
    documents: dict[str, list[str]] = {}
    if isinstance(context, dict):
        titles = context.get("title") or []
        sentences = context.get("sentences") or []
        pairs = zip(titles, sentences, strict=False)
    else:
        pairs = context
    for item in pairs:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            title = str(item[0])
            sent_list = [str(sentence) for sentence in item[1]]
            documents[title] = sent_list
    facts: list[SupportFact] = []
    raw_facts = row.get("supporting_facts") or []
    if isinstance(raw_facts, dict):
        for title, sent_id in zip(raw_facts.get("title") or [], raw_facts.get("sent_id") or [], strict=False):
            sentence = _sentence_at(documents, str(title), int(sent_id))
            facts.append(SupportFact(str(title), sentence))
    else:
        for fact in raw_facts:
            if isinstance(fact, dict):
                title = str(fact.get("title") or "")
                sentence = str(fact.get("sentence") or "")
                if not sentence and "sent_id" in fact:
                    sentence = _sentence_at(documents, title, int(fact["sent_id"]))
                facts.append(SupportFact(title, sentence))
            elif isinstance(fact, (list, tuple)) and fact:
                title = str(fact[0])
                sentence = ""
                if len(fact) > 1 and isinstance(fact[1], int):
                    sentence = _sentence_at(documents, title, fact[1])
                elif len(fact) > 1:
                    sentence = str(fact[1])
                facts.append(SupportFact(title, sentence))
    rendered = {title: "\n".join(sentences) for title, sentences in documents.items()}
    return HotpotExample(
        question_id=str(row.get("id") or row.get("question_id") or index),
        question=str(row.get("question") or row.get("query") or ""),
        answer=str(row.get("answer") or ""),
        facts=facts,
        documents=rendered,
    )


def _sentence_at(documents: dict[str, list[str]], title: str, sent_id: int) -> str:
    sentences = documents.get(title) or []
    if 0 <= sent_id < len(sentences):
        return sentences[sent_id]
    return ""


def _predicted_sentences(text: str) -> list[str]:
    return [_norm(line) for line in text.splitlines() if _norm(line)]


def _contains(text: str, sentence: str) -> bool:
    return _norm(sentence) in _norm(text)


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _set_prf(matched: set, predicted: set, gold: set) -> tuple[float, float, float]:
    """Precision counts a predicted item when it contains, or is contained by, a gold item."""
    recall = len(matched & gold) / len(gold) if gold else 0.0
    if not predicted:
        return recall, 0.0, 0.0
    useful = 0
    for item in predicted:
        if item in gold or any(_same_support(item, fact) for fact in gold):
            useful += 1
    precision = useful / len(predicted)
    if precision + recall == 0:
        return recall, precision, 0.0
    return recall, precision, 2 * precision * recall / (precision + recall)


def _same_support(predicted: object, gold: object) -> bool:
    if isinstance(predicted, tuple) and isinstance(gold, tuple) and predicted and gold:
        return predicted[0] == gold[0] and (
            _contains(str(predicted[1]), str(gold[1])) or _contains(str(gold[1]), str(predicted[1]))
        )
    return predicted == gold


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    weight = rank - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight, 2)


def _print_summary(summary: RunSummary) -> None:
    payload = summary.as_dict()
    print(f"[{payload['mode']}]")
    for key, value in payload.items():
        if key == "mode":
            continue
        print(f"  {key}: {value}")


async def _run(path: Path, limit: int, budget: HopBudget) -> None:
    from deltarag.config import DeltaRAGConfig
    from deltarag.engine.service import DeltaRAGService

    examples = load_hotpot_examples(path)[:limit]
    if not examples:
        raise SystemExit("No HotpotQA examples in the file.")
    work = Path(tempfile.mkdtemp(prefix="deltarag-hotpot-"))
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(work / "hotpot_eval.db")
    cfg.storage.cas_dir = str(work / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        await service.ensure_collection("hotpot", description="HotpotQA distractor slice")
        for example in examples:
            for title, text in example.documents.items():
                await service.upsert_text(
                    collection_name="hotpot",
                    external_id=f"hotpot/{example.question_id}/{title}",
                    title=title,
                    text_content=f"# {title}\n\n{text}\n",
                )

        frozen_at = datetime.now(UTC)

        async def search_one(example: HotpotExample):
            started = asyncio.get_running_loop().time()
            response = await service.search(
                collection_name="hotpot",
                query=example.question,
                latency_mode="fast",
                top_k=budget.total_top_k,
                frozen_now=frozen_at,
                structural_hop=False,
            )
            elapsed = (asyncio.get_running_loop().time() - started) * 1000.0
            return response.hits, elapsed, {"retrieval_calls": 1, "embed_calls": 1, "rerank_calls": 0, "llm_calls": 0}

        retriever = BudgetedTwoHopRetriever(service.search, latency_mode="fast", rerank_enabled=False)

        async def search_two(example: HotpotExample):
            result = await retriever.retrieve(
                collections=["hotpot"],
                query=example.question,
                budget=budget,
                frozen_now=frozen_at,
            )
            return (
                result.hits,
                result.stats.total_ms,
                {
                    "retrieval_calls": result.stats.retrieval_calls,
                    "embed_calls": result.stats.embed_calls,
                    "rerank_calls": result.stats.rerank_calls,
                    "llm_calls": result.stats.llm_calls,
                },
            )

        single, two = await compare_retrievers(examples, search_one, search_two)
    finally:
        await service.stop()
    print(f"examples: {len(examples)}")
    has_sentences = any(fact.sentence for example in examples for fact in example.facts)
    if has_sentences:
        print("sentence supporting facts: present")
    else:
        print("sentence supporting facts: absent in this export; all-supporting recall uses titles")
    print(
        "answer EM/F1 skipped: no answer model was configured. "
        "Pass an answer function to compare_retrievers when a QA model is available."
    )
    _print_summary(single)
    _print_summary(two)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare single-hop and two-hop HotpotQA retrieval")
    parser.add_argument("--data", type=Path, required=True, help="Local HotpotQA JSON (distractor dev slice)")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--hop1-top-k", type=int, default=4)
    parser.add_argument("--hop2-top-k", type=int, default=4)
    parser.add_argument("--max-bridges", type=int, default=2)
    parser.add_argument("--total-top-k", type=int, default=6)
    args = parser.parse_args()
    if not args.data.is_file():
        raise SystemExit(f"HotpotQA file not found: {args.data}")
    budget = HopBudget(args.hop1_top_k, args.hop2_top_k, args.max_bridges, args.total_top_k)
    asyncio.run(_run(args.data, args.limit, budget))


if __name__ == "__main__":
    main()
