"""Local and remote evaluation receipts. Scoring stays on the machine that ran the command."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import secrets
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from deltarag import __version__
from deltarag.cli.errors import CliError
from deltarag.engine.benchmark_metrics import mrr_at_k, ndcg_at_k, recall_at_k

_RECEIPT_FIELDS = (
    "schema_version", "package_version", "server_version", "corpus_sha256", "questions_sha256",
    "parser", "chunking", "embedding", "reranker", "retrieval", "metrics", "evidence",
    "seed", "environment", "limits", "run_id",
)


def run_eval(record: dict, args) -> dict[str, Any]:
    corpus = Path(args.corpus).expanduser().resolve()
    questions_path = Path(args.questions).expanduser().resolve()
    manifest, documents = _load_corpus(corpus)
    questions = _load_questions(questions_path)
    corpus_sha = _sha256(manifest.read_bytes() + b"\n" + _file_bytes(corpus, documents))
    questions_sha = _sha256(questions_path.read_bytes())
    if record.get("kind") == "remote":
        return _remote(record, args, corpus, documents, questions, corpus_sha, questions_sha)
    return asyncio.run(_local(
        args, corpus, documents, questions, corpus_sha, questions_sha,
    ))


def _remote(record, args, corpus: Path, documents, questions, corpus_sha: str, questions_sha: str) -> dict[str, Any]:
    from deltarag.cli.remote import client_for

    if not sys.stdin.isatty() and os.environ.get("DELTARAG_EVAL_UPLOAD") != "1":
        raise CliError(
            "invalid_argument",
            "Remote eval uploads the corpus. Set DELTARAG_EVAL_UPLOAD=1 to confirm.",
        )
    client = client_for(record)
    health = client.call("GET", "/api/v1/system/health")
    server_version = str(health.get("version") or "")
    name = (args.keep_collection or "").strip() or f"eval-{secrets.token_hex(4)}"
    created = not bool((args.keep_collection or "").strip())
    try:
        try:
            client.call("POST", "/api/v1/tools/collections", body={"name": name, "description": "eval"})
        except CliError as exc:
            if exc.code != "conflict":
                raise
        _upload(client, name, corpus, documents)
        hits = [_remote_hits(client, name, item, args.top_k) for item in questions]
        receipt = _receipt(
            args, questions, hits, corpus_sha, questions_sha, server_version,
            _profile_from_health(health),
        )
    except Exception as exc:
        _write(args.output, {"ok": False, "incomplete": True, "collection": name, "host": client.host})
        if isinstance(exc, CliError):
            raise CliError("partial", exc.message) from exc
        raise CliError("partial", "Remote eval stopped before a complete receipt.") from exc
    finally:
        if created:
            try:
                client.call("DELETE", "/api/v1/tools/collections", params={"name": name})
            except CliError:
                pass
    _write(args.output, receipt)
    return receipt


def _upload(client, name: str, corpus: Path, documents: list[dict]) -> None:
    for document in documents:
        for version in document["versions"]:
            text = (corpus / version["path"]).read_text(encoding="utf-8")
            body = {
                "collection": name,
                "external_id": document["external_id"],
                "content": text,
                "source_format": "md",
            }
            if version.get("valid_from"):
                body["valid_from"] = version["valid_from"]
            client.call("POST", "/api/v1/tools/ingest-text", body=body)


def _remote_hits(client, name: str, question: dict, top_k: int) -> list[dict]:
    body: dict[str, Any] = {"collection": name, "query": question["query"], "top_k": top_k}
    if question.get("at_time"):
        body["at_time"] = question["at_time"]
        payload = client.call("POST", "/api/v1/tools/time-travel", body=body)
    else:
        payload = client.call("POST", "/api/v1/tools/search", body=body)
    return list(payload.get("results") or [])


async def _local(args, corpus, documents, questions, corpus_sha: str, questions_sha: str) -> dict[str, Any]:
    from deltarag.config import load_config
    from deltarag.engine.service import DeltaRAGService
    from deltarag.storage.tenant_context import tenant_scope

    root = _eval_directory((args.keep_home or "").strip())
    cfg = load_config(apply_demo_lockdown=False)
    root.mkdir(parents=True, exist_ok=True)
    (root / "blobs").mkdir(exist_ok=True)
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(root / "deltarag.db")
    cfg.storage.cas_dir = str(root / "blobs")
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        with tenant_scope("default"):
            await service.ensure_collection("eval")
            for document in documents:
                for version in document["versions"]:
                    text = (corpus / version["path"]).read_text(encoding="utf-8")
                    valid_from = None
                    if version.get("valid_from"):
                        valid_from = datetime.fromisoformat(version["valid_from"])
                    await service.upsert_text(
                        collection_name="eval",
                        external_id=document["external_id"],
                        text_content=text,
                        source_format="md",
                        valid_from=valid_from,
                    )
            hits = []
            for question in questions:
                found = await service.search(
                    collection_name="eval",
                    query=question["query"],
                    top_k=args.top_k,
                    temporal_mode="point_in_time" if question.get("at_time") else "latest",
                    at_time=datetime.fromisoformat(question["at_time"]) if question.get("at_time") else None,
                )
                hits.append([
                    {
                        "external_id": hit.chunk.external_id,
                        "lineage_id": hit.chunk.lineage_id,
                        "version": hit.chunk.version,
                        "section": hit.chunk.section_path,
                        "page": hit.chunk.page_num,
                        "text": hit.chunk.text_content or "",
                    }
                    for hit in found.hits
                ])
        receipt = _receipt(args, questions, hits, corpus_sha, questions_sha, __version__, _profile(cfg))
    finally:
        await service.stop()
        if not (args.keep_home or "").strip():
            _remove_tree(root)
    _write(args.output, receipt)
    return receipt


def _eval_directory(keep: str) -> Path:
    """Evaluation deletes the benchmark tenant on startup, so it cannot open the user's home."""
    if not keep:
        return Path(tempfile.mkdtemp(prefix="deltarag-eval-"))
    from deltarag.cli.context import home_root

    root = Path(keep).expanduser().resolve()
    if root == home_root().resolve() or root == Path.home().resolve():
        raise CliError(
            "invalid_argument",
            "Evaluation needs an empty directory. It will not use the DeltaRAG home.",
        )
    if (root / "deltarag.db").is_file():
        raise CliError(
            "invalid_argument",
            "Evaluation needs an empty directory. This one already has a database.",
        )
    return root


