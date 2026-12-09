"""Official PageIndex 0.8.8 on the frozen Exp 5 PDFs and questions.

Local mode, same DashScope model as Exp 5. The PDF's own outline builds the
tree; the model writes summaries and answers. Temperature is 0 and thinking
is off, matching Exp 5. Summary concurrency is 4 so the account is not hit
with the client's default of 128 simultaneous calls.

Current questions see version 2 only, as Exp 5's main PageIndex arm did.
Each anti-ghost question is asked a second time with both versions visible.
Bitemporal questions are not sent.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import time
import traceback
from importlib.metadata import version as pkg_version
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BENCH = Path(__file__).resolve().parent
for path in (REPO, BENCH):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from lightrag_budget import (
    CHAT_ENDPOINT,
    EMBED,
    LLM,
    PRICE_SOURCE,
    RERANK,
    cny_from_tokens,
    llm_budget,
    redact,
)
from lightrag_livingdoc import contains_anchor, verified_pairs
from pageindex_official import (
    citations,
    page_hit,
    section_for_page,
    section_hit,
    unique_pages,
    usage_charge,
)
from run_lightrag_dry import _role_keys, _write

DATASET = REPO / "benchmarks/datasets"
CATALOG = REPO / "benchmarks/fixtures/livingdocbench-v1-catalog.json"
QUERIES = REPO / "benchmarks/fixtures/exp5-livingdoc-queries.json"
DEFAULT_STORE = Path("/Users/cary/Desktop/Fun/deltarag-baselines/workspaces/pageindex-exp5")
DEFAULT_OUT = REPO / "benchmarks/evidence/exp-baselines-pageindex-2026-12-09"
DEFAULT_SETTINGS = REPO / "data/deltarag.db"
MODEL = LLM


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


def _charge(budget, prompt: int, completion: int, calls: int) -> None:
    prompt, completion, calls = int(prompt), int(completion), int(calls)
    if prompt == 0 and completion == 0 and calls == 0:
        return
    budget.add(prompt, completion)
    if calls > 1:
        budget.call_count += calls - 1


def _rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _seed_budget(budget, documents: dict, rows: list[dict]) -> None:
    """Replay official usage already written to disk. The LiteLLM callback
    under-counted async index calls, so it is not the ledger."""
    for entry in documents.values():
        prompt, completion, calls = usage_charge(entry.get("reported_usage"))
        if prompt or completion:
            _charge(budget, prompt, completion, calls or int(entry.get("calls") or 1))
            entry["prompt_tokens"] = prompt
            entry["completion_tokens"] = completion
            entry["cny"] = round(cny_from_tokens(
                prompt, completion,
                prompt_per_million=budget.prompt_per_million,
                completion_per_million=budget.completion_per_million,
            ), 6)
        elif entry.get("prompt_tokens") or entry.get("completion_tokens"):
            _charge(
                budget,
                int(entry.get("prompt_tokens") or 0),
                int(entry.get("completion_tokens") or 0),
                int(entry.get("calls") or 1),
            )
    for row in rows:
        if row.get("status") == "not_applicable":
            continue
        _charge(
            budget,
            int(row.get("prompt_tokens") or 0),
            int(row.get("completion_tokens") or 0),
            int(row.get("calls") or 0),
        )
        _charge(
            budget,
            int(row.get("mixed_prompt_tokens") or 0),
            int(row.get("mixed_completion_tokens") or 0),
            int(row.get("mixed_calls") or 0),
        )


def _answer_text(result) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        choices = result.get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            return str(message.get("content") or "")
        return str(result.get("answer") or result.get("content") or "")
    return str(getattr(result, "content", "") or result)


def _run(args: argparse.Namespace) -> int:
    from pageindex import PageIndexClient

    keys = _role_keys(args.settings)
    secrets = list(keys.values())
    os.environ["OPENAI_API_KEY"] = keys["llm"]
    os.environ["OPENAI_BASE_URL"] = CHAT_ENDPOINT
    catalog = json.loads(CATALOG.read_text())
    fixture = json.loads(QUERIES.read_text())
    docs = verified_pairs(catalog)
    queries = fixture["queries"]
    if args.dry_run:
        docs = [doc for doc in docs if doc["doc_id"] == "colpali"]
        queries = [query for query in queries if query.get("gold_doc_id") == "colpali"][:1]
    args.output.mkdir(parents=True, exist_ok=True)
    state_path = args.output / "state.json"
    state = _load_state(state_path)
    jsonl_path = args.output / "per_query.jsonl"
    kept_rows = [
        row for row in _rows(jsonl_path)
        if row.get("status") == "not_applicable" or row.get("prompt_tokens") or row.get("completion_tokens")
    ]
    if jsonl_path.is_file() and len(kept_rows) != len(_rows(jsonl_path)):
        jsonl_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in kept_rows))
    done = {row["id"] for row in kept_rows}
    budget = llm_budget(args.budget_cny)
    _seed_budget(budget, state["documents"], kept_rows)
    index_backend = {
        "api_key": keys["llm"],
        "api_base": CHAT_ENDPOINT,
        "temperature": 0,
        "extra_body": {"enable_thinking": False},
    }
    # Chat forwards temperature through ModelSettings. Putting it in
    # chat_backend as well makes LiteLLM receive the keyword twice.
    chat_backend = {"api_key": keys["llm"], "api_base": CHAT_ENDPOINT}
    client = PageIndexClient(
        index_model=MODEL,
        chat_model=MODEL,
        storage_path=str(args.store),
        index_backend=index_backend,
        chat_backend=chat_backend,
        summary_concurrency=4,
    )
    # chat() cites by injecting a prompt and does not accept temperature.
    # The completions method does, and it is what chat() calls underneath.
    _completions = client.chat_completions

    def _completions_at_zero(*args, **kwargs):
        kwargs["temperature"] = 0
        return _completions(*args, **kwargs)

    client.chat_completions = _completions_at_zero
    record: dict = {
        "protocol": "pageindex-official-exp5-1",
        "status": "running",
        "dry_run": args.dry_run,
        "pageindex": pkg_version("pageindex"),
        "model": MODEL,
        "temperature": 0,
        "enable_thinking": False,
        "summary_concurrency": 4,
        "price_source": PRICE_SOURCE,
        "pinned_with": {"embedding": EMBED, "rerank": RERANK, "note": "PageIndex local mode does not call them"},
        "budget_cny": args.budget_cny,
    }
    exit_code = 0
    try:
        indexed = state["documents"]
        for doc in docs:
            for rev in doc["versions"]:
                if args.dry_run and rev["version"] != 2:
                    continue
                label = f"{doc['doc_id']}-v{rev['version']}"
                if indexed.get(label, {}).get("doc_id"):
                    print(f"skip {label}", flush=True)
                    continue
                if budget.exceeded():
                    raise RuntimeError(f"CNY budget {budget.cap_cny:.2f} reached before {label}")
                pdf = DATASET / rev["path"]
                digest = _sha256(pdf)
                if digest != rev["sha256"]:
                    raise RuntimeError(f"SHA-256 mismatch for {rev['path']}")
                started = time.perf_counter()
                print(f"index {label}", flush=True)
                seen = {"calls": 0}
                import pageindex.utils as pageindex_utils

                original_add = pageindex_utils._add_usage

                def _count_usage(response, _add=original_add, _seen=seen):
                    _add(response)
                    counted = getattr(response, "usage", None)
                    prompt = getattr(counted, "prompt_tokens", 0) or 0
                    completion = getattr(counted, "completion_tokens", 0) or 0
                    if prompt or completion:
                        _seen["calls"] += 1

                pageindex_utils._add_usage = _count_usage
                try:
                    submitted = client.submit_document(str(pdf))
                finally:
                    pageindex_utils._add_usage = original_add
                prompt, completion, _objects = usage_charge(submitted.get("usage"))
                if prompt == 0 and completion == 0:
                    raise RuntimeError(f"index {label} returned no usage")
                calls = seen["calls"] or _objects
                _charge(budget, prompt, completion, calls)
                entry = {
                    "label": label,
                    "doc_id": submitted.get("doc_id"),
                    "path": rev["path"],
                    "pages": rev["pages"],
                    "sha256": digest,
                    "calls": calls,
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "cny": round(cny_from_tokens(
                        prompt, completion,
                        prompt_per_million=budget.prompt_per_million,
                        completion_per_million=budget.completion_per_million,
                    ), 6),
                    "wall_seconds": round(time.perf_counter() - started, 3),
                    "reported_usage": submitted.get("usage"),
                }
                indexed[label] = entry
                state["llm_calls"] = budget.call_count
                state["prompt_tokens"] = budget.prompt_tokens
                state["completion_tokens"] = budget.completion_tokens
                _write(state_path, state)
                print(f"indexed {label} calls={entry['calls']} cny={entry['cny']}", flush=True)

        def ids_for(doc_id: str, versions: tuple[int, ...]) -> list[str]:
            found = []
            for version in versions:
                item = indexed.get(f"{doc_id}-v{version}")
                if item and item.get("doc_id"):
                    found.append(item["doc_id"])
            return found

        for query in queries:
            if query["id"] in done:
                continue
            category = query["category"]
            if category == "bitemporal_pit":
                row = {"id": query["id"], "category": category, "status": "not_applicable",
                       "reason": "local PageIndex has no valid_time x tx_time argument", "cny": 0}
            else:
                if category == "cross_version_diff":
                    doc_ids = ids_for(query["gold_doc_id"], (1, 2))
                    ask = query["query"]
                elif category == "multi_doc_corpus":
                    doc_ids = [item["doc_id"] for key, item in indexed.items() if key.endswith("-v2")]
                    ask = query["query"]
                else:
                    doc_ids = ids_for(query["gold_doc_id"], (2,))
                    ask = query["query"]
                if not doc_ids:
                    raise RuntimeError(f"no indexed document for {query['id']}")
                started = time.perf_counter()
                result = client.chat(
                    ask, doc_id=doc_ids if len(doc_ids) > 1 else doc_ids[0],
                    citations=True, protocol="chat_completions",
                    extra_body={"enable_thinking": False},
                )
                answer = _answer_text(result)
                prompt, completion, calls = usage_charge(result.get("usage") if isinstance(result, dict) else None)
                if prompt == 0 and completion == 0:
                    raise RuntimeError(f"query {query['id']} returned no usage")
                _charge(budget, prompt, completion, calls)
                cites = citations(answer)
                name = Path(indexed[f"{query['gold_doc_id']}-v2"]["path"]).name
                tree = client.get_document_structure(indexed[f"{query['gold_doc_id']}-v2"]["doc_id"])
                row = {
                    "id": query["id"], "category": category, "status": "answered",
                    "doc_ids": doc_ids, "page_hit": page_hit(cites, name, query["gold_pages"]),
                    "section_hit": section_hit(cites, name, tree, query["gold_section_prefix"]),
                    "section_titles": [section_for_page(tree, page) for page in unique_pages(cites, name)],
                    "anchor_in_answer": contains_anchor(answer, query["gold_anchor_text"]),
                    "calls": calls,
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "cny": round(cny_from_tokens(
                        prompt, completion,
                        prompt_per_million=budget.prompt_per_million,
                        completion_per_million=budget.completion_per_million,
                    ), 6),
                    "wall_seconds": round(time.perf_counter() - started, 3),
                    "answer_preview": answer[:800],
                }
                if category == "anti_ghost_trap":
                    row["ghost_in_answer"] = contains_anchor(answer, query["forbidden_v1_anchor"])
                    both = ids_for(query["gold_doc_id"], (1, 2))
                    mixed = client.chat(
                        query["query"] + " Use the latest operative edition.",
                        doc_id=both, citations=True, protocol="chat_completions",
                        extra_body={"enable_thinking": False},
                    )
                    mixed_answer = _answer_text(mixed)
                    mixed_prompt, mixed_completion, mixed_calls = usage_charge(
                        mixed.get("usage") if isinstance(mixed, dict) else None
                    )
                    if mixed_prompt == 0 and mixed_completion == 0:
                        raise RuntimeError(f"query {query['id']} mixed view returned no usage")
                    _charge(budget, mixed_prompt, mixed_completion, mixed_calls)
                    row["mixed_ghost_in_answer"] = contains_anchor(
                        mixed_answer, query["forbidden_v1_anchor"],
                    )
                    row["mixed_calls"] = mixed_calls
                    row["mixed_prompt_tokens"] = mixed_prompt
                    row["mixed_completion_tokens"] = mixed_completion
                    row["mixed_cny"] = round(cny_from_tokens(
                        mixed_prompt, mixed_completion,
                        prompt_per_million=budget.prompt_per_million,
                        completion_per_million=budget.completion_per_million,
                    ), 6)
                    row["mixed_preview"] = mixed_answer[:400]
            with jsonl_path.open("a") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            state["queries"].append({"id": query["id"]})
            state["llm_calls"] = budget.call_count
            state["prompt_tokens"] = budget.prompt_tokens
            state["completion_tokens"] = budget.completion_tokens
            done.add(query["id"])
            _write(state_path, state)
            print(f"query {query['id']} {row['status']} cny={row.get('cny', 0)}", flush=True)
        record["status"] = "complete"
    except Exception as exc:
        exit_code = 1
        record["status"] = "stopped"
        record["error_type"] = type(exc).__name__
        record["error"] = redact("".join(traceback.format_exception_only(type(exc), exc)), secrets)[:800]
        print(record["error"], file=sys.stderr, flush=True)
    finally:
        rows = []
        if jsonl_path.is_file():
            rows = [json.loads(line) for line in jsonl_path.read_text().splitlines() if line.strip()]
            with gzip.open(args.output / "per_query.jsonl.gz", "wt") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        answered = [row for row in rows if row.get("status") == "answered" and "page_hit" in row]
        ghosts = [row for row in rows if row.get("category") == "anti_ghost_trap"]
        record["documents"] = state["documents"]
        record["llm_total"] = budget.snapshot()
        record["query_counts"] = {
            "rows": len(rows),
            "not_applicable": sum(row.get("status") == "not_applicable" for row in rows),
            "page_hit": sum(bool(row.get("page_hit")) for row in answered),
            "section_hit": sum(bool(row.get("section_hit")) for row in answered),
            "answered_scored": len(answered),
            "ghost_in_answer": sum(bool(row.get("ghost_in_answer")) for row in ghosts),
            "mixed_ghost_in_answer": sum(bool(row.get("mixed_ghost_in_answer")) for row in ghosts),
            "ghost_checked": len(ghosts),
        }
        _write(args.output / "summary.json", record)
        manifest = {
            "summary_sha256": hashlib.sha256((args.output / "summary.json").read_bytes()).hexdigest(),
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "pageindex": record["pageindex"],
            "queries_sha256": hashlib.sha256(QUERIES.read_bytes()).hexdigest(),
        }
        _write(args.output / "manifest.json", manifest)
        print(f"PAGEINDEX_DONE status={record['status']} cny={record['llm_total']['cny']}", flush=True)
    return exit_code


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--budget-cny", type=float, default=40.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        args.output = args.output.parent / (args.output.name + "-dry")
        args.store = args.store.parent / (args.store.name + "-dry")
        args.budget_cny = min(args.budget_cny, 6.0)
    raise SystemExit(_run(args))


if __name__ == "__main__":
    main()
