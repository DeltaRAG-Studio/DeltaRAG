"""Meter one official LightRAG insert on the Exp 5 DashScope models.

LLM, embedding, and rerank are the same three models Exp 5 and Exp 8 used:
``deepseek-v4.1-flash-1017``, ``qwen3-vl-embedding``, and ``qwen3-vl-rerank``.
Generation matches Exp 5: temperature 0 and thinking disabled. The run stops
before the next LLM call once catalog CNY reaches ``--budget-cny``.

Secrets come from the local settings DB and are never written to evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sqlite3
import sys
import time
import traceback
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import httpx
import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
BENCH = Path(__file__).resolve().parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from lightrag import LightRAG, QueryParam
from lightrag.llm.openai import openai_complete
from lightrag.parser.legacy.pdf_budget import extract_pdf_text
from lightrag.utils import EmbeddingFunc
from lightrag_budget import (
    CHAT_ENDPOINT,
    EMBED,
    EMBED_DIM,
    ENABLE_THINKING,
    LLM,
    NATIVE_ENDPOINT,
    PRICE_SOURCE,
    RERANK,
    TEMPERATURE,
    llm_budget,
    redact,
    side_cny,
)

DEFAULT_PDF = REPO / "benchmarks/datasets/multimodal-e2e/colpali-v2.pdf"
DEFAULT_WORK = Path(
    "/Users/cary/Desktop/Fun/deltarag-baselines/workspaces/lightrag-dry-colpali-v2-dashscope"
)
DEFAULT_OUT = REPO / "benchmarks/evidence/exp-baselines-lightrag-dry-2026-12-08"
DEFAULT_SETTINGS = REPO / "data/deltarag.db"
EMBED_URL = f"{NATIVE_ENDPOINT}/services/embeddings/multimodal-embedding/multimodal-embedding"
RERANK_URL = f"{NATIVE_ENDPOINT}/services/rerank/text-rerank/text-rerank"
ENC_PREFIX = "enc:v1:"
QUERY = "What is the main method proposed in this document, and what task does it target?"
ROLES = {"llm": LLM, "embedding": EMBED, "reranker": RERANK}


def _role_keys(settings: Path) -> dict[str, str]:
    keyfile = settings.parent / ".master.key"
    if not settings.is_file() or not keyfile.is_file():
        raise FileNotFoundError("Settings DB or master key is absent")
    from cryptography.fernet import Fernet

    with closing(sqlite3.connect(settings.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        row = conn.execute(
            "SELECT value_json FROM system_settings WHERE key='runtime_config'"
        ).fetchone()
    if row is None:
        raise ValueError("No persisted runtime_config")
    stored = json.loads(row[0])
    box = Fernet(keyfile.read_bytes().strip())
    keys: dict[str, str] = {}
    for role, model in ROLES.items():
        obj = stored[role]
        if obj.get("model") != model:
            raise ValueError(f"Persisted {role} model is {obj.get('model')}, expected {model}")
        encrypted = (obj.get("api_key_enc") or "").strip()
        if not encrypted.startswith(ENC_PREFIX):
            raise ValueError(f"Persisted {role} credential is not encrypted")
        key = box.decrypt(encrypted.removeprefix(ENC_PREFIX).encode()).decode()
        if not key:
            raise ValueError(f"Persisted {role} credential is empty")
        keys[role] = key
    return keys


def _normalize(vector: list[float]) -> np.ndarray:
    row = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(row))
    if norm > 0:
        row = row / norm
    return row


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


async def _embed_texts(
    client: httpx.AsyncClient,
    texts: list[str],
    api_key: str,
    usage: dict[str, int],
) -> np.ndarray:
    if not texts:
        return np.zeros((0, EMBED_DIM), dtype=np.float32)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    rows: list[np.ndarray] = []
    for text in texts:
        payload = {
            "model": EMBED,
            "input": {"contents": [{"text": text or " "}]},
            "parameters": {"dimension": EMBED_DIM},
        }
        response = None
        for attempt in range(6):
            response = await client.post(EMBED_URL, headers=headers, json=payload)
            if response.status_code not in {429, 500, 502, 503, 504} or attempt == 5:
                break
            await asyncio.sleep(min(20.0, 1.5 * (2**attempt)))
        response.raise_for_status()
        body = response.json()
        embeddings = body.get("output", {}).get("embeddings", [])
        if not embeddings:
            raise RuntimeError("DashScope returned no embedding")
        raw = embeddings[0]["embedding"]
        if len(raw) < EMBED_DIM:
            raise RuntimeError(f"Embedding width {len(raw)} is below {EMBED_DIM}")
        rows.append(_normalize(raw[:EMBED_DIM]))
        reported = body.get("usage") or {}
        usage["calls"] += 1
        usage["input_tokens"] += int(reported.get("input_tokens") or reported.get("total_tokens") or 0)
    return np.vstack(rows)


async def _rerank(
    client: httpx.AsyncClient,
    api_key: str,
    usage: dict[str, int],
    *,
    query: str,
    documents: list[str],
    top_n: int | None = None,
) -> list[dict[str, float | int]]:
    if not documents:
        return []
    keep = len(documents) if top_n is None or top_n <= 0 else min(top_n, len(documents))
    payload = {
        "model": RERANK,
        "input": {
            "query": {"text": query or " "},
            "documents": [{"text": doc or " "} for doc in documents],
        },
        "parameters": {"top_n": keep, "return_documents": False},
    }
    response = await client.post(
        RERANK_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
    )
    response.raise_for_status()
    body = response.json()
    reported = body.get("usage") or {}
    usage["calls"] += 1
    usage["tokens"] += int(reported.get("total_tokens") or reported.get("input_tokens") or 0)
    results = body.get("output", {}).get("results", [])
    return [
        {"index": int(item["index"]), "relevance_score": float(item["relevance_score"])}
        for item in results
    ]


async def _run(args: argparse.Namespace) -> int:
    keys = _role_keys(args.settings)
    secrets = list(keys.values())
    pdf_bytes = args.pdf.read_bytes()
    started = time.perf_counter()
    text = extract_pdf_text(pdf_bytes, file_path=args.pdf.name)
    extract_s = time.perf_counter() - started
    record: dict = {
        "protocol": "lightrag-dashscope-dry-1",
        "status": "running",
        "pdf": str(args.pdf.relative_to(REPO)),
        "pdf_sha256": sha256(pdf_bytes).hexdigest(),
        "pdf_bytes": len(pdf_bytes),
        "extracted_chars": len(text),
        "extract_seconds": round(extract_s, 3),
        "parser": "lightrag.parser.legacy.pdf_budget.extract_pdf_text (pypdf)",
        "lightrag": version("lightrag-hku"),
        "openai": version("openai"),
        "pypdf": version("pypdf"),
        "llm": {
            "provider": "dashscope",
            "base_url": CHAT_ENDPOINT,
            "model": LLM,
            "temperature": TEMPERATURE,
            "enable_thinking": ENABLE_THINKING,
            "max_async": 4,
            "price_source": PRICE_SOURCE,
        },
        "embedding": {"provider": "dashscope", "model": EMBED, "dimensions": EMBED_DIM},
        "rerank": {"provider": "dashscope", "model": RERANK},
        "budget_cny": args.budget_cny,
        "query": QUERY,
        "discarded_prior_attempt": "AMD DeepSeek-V4.1-Flash partial index was not reused",
    }
    print(
        f"extracted_chars={len(text)} extract_s={extract_s:.2f} model={LLM}",
        flush=True,
    )
    if len(text) < 2000:
        record["status"] = "refused_short_text"
        _write(args.output / "dry_run.json", record)
        print("extracted text is too short to meter; no LLM call made", flush=True)
        return 3

    budget = llm_budget(args.budget_cny)
    embed_usage = {"calls": 0, "input_tokens": 0}
    rerank_usage = {"calls": 0, "tokens": 0}
    snapshot_path = args.output / "usage_snapshot.json"

    class _Tracking:
        def add_usage(self, token_counts: dict) -> None:
            budget.add(
                int(token_counts.get("prompt_tokens") or 0),
                int(token_counts.get("completion_tokens") or 0),
            )
            shot = budget.snapshot()
            print(
                f"llm_call={shot['call_count']} tokens={shot['total_tokens']} cny={shot['cny']:.4f}",
                flush=True,
            )
            _write(snapshot_path, shot)

    async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
        if budget.exceeded():
            raise RuntimeError(
                f"CNY budget {budget.cap_cny:.2f} reached after {budget.call_count} calls"
            )
        kwargs["token_tracker"] = _Tracking()
        return await openai_complete(
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            **kwargs,
        )

    args.work.mkdir(parents=True, exist_ok=True)
    wall_start = time.perf_counter()
    async with httpx.AsyncClient(timeout=90, trust_env=True) as client:
        async def embed(texts: list[str], **_kwargs) -> np.ndarray:
            return await _embed_texts(client, texts, keys["embedding"], embed_usage)

        async def rerank(*, query: str, documents: list[str], top_n: int | None = None, **_kwargs):
            return await _rerank(
                client, keys["reranker"], rerank_usage, query=query, documents=documents, top_n=top_n,
            )

        rag = LightRAG(
            working_dir=str(args.work),
            llm_model_func=complete,
            llm_model_name=LLM,
            llm_model_max_async=4,
            default_llm_timeout=180,
            embedding_func=EmbeddingFunc(
                embedding_dim=EMBED_DIM,
                func=embed,
                max_token_size=8192,
                model_name=EMBED,
            ),
            embedding_func_max_async=4,
            rerank_model_func=rerank,
            llm_model_kwargs={
                "base_url": CHAT_ENDPOINT,
                "api_key": keys["llm"],
                "timeout": 180,
                "temperature": TEMPERATURE,
                "extra_body": {"enable_thinking": ENABLE_THINKING},
            },
        )
        try:
            await rag.initialize_storages()
            await rag.ainsert(text, ids="colpali-v2", file_paths=args.pdf.name)
            record["ingest"] = budget.snapshot()
            record["ingest"]["wall_seconds"] = round(time.perf_counter() - wall_start, 3)
            record["embedding_during_ingest"] = {
                **embed_usage,
                "cny": round(side_cny(EMBED, embed_usage["input_tokens"]), 6),
            }
            answer = await rag.aquery(QUERY, QueryParam(mode="mix", stream=False))
            record["query_answer_preview"] = str(answer)[:1500]
            after = budget.snapshot()
            record["query_llm"] = {
                "calls": after["call_count"] - record["ingest"]["call_count"],
                "prompt_tokens": after["prompt_tokens"] - record["ingest"]["prompt_tokens"],
                "completion_tokens": after["completion_tokens"] - record["ingest"]["completion_tokens"],
                "cny": round(after["cny"] - record["ingest"]["cny"], 6),
            }
            record["llm_total"] = after
            record["embedding_total"] = {
                **embed_usage,
                "cny": round(side_cny(EMBED, embed_usage["input_tokens"]), 6),
            }
            record["rerank_total"] = {
                **rerank_usage,
                "cny": round(side_cny(RERANK, rerank_usage["tokens"]), 6),
            }
            record["status"] = "complete"
            record["wall_seconds"] = round(time.perf_counter() - wall_start, 3)
            return 0
        except Exception as exc:
            record["status"] = "stopped"
            record["error_type"] = type(exc).__name__
            record["error"] = redact(
                "".join(traceback.format_exception_only(type(exc), exc)), secrets,
            )[:800]
            record["llm_total"] = budget.snapshot()
            record["embedding_total"] = {
                **embed_usage,
                "cny": round(side_cny(EMBED, embed_usage["input_tokens"]), 6),
            }
            record["rerank_total"] = {
                **rerank_usage,
                "cny": round(side_cny(RERANK, rerank_usage["tokens"]), 6),
            }
            record["wall_seconds"] = round(time.perf_counter() - wall_start, 3)
            print(record["error"], file=sys.stderr, flush=True)
            return 1
        finally:
            try:
                await rag.finalize_storages()
            except Exception as exc:
                record["finalize_error"] = redact(f"{type(exc).__name__}: {exc}", secrets)[:400]
            chars = max(1, record["extracted_chars"])
            total = record.get("llm_total") or budget.snapshot()
            record["per_1k_chars"] = {
                "llm_cny": round(float(total["cny"]) / chars * 1000, 6),
                "llm_tokens": round(int(total["total_tokens"]) / chars * 1000, 2),
            }
            _write(args.output / "dry_run.json", record)
            manifest = {
                "dry_run_sha256": sha256((args.output / "dry_run.json").read_bytes()).hexdigest(),
                "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "pdf_sha256": record["pdf_sha256"],
            }
            _write(args.output / "manifest.json", manifest)
            print(f"DRY_RUN_DONE status={record['status']} cny={total['cny']}", flush=True)


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--budget-cny", type=float, default=6.0)
    args = parser.parse_args()
    if not args.pdf.is_file():
        raise SystemExit(f"PDF not found: {args.pdf}")
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