def _profile(cfg) -> dict[str, Any]:
    embedding = cfg.models.embedding
    reranker = cfg.models.reranker
    return {
        "parser": cfg.parser.backend,
        "chunking": {
            "min_text_chunk_chars": cfg.parser.min_text_chunk_chars,
            "max_text_chunk_chars": cfg.parser.max_text_chunk_chars,
        },
        "embedding": {
            "provider": embedding.provider,
            "model": embedding.model,
            "dimensions": embedding.dimensions,
            "mock": embedding.provider == "mock",
        },
        "reranker": {
            "provider": reranker.provider,
            "model": reranker.model,
            "top_n_candidates": getattr(reranker, "top_n_candidates", None),
        },
        "storage_backend": cfg.storage.backend,
        "deterministic": embedding.provider == "mock" and reranker.provider == "none" and cfg.storage.backend == "sqlite",
    }


def _profile_from_health(health: dict) -> dict[str, Any]:
    return {
        "parser": health.get("parser_backend") or "",
        "chunking": {},
        "embedding": {"provider": "", "model": "", "dimensions": health.get("embedding_dim"), "mock": False},
        "reranker": {"provider": "", "model": "", "top_n_candidates": None},
        "storage_backend": health.get("storage_backend") or "",
        "deterministic": False,
    }


