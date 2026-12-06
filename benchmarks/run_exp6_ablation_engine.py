"""Exp 6 Sub-Experiment A: Incremental Engine Core Component Ablations (0 external API).

1. w/o FastCDC ablation:
   - FastCDC (`fastcdc_split_cjk_safe`) vs fixed-window (`fixed_900`), sliding-window
     (`sliding_900_150`), and token sliding-window (`token_sliding_200_32`) on:
     (a) 5 frozen real multi-version public PDFs (NIST FIPS 203/204/205, arXiv RAG Survey, ColPali),
         evaluated both as full-document text streams and inside DeltaRAG's AST+fallback parser;
     (b) controlled Head / Middle / Tail edit matrix (insert / delete / micro-edit) on English
         (FIPS 203) and CJK technical text;
     (c) retrieval quality check on BEIR SciFact (300 queries) and NIST FIPS 203 (20 queries).

2. w/o CSR ablation:
   - Real `DeltaDiffEngine._two_stage_evolution_align` (chunked int32 CSR + batched BLAS cosine
     + connected-component Dummy-Slack Hungarian) vs:
     - `csr_full_hungarian` (CSR + BLAS cosine, full dense Hungarian without component split),
     - `naive_pairwise_full` (naive Python O(NM) pairwise containment & cosine + full dense Hungarian)
     on:
     (a) all 5 real multi-version public PDF revisions;
     (b) controlled scale gradient N = 100 / 500 / 1,000 / 2,000 / 4,000 chunks.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import platform
import random
import re
import resource
import sys
import time
import tracemalloc
from collections import Counter, defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from statistics import mean, median
from typing import Any
from unittest.mock import patch

import numpy as np
import pymupdf
from scipy.optimize import linear_sum_assignment

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "benchmarks") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks"))

from run_historical_toc import QUESTIONS as FIPS203_QUESTIONS
from run_historical_toc import matches_section, outline_labels
from summarize_full_retrieval import bootstrap_differences

from deltarag.config import ParserConfig
from deltarag.engine.benchmark_metrics import mrr_at_k, ndcg_at_k, recall_at_k
from deltarag.engine.diff_engine import (
    CONTAINMENT_THRESHOLD,
    HUNGARIAN_MATCH_THRESHOLD,
    SPLIT_MERGE_COVERAGE_THRESHOLD,
    SPLIT_MERGE_MAX_SIBLING_JACCARD,
    DeltaDiffEngine,
    _asymmetric_containment,
    _cosine,
    _jaccard,
    _tokens,
)
from deltarag.engine.hasher import (
    compute_text_exact_hash,
    fastcdc_split_cjk_safe,
    normalize_text,
)
from deltarag.models import ChunkRecord, ParsedUnit
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.providers.base import ModalInput
from deltarag.providers.mock import MockMultimodalEmbedder
from deltarag.storage.sqlite import _bm25_score_rows

SENT_END_CHARS = frozenset("。！？；.!?\n")
WORD_RE = re.compile(r"\S+")

REAL_PDF_PAIRS = (
    (
        "fips203",
        "NIST FIPS 203 (Draft -> Final)",
        Path("benchmarks/datasets/stage0/fips203-draft.pdf"),
        Path("benchmarks/datasets/stage0/fips203-final.pdf"),
    ),
    (
        "fips204",
        "NIST FIPS 204 (Draft -> Final)",
        Path("benchmarks/datasets/stage0/fips204-draft.pdf"),
        Path("benchmarks/datasets/stage0/fips204-final.pdf"),
    ),
    (
        "fips205",
        "NIST FIPS 205 (Draft -> Final)",
        Path("benchmarks/datasets/stage0/fips205-draft.pdf"),
        Path("benchmarks/datasets/stage0/fips205-final.pdf"),
    ),
    (
        "arxiv_rag_survey",
        "arXiv RAG Survey (v1 -> v2)",
        Path("benchmarks/datasets/livingdocbench/2312.10997v1.pdf"),
        Path("benchmarks/datasets/livingdocbench/2312.10997v2.pdf"),
    ),
    (
        "arxiv_colpali",
        "arXiv ColPali (v1 -> v2)",
        Path("benchmarks/datasets/livingdocbench/2407.01449v1.pdf"),
        Path("benchmarks/datasets/livingdocbench/2407.01449v2.pdf"),
    ),
)


# ---------------------------------------------------------------------------
# Chunking baselines for w/o FastCDC ablation
# ---------------------------------------------------------------------------


def fixed_char_split(text: str, *, chunk_chars: int = 900, overlap_chars: int = 0) -> list[str]:
    norm = normalize_text(text)
    if not norm:
        return []
    if len(norm) <= chunk_chars:
        return [norm]
    step = max(1, chunk_chars - overlap_chars)
    out: list[str] = []
    start = 0
    n = len(norm)
    while start < n:
        end = min(n, start + chunk_chars)
        piece = norm[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        start += step
    return out


def fixed_token_sliding_split(
    text: str, *, chunk_tokens: int = 160, overlap_tokens: int = 24
) -> list[str]:
    norm = normalize_text(text)
    if not norm:
        return []
    # Tokenize keeping whitespace-separated tokens for English and char blocks for CJK
    tokens = re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+|[^\s\w\u4e00-\u9fff]+", norm)
    if len(tokens) <= chunk_tokens:
        return [norm]
    step = max(1, chunk_tokens - overlap_tokens)
    out: list[str] = []
    for start in range(0, len(tokens), step):
        seg = tokens[start : start + chunk_tokens]
        if not seg:
            break
        piece = " ".join(seg).strip()
        if piece:
            out.append(piece)
        if start + chunk_tokens >= len(tokens):
            break
    return out


def chunk_with_strategy(
    text: str,
    strategy: str,
    *,
    min_chars: int = 400,
    avg_chars: int = 900,
    max_chars: int = 1600,
) -> list[str]:
    if strategy == "fastcdc":
        return fastcdc_split_cjk_safe(
            text, min_chars=min_chars, avg_chars=avg_chars, max_chars=max_chars
        )
    if strategy == "fixed_900":
        return fixed_char_split(text, chunk_chars=avg_chars, overlap_chars=0)
    if strategy == "sliding_900_150":
        return fixed_char_split(text, chunk_chars=avg_chars, overlap_chars=max(50, avg_chars // 6))
    if strategy == "token_sliding":
        tok_sz = max(40, int(avg_chars / 5.5))
        tok_ov = max(8, tok_sz // 6)
        return fixed_token_sliding_split(text, chunk_tokens=tok_sz, overlap_tokens=tok_ov)
    raise ValueError(f"Unknown strategy: {strategy}")


def extract_pdf_full_text(pdf_path: Path) -> str:
    parts: list[str] = []
    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            txt = page.get_text("text")
            if txt and txt.strip():
                parts.append(txt.strip())
    return normalize_text("\n\n".join(parts))


def compute_chunk_reuse_stats(chunks_v1: list[str], chunks_v2: list[str]) -> dict[str, Any]:
    h1 = Counter(compute_text_exact_hash(c) for c in chunks_v1)
    h2 = Counter(compute_text_exact_hash(c) for c in chunks_v2)
    reused = sum(min(h1[h], cnt) for h, cnt in h2.items())
    total_v2 = len(chunks_v2)
    new_embeds = total_v2 - reused
    reuse_ratio = reused / total_v2 if total_v2 else 0.0
    write_amp = new_embeds / total_v2 if total_v2 else 0.0
    mid_sentence_cuts = sum(
        1 for c in chunks_v2[:-1] if c and c[-1] not in SENT_END_CHARS
    )
    mid_cut_rate = mid_sentence_cuts / max(1, total_v2 - 1) if total_v2 > 1 else 0.0
    lens_v2 = [len(c) for c in chunks_v2]
    return {
        "chunks_v1": len(chunks_v1),
        "chunks_v2": total_v2,
        "reused_chunks": reused,
        "new_embed_chunks": new_embeds,
        "exact_reuse_ratio": round(reuse_ratio, 6),
        "embed_write_amp_ratio": round(write_amp, 6),
        "avg_chunk_chars": round(mean(lens_v2), 2) if lens_v2 else 0.0,
        "std_chunk_chars": round(float(np.std(lens_v2)), 2) if lens_v2 else 0.0,
        "mid_sentence_cuts": mid_sentence_cuts,
        "mid_sentence_cut_rate": round(mid_cut_rate, 6),
    }


def make_cjk_spec_text(seed: int) -> str:
    rng = random.Random(seed)
    topics = [
        "数据主权与跨境传输合规要求",
        "双时态知识库审计追溯机制",
        "多模态图表切片引用定位规范",
        "异步微批嵌入队列故障恢复策略",
        "向量索引高频删改隔离与重压缩流程",
        "企业多租户行级权限控制与密钥轮换",
    ]
    clauses = []
    for idx in range(1, 241):
        topic = topics[idx % len(topics)]
        val = rng.randint(10, 999)
        code = f"CL-{idx:04d}"
        clauses.append(
            f"第{idx}条（{topic}）：系统在处理编号 {code} 的业务记录时，必须在 {val} 毫秒内完成"
            f"密码学哈希校验、版本快照登记以及热冷分区事务提交。任何未经授权的历史快照篡改"
            f"均须触发审计告警并保留完整事务时间戳，确保现行检索零过期污染与零未来泄漏。"
        )
    return normalize_text("".join(clauses))


def apply_controlled_edit(text: str, position: str, edit_kind: str) -> str:
    n = len(text)
    if position == "head":
        anchor = int(n * 0.05)
    elif position == "middle":
        anchor = int(n * 0.50)
    elif position == "tail":
        anchor = int(n * 0.90)
    else:
        raise ValueError(position)

    # Snap anchor to nearest sentence boundary to represent a realistic editorial revision
    boundary = text.find(". ", anchor)
    if boundary == -1 or boundary - anchor > 400:
        boundary = text.find("。", anchor)
    if boundary != -1 and boundary - anchor <= 400:
        idx = boundary + 1
    else:
        idx = anchor

    if edit_kind == "insert_120":
        insertion = (
            " [Amendment Notice 2026-12: Section compliance threshold updated to 99.95% "
            "with mandatory cryptographic verification audit trail.] "
        )
        return normalize_text(text[:idx] + insertion + text[idx:])
    if edit_kind == "delete_120":
        return normalize_text(text[:idx] + text[min(n, idx + 120) :])
    if edit_kind == "micro_edit":
        # Replace a single short span (changes length by +2 chars, realistic numeric update)
        return normalize_text(text[:idx] + " (rev. 2026) " + text[min(n, idx + 5) :])
    raise ValueError(edit_kind)


def run_fastcdc_retrieval_check(seed: int) -> dict[str, Any]:
    """Verify whether FastCDC chunking preserves or harms retrieval precision vs fixed windows."""
    strategies = ("fastcdc", "fixed_900", "sliding_900_150", "token_sliding")

    # 1. BEIR SciFact (all 300 test queries over 5,183 corpus docs, sub-document chunking)
    scifact_dir = ROOT / "benchmarks/datasets/scifact"
    corpus: dict[str, str] = {}
    with (scifact_dir / "corpus.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            title = (row.get("title") or "").strip()
            body = (row.get("text") or "").strip()
            corpus[str(row["_id"])] = normalize_text(f"{title}. {body}" if title else body)
    queries: dict[str, str] = {}
    with (scifact_dir / "queries.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            queries[str(row["_id"])] = row["text"]
    qrels: dict[str, dict[str, int]] = defaultdict(dict)
    with (scifact_dir / "qrels/test.tsv").open("r", encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            qid, did, rel = line.strip().split("\t")
            rel_i = int(rel)
            if rel_i > 0:
                qrels[qid][did] = rel_i
    eval_qids = sorted(qrels.keys())

    # Use smaller chunk target (avg=450, max=700, min=220) so SciFact abstracts (~1,400 chars)
    # actually exercise multi-chunk boundary splitting!
    scifact_per_strategy: dict[str, dict[str, list[float]]] = {}
    scifact_chunk_stats: dict[str, dict[str, Any]] = {}
    for strat in strategies:
        rows_for_bm25: list[tuple[str, str]] = []
        total_chunks = 0
        split_docs = 0
        for did, text in corpus.items():
            pieces = chunk_with_strategy(
                text, strat, min_chars=220, avg_chars=450, max_chars=700
            )
            if len(pieces) > 1:
                split_docs += 1
            total_chunks += len(pieces)
            for p in pieces:
                rows_for_bm25.append((did, p))
        scifact_chunk_stats[strat] = {
            "total_docs": len(corpus),
            "multi_chunk_docs": split_docs,
            "total_chunks": total_chunks,
            "avg_chunks_per_doc": round(total_chunks / len(corpus), 3),
        }

        # Build inverted index once per strategy for fast exact DeltaRAG BM25 scoring
        tok_docs: list[tuple[str, Counter[str], int]] = []
        df: Counter[str] = Counter()
        total_len = 0
        for did, text in rows_for_bm25:
            toks = re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+", text.lower())
            tf = Counter(toks)
            tok_docs.append((did, tf, len(toks)))
            total_len += len(toks)
            for t in tf:
                df[t] += 1
        n_chunks = len(tok_docs)
        avgdl = total_len / max(1, n_chunks)
        inv: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for idx, (_did, tf, _dl) in enumerate(tok_docs):
            for t, cnt in tf.items():
                inv[t].append((idx, cnt))

        k1 = 1.5
        b = 0.75
        q_metrics: dict[str, list[float]] = {}
        for qid in eval_qids:
            q_toks = set(re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+", queries[qid].lower()))
            chunk_scores: dict[int, float] = defaultdict(float)
            for qt in q_toks:
                postings = inv.get(qt)
                if not postings:
                    continue
                idf = math.log((n_chunks - len(postings) + 0.5) / (len(postings) + 0.5) + 1.0)
                for idx, tf_val in postings:
                    dl = tok_docs[idx][2]
                    chunk_scores[idx] += idf * (
                        (tf_val * (k1 + 1.0)) / (tf_val + k1 * (1.0 - b + b * dl / avgdl))
                    )
            doc_best: dict[str, float] = {}
            for idx, sc in chunk_scores.items():
                did = tok_docs[idx][0]
                if sc > doc_best.get(did, -1.0):
                    doc_best[did] = sc
            ranked_docs = [
                did for did, _ in sorted(doc_best.items(), key=lambda x: x[1], reverse=True)[:10]
            ]
            rel_map = qrels[qid]
            q_metrics[qid] = [
                ndcg_at_k(ranked_docs, rel_map, 10),
                recall_at_k(ranked_docs, rel_map, 10),
                mrr_at_k(ranked_docs, rel_map, 10),
            ]
        scifact_per_strategy[strat] = q_metrics

    # Paired bootstrap CI of FastCDC vs each baseline on SciFact (300 queries)
    arr_by_strat = {
        s: np.array([scifact_per_strategy[s][qid] for qid in eval_qids], dtype=np.float64)
        for s in strategies
    }
    groups = np.arange(len(eval_qids))
    comparisons = {}
    for base in ("fixed_900", "sliding_900_150", "token_sliding"):
        diff = (arr_by_strat["fastcdc"] - arr_by_strat[base])[:, None, :]
        low, high = bootstrap_differences(diff, groups, draws=5_000)
        comparisons[f"fastcdc_vs_{base}"] = {
            m: {
                "diff": round(float(diff[:, 0, i].mean()), 6),
                "ci95": [round(float(low[0, i]), 6), round(float(high[0, i]), 6)],
            }
            for i, m in enumerate(("ndcg_at_10", "recall_at_10", "mrr_at_10"))
        }

    # 2. NIST FIPS 203 (20 real section queries over fips203-final.pdf)
    fips_pdf = ROOT / "benchmarks/datasets/stage0/fips203-final.pdf"
    outline = outline_labels(fips_pdf)
    fips_cases = [(sec, q) for sec, q in FIPS203_QUESTIONS if sec in outline]
    # Build page-tagged text stream by section using outline ranges
    with pymupdf.open(fips_pdf) as doc:
        page_texts = [page.get_text("text") for page in doc]
    sec_texts: list[tuple[str, str]] = []
    for sec, (p_start, p_end) in outline.items():
        combined = normalize_text(
            "\n\n".join(page_texts[p - 1] for p in range(p_start, min(len(page_texts), p_end) + 1))
        )
        if combined:
            sec_texts.append((sec, combined))

    fips_summary: dict[str, dict[str, Any]] = {}
    for strat in strategies:
        rows = []
        for sec, txt in sec_texts:
            for piece in chunk_with_strategy(txt, strat, min_chars=400, avg_chars=900, max_chars=1600):
                rows.append((sec, piece))
        hits5 = []
        mrr5 = []
        for target_sec, query in fips_cases:
            scored = _bm25_score_rows(query, rows)[:5]
            top_secs = [sec for sec, _ in scored]
            hit = float(any(matches_section(s, target_sec) for s in top_secs))
            rr = next(
                (1.0 / rank for rank, s in enumerate(top_secs, 1) if matches_section(s, target_sec)),
                0.0,
            )
            hits5.append(hit)
            mrr5.append(rr)
        fips_summary[strat] = {
            "queries": len(fips_cases),
            "chunks": len(rows),
            "section_hit_at_5": round(mean(hits5), 6),
            "section_mrr_at_5": round(mean(mrr5), 6),
        }

    return {
        "scifact": {
            "queries": len(eval_qids),
            "chunk_stats": scifact_chunk_stats,
            "metrics": {
                s: {
                    "ndcg_at_10": round(float(arr_by_strat[s][:, 0].mean()), 6),
                    "recall_at_10": round(float(arr_by_strat[s][:, 1].mean()), 6),
                    "mrr_at_10": round(float(arr_by_strat[s][:, 2].mean()), 6),
                }
                for s in strategies
            },
            "paired_bootstrap_ci95": comparisons,
        },
        "fips203": fips_summary,
    }


def run_fastcdc_ablation(seed: int) -> dict[str, Any]:
    strategies = ("fastcdc", "fixed_900", "sliding_900_150", "token_sliding")

    # 1. Real multi-version PDF pairs: (a) full document stream + (b) DeltaRAG AST+fallback pipeline
    real_stream_rows: list[dict[str, Any]] = []
    real_ast_rows: list[dict[str, Any]] = []
    parser_cfg = ParserConfig(
        docling_generate_picture_images=False,
        docling_generate_table_images=False,
        ocr_fallback="off",
        max_text_chunk_chars=1400,
    )

    for doc_id, label, p1_rel, p2_rel in REAL_PDF_PAIRS:
        p1 = ROOT / p1_rel
        p2 = ROOT / p2_rel
        t1 = extract_pdf_full_text(p1)
        t2 = extract_pdf_full_text(p2)
        for strat in strategies:
            c1 = chunk_with_strategy(t1, strat, min_chars=400, avg_chars=900, max_chars=1600)
            c2 = chunk_with_strategy(t2, strat, min_chars=400, avg_chars=900, max_chars=1600)
            stats = compute_chunk_reuse_stats(c1, c2)
            real_stream_rows.append(
                {
                    "corpus": doc_id,
                    "label": label,
                    "mode": "full_document_stream",
                    "strategy": strat,
                    "chars_v1": len(t1),
                    "chars_v2": len(t2),
                    **stats,
                }
            )

        # DeltaRAG AST + fallback pipeline: compare real fastcdc_split_cjk_safe vs fixed/sliding
        # when oversized AST blocks (> max_text_chunk_chars) trigger fallback splitting.
        for strat in ("fastcdc", "fixed_900", "sliding_900_150"):
            parser = DoclingParser(parser_cfg)

            def _patched_split(
                text: str,
                *,
                min_chars: int = 400,
                avg_chars: int = 900,
                max_chars: int = 1600,
                _s: str = strat,
            ) -> list[str]:
                return chunk_with_strategy(
                    text, _s, min_chars=min_chars, avg_chars=avg_chars, max_chars=max_chars
                )

            with (
                patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
                patch(
                    "deltarag.parsers.docling_parser.fastcdc_split_cjk_safe",
                    side_effect=_patched_split,
                ),
            ):
                r1 = parser.parse_file(p1)
                r2 = parser.parse_file(p2)
            c1 = [u.text_content for u in r1.units if u.modality == "text"]
            c2 = [u.text_content for u in r2.units if u.modality == "text"]
            stats = compute_chunk_reuse_stats(c1, c2)
            real_ast_rows.append(
                {
                    "corpus": doc_id,
                    "label": label,
                    "mode": "ast_plus_fallback",
                    "strategy": strat,
                    **stats,
                }
            )

    # 2. Controlled Head / Middle / Tail edit matrix on real English (FIPS 203) & CJK spec
    fips_text = extract_pdf_full_text(ROOT / "benchmarks/datasets/stage0/fips203-final.pdf")
    cjk_text = make_cjk_spec_text(seed)
    controlled_rows: list[dict[str, Any]] = []
    for corpus_name, base_text in (("fips203_en", fips_text), ("tech_spec_cjk", cjk_text)):
        for position in ("head", "middle", "tail"):
            for edit_kind in ("insert_120", "delete_120", "micro_edit"):
                edited = apply_controlled_edit(base_text, position, edit_kind)
                for strat in strategies:
                    c1 = chunk_with_strategy(base_text, strat)
                    c2 = chunk_with_strategy(edited, strat)
                    stats = compute_chunk_reuse_stats(c1, c2)
                    controlled_rows.append(
                        {
                            "corpus": corpus_name,
                            "position": position,
                            "edit_kind": edit_kind,
                            "strategy": strat,
                            **stats,
                        }
                    )

    # 3. Retrieval quality verification
    retrieval_check = run_fastcdc_retrieval_check(seed)

    # Aggregate summaries
    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        out = {}
        for strat in strategies:
            sub = [r for r in rows if r["strategy"] == strat]
            if not sub:
                continue
            out[strat] = {
                "mean_exact_reuse_ratio": round(mean(r["exact_reuse_ratio"] for r in sub), 6),
                "mean_embed_write_amp_ratio": round(mean(r["embed_write_amp_ratio"] for r in sub), 6),
                "mean_chunks_v2": round(mean(r["chunks_v2"] for r in sub), 2),
                "mean_avg_chunk_chars": round(mean(r["avg_chunk_chars"] for r in sub), 2),
                "mean_mid_sentence_cut_rate": round(mean(r["mid_sentence_cut_rate"] for r in sub), 6),
            }
        return out

    controlled_by_pos: dict[str, dict[str, Any]] = {}
    for pos in ("head", "middle", "tail"):
        controlled_by_pos[pos] = _agg([r for r in controlled_rows if r["position"] == pos])

    return {
        "real_pdf_stream": real_stream_rows,
        "real_pdf_stream_summary": _agg(real_stream_rows),
        "real_pdf_ast_fallback": real_ast_rows,
        "real_pdf_ast_fallback_summary": _agg(real_ast_rows),
        "controlled_edits": controlled_rows,
        "controlled_edits_summary": _agg(controlled_rows),
        "controlled_edits_by_position": controlled_by_pos,
        "retrieval_quality": retrieval_check,
    }


# ---------------------------------------------------------------------------
# Baseline implementations for w/o CSR ablation
# ---------------------------------------------------------------------------


def _naive_two_stage_evolution_align(
    inserted_units: list[ParsedUnit],
    inserted_vectors: list[list[float] | None],
    expired_chunks: list[ChunkRecord],
) -> tuple[
    dict[int, tuple[ChunkRecord, float, int | None]],
    list[tuple[int, int, str, float, float]],
]:
    """Faithful Naive O(NM) pairwise baseline (no CSR, no BLAS batching, no component split)."""
    n_new = len(inserted_units)
    n_old = len(expired_chunks)
    if n_new == 0 or n_old == 0:
        return {}, []

    old_toks = [_tokens(c.text_content) if c.modality == "text" else set() for c in expired_chunks]
    new_toks = [_tokens(u.text_content) if u.modality == "text" else set() for u in inserted_units]
    old_lens = [len(t) for t in old_toks]
    new_lens = [len(t) for t in new_toks]

    raw_split_kids: dict[int, list[tuple[float, int]]] = {}
    raw_merge_parents: dict[int, list[tuple[float, int]]] = {}

    # Stage A: Naive O(N * M) nested Python pairwise token set intersection
    for oi in range(n_old):
        lo = old_lens[oi]
        if lo == 0:
            continue
        ot = old_toks[oi]
        for ni in range(n_new):
            ln = new_lens[ni]
            if ln == 0:
                continue
            inter_cnt = len(ot & new_toks[ni])
            if inter_cnt == 0:
                continue
            if ln < lo * 0.85 and inter_cnt >= math.ceil(CONTAINMENT_THRESHOLD * ln):
                cont = inter_cnt / ln
                if cont >= CONTAINMENT_THRESHOLD:
                    raw_split_kids.setdefault(oi, []).append((cont, ni))
            elif lo < ln * 0.85 and inter_cnt >= math.ceil(CONTAINMENT_THRESHOLD * lo):
                cont = inter_cnt / lo
                if cont >= CONTAINMENT_THRESHOLD:
                    raw_merge_parents.setdefault(ni, []).append((cont, oi))

    split_candidates: list[tuple[float, int, list[tuple[int, float]]]] = []
    for oi in sorted(raw_split_kids.keys()):
        raw_kids = raw_split_kids[oi]
        if len(raw_kids) < 2:
            continue
        raw_kids.sort(key=lambda x: (x[0], new_lens[x[1]]), reverse=True)
        chosen_kids: list[tuple[int, float]] = []
        covered: set[str] = set()
        for cont, ni in raw_kids:
            if any(
                _jaccard(new_toks[ni], new_toks[prev_ni]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                for prev_ni, _ in chosen_kids
            ):
                continue
            chosen_kids.append((ni, round(cont, 4)))
            covered |= old_toks[oi] & new_toks[ni]
        coverage = len(covered) / old_lens[oi]
        if len(chosen_kids) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
            split_candidates.append((coverage, oi, chosen_kids))

    merge_candidates: list[tuple[float, int, list[tuple[int, float]]]] = []
    for ni in sorted(raw_merge_parents.keys()):
        raw_parents = raw_merge_parents[ni]
        if len(raw_parents) < 2:
            continue
        raw_parents.sort(key=lambda x: (x[0], old_lens[x[1]]), reverse=True)
        chosen_parents: list[tuple[int, float]] = []
        covered = set()
        for cont, oi in raw_parents:
            if any(
                _jaccard(old_toks[oi], old_toks[prev_oi]) >= SPLIT_MERGE_MAX_SIBLING_JACCARD
                for prev_oi, _ in chosen_parents
            ):
                continue
            chosen_parents.append((oi, round(cont, 4)))
            covered |= old_toks[oi] & new_toks[ni]
        coverage = len(covered) / new_lens[ni]
        if len(chosen_parents) >= 2 and coverage >= SPLIT_MERGE_COVERAGE_THRESHOLD:
            merge_candidates.append((coverage, ni, chosen_parents))

    dag_triples: list[tuple[int, int, str, float, float]] = []
    claimed_new: set[int] = set()
    claimed_old: set[int] = set()
    combined_groups: list[tuple[float, str, int, list[tuple[int, float]]]] = [
        (cov, "split", oi, kids) for cov, oi, kids in split_candidates
    ] + [(cov, "merged", ni, parents) for cov, ni, parents in merge_candidates]
    combined_groups.sort(key=lambda x: x[0], reverse=True)

    for _cov, kind, anchor_idx, members in combined_groups:
        if kind == "split":
            oi = anchor_idx
            if oi in claimed_old:
                continue
            free_kids = [m for m in members if m[0] not in claimed_new]
            if len(free_kids) < 2:
                continue
            cov_check = (
                len(set().union(*(old_toks[oi] & new_toks[k[0]] for k in free_kids)))
                / old_lens[oi]
            )
            if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                continue
            claimed_old.add(oi)
            old_emb = expired_chunks[oi].embedding
            for ni, cont in free_kids:
                claimed_new.add(ni)
                sim = (
                    _cosine(inserted_vectors[ni], old_emb)
                    if inserted_vectors[ni] is not None and old_emb is not None
                    else cont
                )
                dag_triples.append((oi, ni, "split", round(sim, 4), cont))
        else:
            ni = anchor_idx
            if ni in claimed_new:
                continue
            free_parents = [m for m in members if m[0] not in claimed_old]
            if len(free_parents) < 2:
                continue
            cov_check = (
                len(set().union(*(old_toks[p[0]] & new_toks[ni] for p in free_parents)))
                / new_lens[ni]
            )
            if cov_check < SPLIT_MERGE_COVERAGE_THRESHOLD:
                continue
            claimed_new.add(ni)
            new_emb = inserted_vectors[ni]
            for oi, cont in free_parents:
                claimed_old.add(oi)
                old_emb = expired_chunks[oi].embedding
                sim = (
                    _cosine(new_emb, old_emb)
                    if new_emb is not None and old_emb is not None
                    else cont
                )
                dag_triples.append((oi, ni, "merged", round(sim, 4), cont))

    # Stage B: Naive pairwise cosine + full dense lr x (lc + lr) Dummy-Slack Hungarian
    rem_new = [i for i in range(n_new) if i not in claimed_new]
    rem_old = [j for j in range(n_old) if j not in claimed_old]
    matched_1to1: dict[int, tuple[ChunkRecord, float, int | None]] = {}

    if rem_new and rem_old:
        m_new = [ni for ni in rem_new if inserted_units[ni].modality == "text"]
        m_old = [oi for oi in rem_old if expired_chunks[oi].modality == "text"]
        lr = len(m_new)
        lc = len(m_old)
        if lr and lc:
            invalid_penalty = -1e6
            aug_mat = np.zeros((lr, lc + lr), dtype=np.float64)
            aug_mat[:, :lc] = invalid_penalty
            score_lookup: dict[tuple[int, int], float] = {}
            for ri, ni in enumerate(m_new):
                u = inserted_units[ni]
                v_new = inserted_vectors[ni]
                for ci, oi in enumerate(m_old):
                    old_ch = expired_chunks[oi]
                    if v_new is not None and old_ch.embedding is not None:
                        cos = _cosine(v_new, old_ch.embedding)
                    else:
                        cos = _asymmetric_containment(u.text_content, old_ch.text_content)
                    sec_bonus = 0.18 if u.section_path == old_ch.section_path else 0.0
                    sc = 0.82 * cos + sec_bonus
                    if sc >= HUNGARIAN_MATCH_THRESHOLD:
                        aug_mat[ri, ci] = sc
                        score_lookup[(ri, ci)] = sc
            row_ind, col_ind = linear_sum_assignment(-aug_mat)
            for ri_raw, ci_raw in zip(row_ind, col_ind, strict=False):
                ri_i = int(ri_raw)
                ci_i = int(ci_raw)
                if ci_i < lc:
                    sc_val = score_lookup.get((ri_i, ci_i))
                    if sc_val is not None and sc_val >= HUNGARIAN_MATCH_THRESHOLD:
                        ni = m_new[ri_i]
                        oi = m_old[ci_i]
                        matched_1to1[ni] = (expired_chunks[oi], round(sc_val, 4), None)

    return matched_1to1, dag_triples


def _full_hungarian_no_components(
    r_cnt: int, c_cnt: int, valid_edges: list[tuple[int, int, float]]
) -> list[tuple[int, int, float]]:
    if not valid_edges or r_cnt == 0 or c_cnt == 0:
        return []
    aug_mat = np.zeros((r_cnt, c_cnt + r_cnt), dtype=np.float64)
    aug_mat[:, :c_cnt] = -1e6
    score_lookup: dict[tuple[int, int], float] = {}
    for ri, ci, sc in valid_edges:
        aug_mat[ri, ci] = sc
        score_lookup[(ri, ci)] = sc
    row_ind, col_ind = linear_sum_assignment(-aug_mat)
    out = []
    for i_raw, j_raw in zip(row_ind, col_ind, strict=False):
        i_i, j_i = int(i_raw), int(j_raw)
        if j_i < c_cnt:
            sc_val = score_lookup.get((i_i, j_i))
            if sc_val is not None and sc_val >= HUNGARIAN_MATCH_THRESHOLD:
                out.append((i_i, j_i, sc_val))
    return out


def _alignment_signature_sets(
    matched_1to1: dict[int, tuple[ChunkRecord, float, int | None]],
    dag_triples: list[tuple[int, int, str, float, float]],
    n_old: int,
    n_new: int,
    expired_chunks: list[ChunkRecord],
) -> dict[str, Any]:
    mod_edges = {(ch.chunk_id, ni) for ni, (ch, _, _) in matched_1to1.items()}
    split_edges = {(oi, ni) for oi, ni, kind, _, _ in dag_triples if kind == "split"}
    merge_edges = {(oi, ni) for oi, ni, kind, _, _ in dag_triples if kind == "merged"}
    claimed_old_ids = {ch.chunk_id for ch, _, _ in matched_1to1.values()}
    claimed_old_idx = {oi for oi, _, _, _, _ in dag_triples}
    old_id_to_idx = {ch.chunk_id: idx for idx, ch in enumerate(expired_chunks)}
    old_labels = ["EXPIRED"] * n_old
    for ch, _, _ in matched_1to1.values():
        old_labels[old_id_to_idx[ch.chunk_id]] = "MODIFIED"
    for oi, _ni, kind, _, _ in dag_triples:
        old_labels[oi] = "SPLIT" if kind == "split" else "MERGED"
    new_labels = ["INSERTED"] * n_new
    for ni in matched_1to1:
        new_labels[ni] = "MODIFIED"
    for _oi, ni, kind, _, _ in dag_triples:
        new_labels[ni] = "SPLIT" if kind == "split" else "MERGED"
    total_1to1_score = round(sum(sc for _, sc, _ in matched_1to1.values()), 4)
    return {
        "modified_edges": mod_edges,
        "split_edges": split_edges,
        "merge_edges": merge_edges,
        "old_labels": old_labels,
        "new_labels": new_labels,
        "total_1to1_score": total_1to1_score,
        "expired_count": n_old - len(claimed_old_ids) - len(claimed_old_idx),
        "pure_insert_count": n_new - len(matched_1to1) - len({ni for _, ni, _, _, _ in dag_triples}),
    }


def _node_label_agreement(pred: list[str], gold: list[str], *, reused: int = 0, shifted: int = 0) -> float:
    total = len(gold) + reused + shifted
    if total == 0:
        return 1.0
    exact = reused + shifted + sum(p == g for p, g in zip(pred, gold, strict=True))
    return exact / total


def _edge_f1(pred: set[Any], gold: set[Any]) -> float:
    if not pred and not gold:
        return 1.0
    if not pred or not gold:
        return 0.0
    inter = len(pred & gold)
    return 2.0 * inter / (len(pred) + len(gold))


def _measure_align_method(fn, repeats: int, *, profile_tracemalloc: bool = True) -> dict[str, Any]:
    """Measure clean wall-clock latency WITHOUT tracemalloc overhead, then profile peak memory separately."""
    times_ms: list[float] = []
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    last_out = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        last_out = fn()
        times_ms.append((time.perf_counter() - t0) * 1000.0)

    peak_tracemalloc_mb: float | None = None
    if profile_tracemalloc:
        tracemalloc.start()
        _ = fn()
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_tracemalloc_mb = round(peak_bytes / (1024.0 * 1024.0), 3)

    rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mb = rss_after / (1024.0 * 1024.0) if sys.platform == "darwin" else rss_after / 1024.0
    rss_delta_mb = (
        (rss_after - rss_before) / (1024.0 * 1024.0)
        if sys.platform == "darwin"
        else (rss_after - rss_before) / 1024.0
    )
    return {
        "result": last_out,
        "repeats": repeats,
        "times_ms": [round(x, 3) for x in times_ms],
        "median_ms": round(float(median(times_ms)), 3),
        "p95_ms": round(float(np.quantile(times_ms, 0.95)), 3),
        "peak_tracemalloc_mb": peak_tracemalloc_mb,
        "rss_max_mb": round(rss_mb, 2),
        "rss_delta_mb": round(max(0.0, rss_delta_mb), 2),
    }


def _build_synthetic_scale_workload(
    n_chunks: int, pool_texts: list[str], seed: int
) -> tuple[list[ParsedUnit], list[list[float]], list[ChunkRecord]]:
    """Build a realistic N vs N unmatched-chunk alignment workload from real corpus prose."""
    rng = random.Random(seed + n_chunks)
    embedder = MockMultimodalEmbedder(dimensions=1024)
    now = datetime(2026, 12, 6, tzinfo=UTC)

    expired: list[ChunkRecord] = []
    inserted: list[ParsedUnit] = []
    ins_vecs: list[list[float]] = []

    n_mod = int(n_chunks * 0.65)
    n_split = int(n_chunks * 0.08)  # 1 old -> 2 new
    n_merge = int(n_chunks * 0.08)  # 2 old -> 1 new
    # Remaining: pure expired / pure inserted
    old_idx = 0
    new_idx = 0

    def _make_old(text: str, sec: str, vec: list[float]) -> ChunkRecord:
        nonlocal old_idx
        cid = f"old-{n_chunks}-{old_idx:05d}"
        old_idx += 1
        return ChunkRecord(
            chunk_id=cid,
            collection_id="bench",
            lineage_id="lin",
            anchor_id=cid,
            version=1,
            modality="text",
            exact_hash=compute_text_exact_hash(text),
            section_path=sec,
            text_content=text,
            valid_from=now,
            embedding=vec,
        )

    def _make_new(text: str, sec: str) -> ParsedUnit:
        nonlocal new_idx
        new_idx += 1
        return ParsedUnit(
            modality="text",
            section_path=sec,
            text_content=text,
            page_num=(new_idx // 5) + 1,
            exact_hash=compute_text_exact_hash(text),
        )

    def _embed_text(t: str) -> list[float]:
        return embedder._embed_one(ModalInput(text=t))

    # 1. 1:1 Modified chunks (minor lexical revision so cosine ~0.85-0.96)
    for i in range(n_mod):
        base = pool_texts[rng.randrange(len(pool_texts))]
        sec = f"Section {(i % 30) + 1}"
        v_old = _embed_text(base)
        mod_text = f"{base} Updated requirement value {i + 100}."
        v_new = _embed_text(mod_text)
        expired.append(_make_old(base, sec, v_old))
        inserted.append(_make_new(mod_text, sec))
        ins_vecs.append(v_new)

    # 2. 1:2 Split pairs
    for i in range(n_split):
        p1 = pool_texts[rng.randrange(len(pool_texts))]
        p2 = pool_texts[rng.randrange(len(pool_texts))]
        parent = normalize_text(f"{p1} {p2}")
        sec = f"Section Split {(i % 10) + 1}"
        expired.append(_make_old(parent, sec, _embed_text(parent)))
        for child in (p1, p2):
            inserted.append(_make_new(child, sec))
            ins_vecs.append(_embed_text(child))

    # 3. 2:1 Merge pairs
    for i in range(n_merge):
        p1 = pool_texts[rng.randrange(len(pool_texts))]
        p2 = pool_texts[rng.randrange(len(pool_texts))]
        merged = normalize_text(f"{p1} {p2}")
        sec = f"Section Merge {(i % 10) + 1}"
        expired.append(_make_old(p1, sec, _embed_text(p1)))
        expired.append(_make_old(p2, sec, _embed_text(p2)))
        inserted.append(_make_new(merged, sec))
        ins_vecs.append(_embed_text(merged))

    # 4. Pad to exact n_chunks on both sides with unrelated expired / inserted chunks
    while len(expired) < n_chunks:
        t = pool_texts[rng.randrange(len(pool_texts))] + f" [retired-{len(expired)}]"
        expired.append(_make_old(t, f"Retired {len(expired) % 20}", _embed_text(t)))
    while len(inserted) < n_chunks:
        t = pool_texts[rng.randrange(len(pool_texts))] + f" [added-{len(inserted)}]"
        inserted.append(_make_new(t, f"Added {len(inserted) % 20}"))
        ins_vecs.append(_embed_text(t))

    # Shuffle order deterministically so matching isn't trivially diagonal
    old_perm = list(range(len(expired)))
    new_perm = list(range(len(inserted)))
    rng.shuffle(old_perm)
    rng.shuffle(new_perm)
    expired = [expired[i] for i in old_perm]
    inserted = [inserted[i] for i in new_perm]
    ins_vecs = [ins_vecs[i] for i in new_perm]
    return inserted, ins_vecs, expired


def run_csr_ablation(seed: int, repeats: int, scales: list[int]) -> dict[str, Any]:
    embedder = MockMultimodalEmbedder(dimensions=1024)
    diff_engine = DeltaDiffEngine(
        storage=None,  # type: ignore[arg-type]
        cas=None,  # type: ignore[arg-type]
        parser=None,  # type: ignore[arg-type]
        embedder=embedder,
    )
    parser = DoclingParser(
        ParserConfig(
            docling_generate_picture_images=False,
            docling_generate_table_images=False,
            ocr_fallback="off",
        )
    )
    now = datetime(2026, 12, 6, tzinfo=UTC)

    # 1. Real 5 PDF pairs
    real_rows: list[dict[str, Any]] = []
    real_text_pool: list[str] = []
    for doc_id, label, p1_rel, p2_rel in REAL_PDF_PAIRS:
        with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
            r1 = parser.parse_file(ROOT / p1_rel)
            r2 = parser.parse_file(ROOT / p2_rel)

        old_units = [u for u in r1.units if u.modality == "text"]
        new_units = [u for u in r2.units if u.modality == "text"]
        real_text_pool.extend(u.text_content for u in new_units if len(u.text_content) >= 120)

        # Simulate exact BLAKE3 reuse + shift filtering (just like DeltaDiffEngine.upsert)
        old_by_hash: dict[str, list[ChunkRecord]] = defaultdict(list)
        for idx, u in enumerate(old_units):
            ch = ChunkRecord(
                chunk_id=f"{doc_id}-v1-{idx:05d}",
                collection_id="bench",
                lineage_id=doc_id,
                anchor_id=f"{doc_id}-anc-{idx:05d}",
                version=1,
                modality="text",
                exact_hash=u.exact_hash,
                section_path=u.section_path,
                text_content=u.text_content,
                page_num=u.page_num,
                valid_from=now,
                embedding=embedder._embed_one(ModalInput(text=u.text_content)),
            )
            old_by_hash[u.exact_hash].append(ch)

        reused_cnt = 0
        shifted_cnt = 0
        unmatched_new: list[ParsedUnit] = []
        unmatched_new_vecs: list[list[float]] = []
        for u in new_units:
            bucket = old_by_hash.get(u.exact_hash)
            if bucket:
                matched_old = bucket.pop(0)
                if (
                    matched_old.page_num == u.page_num
                    and matched_old.section_path == u.section_path
                ):
                    reused_cnt += 1
                else:
                    shifted_cnt += 1
            else:
                unmatched_new.append(u)
                unmatched_new_vecs.append(embedder._embed_one(ModalInput(text=u.text_content)))
        expired_chunks = [ch for bucket in old_by_hash.values() for ch in bucket]

        n_pairs = len(expired_chunks) * len(unmatched_new)
        naive_reps = 3 if n_pairs <= 500_000 else (2 if n_pairs <= 1_500_000 else 1)

        m_csr = _measure_align_method(
            lambda un=unmatched_new, uv=unmatched_new_vecs, ex=expired_chunks: (
                diff_engine._two_stage_evolution_align(un, uv, ex)
            ),
            repeats=repeats,
            profile_tracemalloc=True,
        )
        with patch.object(
            DeltaDiffEngine, "_solve_bipartite_components", staticmethod(_full_hungarian_no_components)
        ):
            m_csr_full = _measure_align_method(
                lambda un=unmatched_new, uv=unmatched_new_vecs, ex=expired_chunks: (
                    diff_engine._two_stage_evolution_align(un, uv, ex)
                ),
                repeats=repeats if n_pairs <= 2_500_000 else 2,
                profile_tracemalloc=True,
            )
        m_naive = _measure_align_method(
            lambda un=unmatched_new, uv=unmatched_new_vecs, ex=expired_chunks: (
                _naive_two_stage_evolution_align(un, uv, ex)
            ),
            repeats=naive_reps,
            profile_tracemalloc=(n_pairs <= 1_000_000),
        )

        sig_csr = _alignment_signature_sets(
            *m_csr["result"], len(expired_chunks), len(unmatched_new), expired_chunks
        )
        sig_naive = _alignment_signature_sets(
            *m_naive["result"], len(expired_chunks), len(unmatched_new), expired_chunks
        )
        all_csr = sig_csr["modified_edges"] | sig_csr["split_edges"] | sig_csr["merge_edges"]
        all_naive = sig_naive["modified_edges"] | sig_naive["split_edges"] | sig_naive["merge_edges"]
        f1_overall = _edge_f1(all_csr, all_naive)
        f1_mod = _edge_f1(sig_csr["modified_edges"], sig_naive["modified_edges"])
        f1_dag = _edge_f1(
            sig_csr["split_edges"] | sig_csr["merge_edges"],
            sig_naive["split_edges"] | sig_naive["merge_edges"],
        )
        state_agree_v1 = _node_label_agreement(
            sig_csr["old_labels"], sig_naive["old_labels"], reused=reused_cnt, shifted=shifted_cnt
        )
        state_agree_v2 = _node_label_agreement(
            sig_csr["new_labels"], sig_naive["new_labels"], reused=reused_cnt, shifted=shifted_cnt
        )
        score_diff = round(abs(sig_csr["total_1to1_score"] - sig_naive["total_1to1_score"]), 4)

        real_rows.append(
            {
                "corpus": doc_id,
                "label": label,
                "v1_chunks": len(old_units),
                "v2_chunks": len(new_units),
                "reused": reused_cnt,
                "shifted": shifted_cnt,
                "unmatched_old": len(expired_chunks),
                "unmatched_new": len(unmatched_new),
                "modified": len(sig_csr["modified_edges"]),
                "splits": len(sig_csr["split_edges"]),
                "merges": len(sig_csr["merge_edges"]),
                "expired": sig_csr["expired_count"],
                "deltarag_csr_comp": {k: v for k, v in m_csr.items() if k != "result"},
                "csr_full_hungarian": {k: v for k, v in m_csr_full.items() if k != "result"},
                "naive_pairwise_full": {k: v for k, v in m_naive.items() if k != "result"},
                "speedup_vs_naive": round(
                    m_naive["median_ms"] / max(1e-6, m_csr["median_ms"]), 2
                ),
                "speedup_comp_vs_full_hungarian": round(
                    m_csr_full["median_ms"] / max(1e-6, m_csr["median_ms"]), 2
                ),
                "state_agreement_v1": round(state_agree_v1, 6),
                "state_agreement_v2": round(state_agree_v2, 6),
                "total_1to1_score_diff": score_diff,
                "agreement_f1_overall": round(f1_overall, 6),
                "agreement_f1_modified": round(f1_mod, 6),
                "agreement_f1_split_merge": round(f1_dag, 6),
            }
        )
        print(
            f"[CSR real] {doc_id:<18} ({len(expired_chunks)}x{len(unmatched_new)}) "
            f"naive={m_naive['median_ms']:8.1f}ms  csr+full={m_csr_full['median_ms']:7.1f}ms  "
            f"deltarag={m_csr['median_ms']:6.1f}ms  speedup={real_rows[-1]['speedup_vs_naive']:6.1f}x  "
            f"state_agree={state_agree_v2:.4f} edge_F1={f1_overall:.4f} dScore={score_diff:.4f}",
            flush=True,
        )

    # 2. Controlled scale gradient: 100 / 500 / 1,000 / 2,000 / 4,000
    scifact_corpus = ROOT / "benchmarks/datasets/scifact/corpus.jsonl"
    if scifact_corpus.is_file():
        with scifact_corpus.open("r", encoding="utf-8") as fh:
            for idx, line in enumerate(fh):
                if idx >= 4000:
                    break
                row = json.loads(line)
                txt = normalize_text(row.get("text", ""))
                if len(txt) >= 120:
                    real_text_pool.append(txt[:900])

    scale_rows: list[dict[str, Any]] = []
    for n_scale in scales:
        un_new, un_vecs, ex_old = _build_synthetic_scale_workload(n_scale, real_text_pool, seed)
        csr_reps = repeats
        full_h_reps = repeats if n_scale <= 1000 else (2 if n_scale <= 2000 else 1)
        naive_reps = repeats if n_scale <= 500 else (2 if n_scale <= 1000 else 1)

        m_csr = _measure_align_method(
            lambda un=un_new, uv=un_vecs, ex=ex_old: diff_engine._two_stage_evolution_align(
                un, uv, ex
            ),
            repeats=csr_reps,
            profile_tracemalloc=True,
        )
        with patch.object(
            DeltaDiffEngine, "_solve_bipartite_components", staticmethod(_full_hungarian_no_components)
        ):
            m_csr_full = _measure_align_method(
                lambda un=un_new, uv=un_vecs, ex=ex_old: diff_engine._two_stage_evolution_align(
                    un, uv, ex
                ),
                repeats=full_h_reps,
                profile_tracemalloc=True,
            )
        m_naive = _measure_align_method(
            lambda un=un_new, uv=un_vecs, ex=ex_old: _naive_two_stage_evolution_align(un, uv, ex),
            repeats=naive_reps,
            profile_tracemalloc=(n_scale <= 1000),
        )

        sig_csr = _alignment_signature_sets(*m_csr["result"], len(ex_old), len(un_new), ex_old)
        sig_naive = _alignment_signature_sets(*m_naive["result"], len(ex_old), len(un_new), ex_old)
        all_csr = sig_csr["modified_edges"] | sig_csr["split_edges"] | sig_csr["merge_edges"]
        all_naive = sig_naive["modified_edges"] | sig_naive["split_edges"] | sig_naive["merge_edges"]
        f1_overall = _edge_f1(all_csr, all_naive)
        state_agree_v1 = _node_label_agreement(sig_csr["old_labels"], sig_naive["old_labels"])
        state_agree_v2 = _node_label_agreement(sig_csr["new_labels"], sig_naive["new_labels"])
        score_diff = round(abs(sig_csr["total_1to1_score"] - sig_naive["total_1to1_score"]), 4)

        row = {
            "scale_n": n_scale,
            "unmatched_old": len(ex_old),
            "unmatched_new": len(un_new),
            "modified": len(sig_csr["modified_edges"]),
            "splits": len(sig_csr["split_edges"]),
            "merges": len(sig_csr["merge_edges"]),
            "expired": sig_csr["expired_count"],
            "deltarag_csr_comp": {k: v for k, v in m_csr.items() if k != "result"},
            "csr_full_hungarian": {k: v for k, v in m_csr_full.items() if k != "result"},
            "naive_pairwise_full": {k: v for k, v in m_naive.items() if k != "result"},
            "speedup_vs_naive": round(m_naive["median_ms"] / max(1e-6, m_csr["median_ms"]), 2),
            "speedup_comp_vs_full_hungarian": round(
                m_csr_full["median_ms"] / max(1e-6, m_csr["median_ms"]), 2
            ),
            "state_agreement_v1": round(state_agree_v1, 6),
            "state_agreement_v2": round(state_agree_v2, 6),
            "total_1to1_score_diff": score_diff,
            "agreement_f1_overall": round(f1_overall, 6),
            "agreement_f1_modified": round(
                _edge_f1(sig_csr["modified_edges"], sig_naive["modified_edges"]), 6
            ),
            "agreement_f1_split_merge": round(
                _edge_f1(
                    sig_csr["split_edges"] | sig_csr["merge_edges"],
                    sig_naive["split_edges"] | sig_naive["merge_edges"],
                ),
                6,
            ),
        }
        scale_rows.append(row)
        naive_mem = (
            f"{m_naive['peak_tracemalloc_mb']:6.1f}MB"
            if m_naive["peak_tracemalloc_mb"] is not None
            else f"RSS {m_naive['rss_max_mb']:.0f}MB"
        )
        print(
            f"[CSR scale] N={n_scale:<5} "
            f"naive={m_naive['median_ms']:9.1f}ms ({naive_mem})  "
            f"csr+full={m_csr_full['median_ms']:8.1f}ms ({m_csr_full['peak_tracemalloc_mb']:6.1f}MB)  "
            f"deltarag={m_csr['median_ms']:7.1f}ms ({m_csr['peak_tracemalloc_mb']:5.1f}MB)  "
            f"speedup={row['speedup_vs_naive']:6.1f}x  state_agree={state_agree_v2:.4f} F1={f1_overall:.4f}",
            flush=True,
        )

    return {"real_pdfs": real_rows, "scale_gradient": scale_rows}


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--output-dir",
        type=Path,
        default=Path("benchmarks/evidence/exp6-ablation-churn-2026-12-06"),
    )
    cli.add_argument("--seed", type=int, default=20261206)
    cli.add_argument("--csr-repeats", type=int, default=5)
    cli.add_argument(
        "--csr-scales",
        nargs="+",
        type=int,
        default=[100, 500, 1000, 2000, 4000],
    )
    args = cli.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    print("=== Running Sub-Experiment A1: w/o FastCDC Ablation ===", flush=True)
    fastcdc_res = run_fastcdc_ablation(args.seed)
    print(
        json.dumps(
            {
                "real_pdf_stream_summary": fastcdc_res["real_pdf_stream_summary"],
                "controlled_edits_summary": fastcdc_res["controlled_edits_summary"],
                "scifact_metrics": fastcdc_res["retrieval_quality"]["scifact"]["metrics"],
            },
            indent=2,
        ),
        flush=True,
    )

    print("=== Running Sub-Experiment A2: w/o CSR Ablation ===", flush=True)
    csr_res = run_csr_ablation(args.seed, args.csr_repeats, args.csr_scales)

    payload = {
        "experiment": "exp6_sub_a_engine_ablation",
        "generated_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "seed": args.seed,
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "fastcdc_ablation": fastcdc_res,
        "csr_ablation": csr_res,
    }
    out_summary = args.output_dir / "sub_a_engine_ablation.json"
    out_summary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Also write raw row-level log (.jsonl.gz) for auditability
    log_lines: list[str] = []
    for row in fastcdc_res["real_pdf_stream"]:
        log_lines.append(json.dumps({"section": "fastcdc_real_stream", **row}, ensure_ascii=False))
    for row in fastcdc_res["real_pdf_ast_fallback"]:
        log_lines.append(json.dumps({"section": "fastcdc_real_ast", **row}, ensure_ascii=False))
    for row in fastcdc_res["controlled_edits"]:
        log_lines.append(json.dumps({"section": "fastcdc_controlled", **row}, ensure_ascii=False))
    for row in csr_res["real_pdfs"]:
        log_lines.append(json.dumps({"section": "csr_real_pdf", **row}, ensure_ascii=False))
    for row in csr_res["scale_gradient"]:
        log_lines.append(json.dumps({"section": "csr_scale", **row}, ensure_ascii=False))
    raw_bytes = ("\n".join(log_lines) + "\n").encode("utf-8")
    (args.output_dir / "sub_a_raw.jsonl.gz").write_bytes(gzip.compress(raw_bytes, mtime=0))
    print(
        f"Saved Sub-Experiment A results to {out_summary} "
        f"(sha256={sha256(out_summary.read_bytes()).hexdigest()[:12]}, "
        f"elapsed={payload['elapsed_seconds']}s)",
        flush=True,
    )


if __name__ == "__main__":
    main()
