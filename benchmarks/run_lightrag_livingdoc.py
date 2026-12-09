"""LightRAG 1.5.8 on the frozen LivingDocBench v1 pairs.

For each verified pair the runner inserts version 1, calls the official
document delete, then inserts version 2. Token counts are priced with the
Exp 5 DashScope card. Bitemporal and cross-version questions are recorded
as not applicable and do not call the model. Anti-ghost questions check
whether the version-1 anchor survives the delete.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import logging
import sys
import time
import traceback
from importlib.metadata import version as pkg_version
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
BENCH = Path(__file__).resolve().parent
for path in (REPO, BENCH):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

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
    PRICE_SOURCE,
    RERANK,
    TEMPERATURE,
    llm_budget,
    redact,
    side_cny,
)
from lightrag_livingdoc import NOT_APPLICABLE, contains_anchor, phase_delta, verified_pairs
from run_lightrag_dry import _embed_texts, _rerank, _role_keys, _write

DATASET = REPO / "benchmarks/datasets"
CATALOG = REPO / "benchmarks/fixtures/livingdocbench-v1-catalog.json"
QUERIES = REPO / "benchmarks/fixtures/exp5-livingdoc-queries.json"
DEFAULT_WORK = Path(
    "/Users/cary/Desktop/Fun/deltarag-baselines/workspaces/lightrag-livingdoc-v1-dashscope"
)
DEFAULT_OUT = REPO / "benchmarks/evidence/exp-baselines-lightrag-2026-12-09"
DEFAULT_SETTINGS = REPO / "data/deltarag.db"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_state(path: Path) -> dict:
    if path.is_file():
        return json.loads(path.read_text())
    return {"documents": {}, "queries": []}


def _restore_budget(budget, state: dict, jsonl_path: Path) -> None:
    prompt = completion = calls = 0
    for info in state.get("documents", {}).values():
        for phase in info.get("phases", []):
            prompt += int(phase.get("prompt_tokens") or 0)
            completion += int(phase.get("completion_tokens") or 0)
            calls += int(phase.get("calls") or 0)
    for phase in state.get("sunk", []):
        prompt += int(phase.get("prompt_tokens") or 0)
        completion += int(phase.get("completion_tokens") or 0)
        calls += int(phase.get("calls") or 0)
    if jsonl_path.is_file():
        for line in jsonl_path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            prompt += int(row.get("prompt_tokens") or 0)
            completion += int(row.get("completion_tokens") or 0)
            calls += int(row.get("calls") or 0)
    budget.prompt_tokens = prompt
    budget.completion_tokens = completion
    budget.call_count = calls


async def _insert(rag, doc_id: str, rev: dict, snap) -> dict:
    version = rev["version"]
    label = f"{doc_id}-v{version}"
    pdf = DATASET / rev["path"]
    digest = _sha256(pdf)
    if digest != rev["sha256"]:
        raise RuntimeError(f"SHA-256 mismatch for {rev['path']}")
    text = extract_pdf_text(pdf.read_bytes(), file_path=pdf.name)
    started = time.perf_counter()
    before = snap()
    deleted = await rag.adelete_by_doc_id(label)
    if deleted.status not in {"success", "not_found"}:
        raise RuntimeError(f"could not clear {label} before insert: {deleted.status}")
    print(f"insert {label} chars={len(text)}", flush=True)
    await rag.ainsert(text, ids=label, file_paths=rev["path"])
    inserted = {
        "phase": f"insert_v{version}",
        "doc_id": doc_id,
        "pages": rev["pages"],
        "chars": len(text),
        "sha256": digest,
        **phase_delta(before, snap(), time.perf_counter() - started),
    }
    print(f"inserted {label} calls={inserted['calls']} cny={inserted['cny']}", flush=True)
    return inserted


def _context_text(raw: dict) -> str:
    data = raw.get("data")
    if not isinstance(data, dict):
        return ""
    body = {key: value for key, value in data.items() if key != "llm_response"}
    return json.dumps(body, ensure_ascii=False, default=str)


async def _run(args: argparse.Namespace) -> int:
    keys = _role_keys(args.settings)
    secrets = list(keys.values())
    catalog = json.loads(CATALOG.read_text())
    fixture = json.loads(QUERIES.read_text())
    docs = verified_pairs(catalog)
    queries = fixture["queries"]
    if len(docs) != 5 or len(queries) != 72:
        raise SystemExit(f"expected 5 verified pairs and 72 queries, got {len(docs)} and {len(queries)}")
    pages = sum(rev["pages"] for doc in docs for rev in doc["versions"])
    if pages != 441:
        raise SystemExit(f"expected 441 pages across both versions, got {pages}")

    args.output.mkdir(parents=True, exist_ok=True)
    state_path = args.output / "state.json"
    state = _load_state(state_path)
    jsonl_path = args.output / "per_query.jsonl"
    done_queries = {row["id"] for row in state["queries"]}
    budget = llm_budget(args.budget_cny)
    _restore_budget(budget, state, jsonl_path)
    embed_usage = {"calls": 0, "input_tokens": 0}
    rerank_usage = {"calls": 0, "tokens": 0}
    record: dict = {
        "protocol": "lightrag-livingdoc-v1-1",
        "status": "running",
        "lightrag": pkg_version("lightrag-hku"),
        "documents": [doc["doc_id"] for doc in docs],
        "pages_both_versions": pages,
        "llm": {
            "provider": "dashscope",
            "base_url": CHAT_ENDPOINT,
            "model": LLM,
            "temperature": TEMPERATURE,
            "enable_thinking": ENABLE_THINKING,
            "price_source": PRICE_SOURCE,
        },
        "embedding": {"model": EMBED, "dimensions": EMBED_DIM},
        "rerank": {"model": RERANK},
        "budget_cny": args.budget_cny,
        "phases": [],
        "not_applicable": NOT_APPLICABLE,
    }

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

    def snap() -> dict:
        return budget.snapshot()

    args.work.mkdir(parents=True, exist_ok=True)
    exit_code = 0
    async with httpx.AsyncClient(timeout=120, trust_env=True) as client:
        async def embed(texts: list[str], **_kwargs):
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
                embedding_dim=EMBED_DIM, func=embed, max_token_size=8192, model_name=EMBED,
            ),
            embedding_func_max_async=2,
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
            for doc in docs:
                doc_id = doc["doc_id"]
                info = state["documents"].setdefault(doc_id, {"status": "partial", "phases": []})
                if info.get("status") == "complete":
                    print(f"skip {doc_id}", flush=True)
                    continue
                have = {phase["phase"] for phase in info["phases"]}
                versions = {rev["version"]: rev for rev in doc["versions"]}
                if "insert_v1" not in have:
                    info["phases"].append(await _insert(rag, doc_id, versions[1], snap))
                    _write(state_path, state)
                if "delete_v1" not in have:
                    started = time.perf_counter()
                    before = snap()
                    deleted = await rag.adelete_by_doc_id(f"{doc_id}-v1")
                    deletion = {
                        "phase": "delete_v1",
                        "doc_id": doc_id,
                        "status": deleted.status,
                        "message": deleted.message[:400],
                        **phase_delta(before, snap(), time.perf_counter() - started),
                    }
                    info["phases"].append(deletion)
                    _write(state_path, state)
                    print(f"delete {doc_id}-v1 status={deleted.status} cny={deletion['cny']}", flush=True)
                    if deleted.status != "success":
                        raise RuntimeError(f"official delete failed for {doc_id}: {deleted.status}")
                if "insert_v2" not in have:
                    info["phases"].append(await _insert(rag, doc_id, versions[2], snap))
                    _write(state_path, state)
                info["status"] = "complete"
                _write(state_path, state)

            for query in queries:
                if query["id"] in done_queries:
                    continue
                category = query["category"]
                if category in NOT_APPLICABLE:
                    row = {
                        "id": query["id"],
                        "category": category,
                        "status": "not_applicable",
                        "reason": NOT_APPLICABLE[category],
                        "calls": 0,
                        "cny": 0,
                    }
                else:
                    before = snap()
                    started = time.perf_counter()
                    result = await rag.aquery_llm(query["query"], QueryParam(mode="mix", stream=False))
                    answer = str((result.get("llm_response") or {}).get("content") or "")
                    context = _context_text(result)
                    spent = phase_delta(before, snap(), time.perf_counter() - started)
                    row = {
                        "id": query["id"],
                        "category": category,
                        "gold_doc_id": query["gold_doc_id"],
                        "gold_version": query["gold_version"],
                        "status": result.get("status"),
                        "anchor_in_answer": contains_anchor(answer, query["gold_anchor_text"]),
                        "answer_preview": answer[:800],
                        **spent,
                    }
                    if category == "anti_ghost_trap":
                        row["ghost_in_answer"] = contains_anchor(answer, query["forbidden_v1_anchor"])
                        row["ghost_in_context"] = contains_anchor(context, query["forbidden_v1_anchor"])
                with jsonl_path.open("a") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                state["queries"].append({"id": query["id"]})
                done_queries.add(query["id"])
                _write(state_path, state)
                print(f"query {query['id']} {row['status']}", flush=True)
            record["status"] = "complete"
        except Exception as exc:
            exit_code = 1
            record["status"] = "stopped"
            record["error_type"] = type(exc).__name__
            record["error"] = redact(
                "".join(traceback.format_exception_only(type(exc), exc)), secrets,
            )[:800]
            print(record["error"], file=sys.stderr, flush=True)
        finally:
            try:
                await rag.finalize_storages()
            except Exception as exc:
                record["finalize_error"] = redact(f"{type(exc).__name__}: {exc}", secrets)[:400]
            rows = []
            if jsonl_path.is_file():
                rows = [json.loads(line) for line in jsonl_path.read_text().splitlines() if line.strip()]
                with gzip.open(args.output / "per_query.jsonl.gz", "wt") as handle:
                    for row in rows:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            ghosts = [row for row in rows if row.get("category") == "anti_ghost_trap"]
            record["phases"] = [
                phase
                for info in state.get("documents", {}).values()
                for phase in info.get("phases", [])
            ]
            record["llm_total"] = budget.snapshot()
            record["embedding_total"] = {
                **embed_usage, "cny": round(side_cny(EMBED, embed_usage["input_tokens"]), 6),
            }
            record["rerank_total"] = {
                **rerank_usage, "cny": round(side_cny(RERANK, rerank_usage["tokens"]), 6),
            }
            record["query_counts"] = {
                "rows": len(rows),
                "not_applicable": sum(row["status"] == "not_applicable" for row in rows),
                "anchor_in_answer": sum(bool(row.get("anchor_in_answer")) for row in rows),
                "anchor_checked": sum("anchor_in_answer" in row for row in rows),
                "ghost_in_answer": sum(bool(row.get("ghost_in_answer")) for row in ghosts),
                "ghost_in_context": sum(bool(row.get("ghost_in_context")) for row in ghosts),
                "ghost_checked": len(ghosts),
            }
            record["catalog_cny"] = round(
                float(record["llm_total"]["cny"])
                + float(record["embedding_total"]["cny"])
                + float(record["rerank_total"]["cny"]),
                6,
            )
            _write(args.output / "summary.json", record)
            manifest = {
                "summary_sha256": hashlib.sha256((args.output / "summary.json").read_bytes()).hexdigest(),
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "catalog_sha256": hashlib.sha256(CATALOG.read_bytes()).hexdigest(),
                "queries_sha256": hashlib.sha256(QUERIES.read_bytes()).hexdigest(),
                "lightrag": record["lightrag"],
            }
            _write(args.output / "manifest.json", manifest)
            print(
                f"LIVINGDOC_DONE status={record['status']} cny={record['catalog_cny']}",
                flush=True,
            )
    return exit_code


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--budget-cny", type=float, default=40.0)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