def _receipt(args, questions, hits, corpus_sha, questions_sha, server_version: str, profile: dict) -> dict[str, Any]:
    k = args.top_k
    evidence = []
    ndcgs = []
    mrrs = []
    recalls = []
    evidence_hits = 0
    for question, ranked in zip(questions, hits, strict=True):
        qrels = {
            item["external_id"]: int(item.get("grade") or 1)
            for item in question["relevant"]
            if item.get("external_id")
        }
        ids = [str(item.get("external_id") or "") for item in ranked]
        ndcgs.append(ndcg_at_k(ids, qrels, k))
        mrrs.append(mrr_at_k(ids, qrels, k))
        recalls.append(recall_at_k(ids, qrels, k))
        matched = _evidence_hit(question["relevant"], ranked[:k])
        evidence_hits += int(matched is not None)
        top = matched or (ranked[0] if ranked else {})
        evidence.append({
            "id": question["id"],
            "hit": matched is not None,
            "lineage_id": top.get("lineage_id", ""),
            "version": top.get("version"),
            "section_path": top.get("section") or top.get("section_path") or "",
            "page": top.get("page") or top.get("page_num"),
        })
    count = len(questions)
    reason = "" if profile["deterministic"] else "The embedding or rerank provider is external."
    metrics = {
        f"ndcg@{k}": _mean(ndcgs),
        f"mrr@{k}": _mean(mrrs),
        f"recall@{k}": _mean(recalls),
        "evidence_hit_rate": (evidence_hits / count) if count else None,
    }
    if not count:
        metrics["evidence_hit_rate_reason"] = "No questions."
    same = server_version == __version__
    receipt = {
        "ok": True,
        "incomplete": False,
        "schema_version": 1,
        "package_version": __version__,
        "server_version": server_version or None,
        "corpus_sha256": corpus_sha,
        "questions_sha256": questions_sha,
        "parser": profile["parser"],
        "chunking": profile["chunking"],
        "embedding": profile["embedding"],
        "reranker": profile["reranker"],
        "retrieval": {"top_k": k, "fusion_mode": "default", "latency_mode": "accurate", "tree_boost": True, "temporal_mode": "latest"},
        "metrics": metrics,
        "evidence": evidence,
        "seed": "deterministic" if profile["deterministic"] and not args.seed else (args.seed or "unspecified"),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "storage_backend": profile["storage_backend"],
            "pythonhashseed": os.environ.get("PYTHONHASHSEED", ""),
            "same_engine": same,
        },
        "limits": {"deterministic": profile["deterministic"], "reason": reason},
        "run_id": hashlib.sha256(
            f"{corpus_sha}:{questions_sha}:{__version__}:{server_version}".encode()
        ).hexdigest()[:16],
    }
    missing = [field for field in _RECEIPT_FIELDS if field not in receipt]
    if missing:
        raise CliError("invalid_argument", f"The receipt is missing {missing[0]}.")
    return receipt


def _evidence_hit(relevant: list[dict], ranked: list[dict]) -> dict | None:
    for item in ranked:
        for expected in relevant:
            if expected.get("external_id") and item.get("external_id") != expected["external_id"]:
                continue
            if expected.get("version") and int(item.get("version") or 0) != int(expected["version"]):
                continue
            section = expected.get("section_path")
            if section and section not in str(item.get("section") or item.get("section_path") or ""):
                continue
            page = expected.get("page")
            if page and page not in {item.get("page"), item.get("page_num")}:
                continue
            return item
    return None


def _load_corpus(corpus: Path) -> tuple[Path, list[dict]]:
    manifest = corpus / "manifest.json"
    if not manifest.is_file():
        raise CliError("not_found", "The corpus needs manifest.json.")
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CliError("invalid_argument", "manifest.json is not JSON.") from exc
    documents = []
    for item in raw.get("documents") or []:
        versions = []
        for version in item.get("versions") or []:
            if isinstance(version, str):
                versions.append({"path": version, "valid_from": ""})
            elif isinstance(version, dict) and version.get("path"):
                versions.append({"path": version["path"], "valid_from": version.get("valid_from") or ""})
        if not item.get("external_id") or not versions:
            raise CliError("invalid_argument", "Each corpus document needs an external_id and versions.")
        documents.append({"external_id": item["external_id"], "versions": versions})
    if not documents:
        raise CliError("invalid_argument", "The corpus manifest has no documents.")
    return manifest, documents


def _load_questions(path: Path) -> list[dict]:
    if not path.is_file():
        raise CliError("not_found", f"{path} does not exist.")
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        relevant = item.get("relevant") or []
        if isinstance(relevant, str):
            relevant = [{"external_id": relevant}]
        rows.append({
            "id": str(item.get("id") or len(rows) + 1),
            "query": str(item.get("query") or ""),
            "relevant": relevant,
            "at_time": item.get("at_time") or "",
        })
    return rows


def _file_bytes(corpus: Path, documents: list[dict]) -> bytes:
    chunks = []
    for document in documents:
        for version in document["versions"]:
            chunks.append((corpus / version["path"]).read_bytes())
    return b"\n".join(chunks)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 6)


def _write(path: str, receipt: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


def _remove_tree(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_file() or path.is_symlink():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            path.rmdir()
    root.rmdir()
