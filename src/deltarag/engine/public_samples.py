"""Import public evaluation samples and offline multi-version examples."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from deltarag.engine.hasher import compute_phash, compute_visual_exact_hash
from deltarag.engine.public_sample_catalog import FILE_BACKED_CATALOG, MISSING_SETUP
from deltarag.engine.sample_download import REMOTE_PACKS, SampleFetchError, fetch_pack, read_cached
from deltarag.models import BBox, DiffReceipt, ParsedUnit
from deltarag.parsers.base import ParseResult
from deltarag.parsers.docling_parser import _build_toc_tree_from_headings
from deltarag.storage.bitemporal import ensure_utc

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

def _datasets_dir() -> Path:
    if override := os.getenv("DELTARAG_SAMPLE_DATASETS_DIR"):
        return Path(override).resolve()
    repo_dir = Path(__file__).resolve().parents[3] / "benchmarks" / "datasets"
    cwd_dir = Path.cwd() / "benchmarks" / "datasets"
    return next((path for path in (repo_dir, cwd_dir) if path.is_dir()), cwd_dir).resolve()


DATASETS_DIR = _datasets_dir()


BUILTIN_SOURCE_URL = "https://github.com/DeltaRAG-Studio/DeltaRAG/blob/main/src/deltarag/engine/public_samples.py"
CATALOG = {
    **FILE_BACKED_CATALOG,
    "dynamic_sla_policy": (
        "企业 SLA 与隐私政策 · 多版本",
        "Enterprise SLA and Privacy Policy · Multi-version",
        "比较服务可用性承诺和隐私条款的历史版本，查看待生效的 SLA。",
        "Compare historical availability commitments and privacy terms, and inspect a scheduled SLA.",
        BUILTIN_SOURCE_URL,
        ["SLA", "Privacy", "Point in time", "Staged"],
    ),
    "dynamic_architecture_rfc": (
        "分布式架构与 API 规范 · 多版本",
        "Distributed Architecture and API Specification · Multi-version",
        "跟踪服务架构、API 契约和文档目录的变更，并查看未变更内容的复用。",
        "Track service architecture, API contracts and outline changes, and inspect reuse of unchanged content.",
        BUILTIN_SOURCE_URL,
        ["Architecture", "API", "Diff", "TOC"],
    ),
}
DATASET_GROUPS = frozenset({"all", "static", "dynamic"})


def _revisions(
    external_id: str,
    title: str,
    shared_sections: str,
    versions: list[tuple[str, str]],
) -> list[dict[str, str]]:
    return [
        {
            "external_id": external_id,
            "title": title,
            "valid_from": date,
            "text": f"{shared_sections}\n\n{revised_sections}",
        }
        for date, revised_sections in versions
    ]


def _sla_policy() -> dict[str, Any]:
    scheduled = (datetime.now(UTC) + timedelta(days=95)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    sla_title = "Northstar Enterprise SLA"
    privacy_title = "Northstar Privacy Policy"
    return {
        "documents": [
            *_revisions(
                "samples/sla-policy/enterprise-sla.md", sla_title,
                "## Scope\nThe enterprise SLA covers the production API and web console. "
                "Sandbox traffic and customer-managed networks are excluded.\n\n"
                "## Measurement\nAvailability is measured per calendar month from synthetic probes "
                "in three regions. Approved maintenance is excluded.",
                [
                    ("2024-01-01", ("## Availability\nThe monthly availability commitment is 99.5%. "
                     "A missed target earns a 5% service credit.")),
                    ("2024-05-01", ("## Availability\nThe monthly availability commitment is 99.9%. "
                     "A missed target earns a 10% service credit.\n\n"
                     "## Incident response\nCritical incidents receive an initial response within 30 minutes.")),
                    (scheduled.isoformat(), ("## Availability\nThe monthly availability commitment is 99.95%. "
                     "A missed target earns a 15% service credit.\n\n"
                     "## Incident response\nCritical incidents receive an initial response within 15 minutes.")),
                ],
            ),
            *_revisions(
                "samples/sla-policy/privacy-policy.md", privacy_title,
                "## Data collection\nThe service collects account identifiers, billing contacts, and API telemetry.\n\n"
                "## Deletion requests\nVerified data deletion requests are handled by the privacy team.",
                [
                    ("2024-02-01", "## Retention\nAPI access logs are retained for 180 days."),
                    ("2024-06-01", ("## Retention\nAPI access logs are retained for 90 days. "
                     "Billing records follow the finance retention schedule.")),
                    ("2024-10-01", ("## Retention\nAPI access logs are retained for 30 days. "
                     "Billing records follow the finance retention schedule.\n\n"
                     "## Subprocessors\nEnterprise administrators receive 30 days' notice of new subprocessors.")),
                ],
            ),
        ],
        "cases": [
            {"query": "What monthly availability did Northstar promise in March 2024?",
             "answer": "99.5%", "expected_sources": [sla_title], "at_time": "2024-03-15T00:00:00Z"},
            {"query": "How long does Northstar retain API access logs under the current privacy policy?",
             "answer": "30 days", "expected_sources": [privacy_title]},
        ],
    }


def _architecture_rfc() -> dict[str, Any]:
    rfc_title = "Atlas Distributed Architecture RFC"
    api_title = "Atlas Job API Specification"
    return {
        "documents": [
            *_revisions(
                "samples/architecture-rfc/distributed-architecture.md", rfc_title,
                "## Reliability goals\nThe platform must survive a worker failure without losing acknowledged jobs.\n\n"
                "## Observability\nEvery job carries a correlation ID across the API, scheduler, and execution logs.",
                [
                    ("2024-01-01", "## Task queue\nA single PostgreSQL queue dispatches jobs. Workers claim jobs using row locks."),
                    ("2024-05-01", ("## Dispatch topology\nKafka partitions jobs by tenant.\n\n"
                     "### Delivery guarantees\nAt-least-once delivery requires idempotent workers.")),
                    ("2024-09-01", ("## Dispatch topology\nKafka partitions jobs by tenant and region.\n\n"
                     "### Region failover\nA standby region consumes the durable outbox after failover.\n\n"
                     "### Delivery guarantees\nAt-least-once delivery requires idempotent workers.")),
                ],
            ),
            *_revisions(
                "samples/architecture-rfc/job-api.md", api_title,
                "## Authentication\nClients send a workspace access token in the Authorization header.\n\n"
                "## Error responses\nErrors use a stable machine-readable code and a correlation ID.",
                [
                    ("2024-02-01", "## Submit jobs\nPOST /v1/jobs creates a job and returns its identifier."),
                    ("2024-06-01", ("## Job lifecycle\nPOST /v1/jobs accepts an Idempotency-Key header.\n\n"
                     "### Polling\nGET /v1/jobs/{id} returns the job status.")),
                    ("2024-10-01", ("## Job lifecycle\nPOST /v2/jobs requires an Idempotency-Key header.\n\n"
                     "### Polling\nGET /v2/jobs/{id} returns the job status.\n\n"
                     "### Cancellation\nPOST /v2/jobs/{id}/cancel requests cancellation of a queued job.")),
                ],
            ),
        ],
        "cases": [
            {"query": "How did Atlas dispatch jobs in March 2024?", "answer": "A PostgreSQL queue with row locks.",
             "expected_sources": [rfc_title], "at_time": "2024-03-15T00:00:00Z"},
            {"query": "How can a client cancel a queued Atlas job?", "answer": "POST /v2/jobs/{id}/cancel",
             "expected_sources": [api_title]},
        ],
    }


BUILTIN_DATASETS = {
    "dynamic_sla_policy": _sla_policy,
    "dynamic_architecture_rfc": _architecture_rfc,
}
DYNAMIC_DATASETS = frozenset({"nist_fips203", *BUILTIN_DATASETS})


def _asset(relative: str) -> Path:
    path = (DATASETS_DIR / relative).resolve()
    if not path.is_relative_to(DATASETS_DIR):
        raise ValueError("Sample asset is outside the dataset directory.")
    return path


def _context_title(context: str, index: int) -> str:
    line = next((part.strip() for part in context.splitlines() if part.strip()), f"Document {index}")
    return f"{line[:72]} · {index + 1}"


def _documents_from_jsonl(dataset: str, relative: str) -> list[dict[str, Any]]:
    path = _asset(relative)
    domain = dataset.removeprefix("ultradomain_")
    seen: set[str] = set()
    documents: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            context = str(json.loads(line).get("context") or "")
            if not context or context in seen:
                continue
            seen.add(context)
            index = len(documents)
            documents.append(
                {
                    "external_id": f"ultradomain/{domain}/{index:03d}.md",
                    "title": _context_title(context, index),
                    "text": context,
                }
            )
    return documents


def _load_local(dataset: str, *, include_text: bool) -> dict[str, Any] | None:
    path = DATASETS_DIR / "studio" / f"{dataset}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    corpus = str(data.get("corpus_jsonl") or "")
    if corpus:
        if not _asset(corpus).is_file():
            return None
        data["documents"] = _documents_from_jsonl(dataset, corpus) if include_text else []
        return data
    docs = data.get("documents") or []
    if not docs or any(doc.get("asset") and not _asset(doc["asset"]).is_file() for doc in docs):
        return None
    return data


def _cached_pack(dataset: str) -> dict[str, Any] | None:
    payload = read_cached(dataset)
    if not payload:
        return None
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return data if data.get("documents") else None


def _offline_pack(dataset: str, *, include_text: bool) -> dict[str, Any] | None:
    if dataset in BUILTIN_DATASETS:
        return BUILTIN_DATASETS[dataset]()
    if dataset not in CATALOG:
        return None
    local = _load_local(dataset, include_text=include_text)
    if local is not None:
        return local
    return _cached_pack(dataset) if dataset in REMOTE_PACKS else None


def _load(dataset: str, *, include_text: bool = False, fetch: bool = False) -> dict[str, Any] | None:
    data = _offline_pack(dataset, include_text=include_text)
    if data is not None or not fetch or dataset not in REMOTE_PACKS:
        return data
    try:
        payload = fetch_pack(dataset)
    except SampleFetchError as exc:
        raise ValueError(str(exc)) from exc
    try:
        loaded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{dataset} pack is not valid JSON.") from exc
    if not loaded.get("documents"):
        raise ValueError(f"{dataset} pack has no documents.")
    return loaded


def list_sample_datasets(supports_vision: bool = True) -> list[dict[str, Any]]:
    cards = []
    for dataset, (title_zh, title_en, desc_zh, desc_en, source_url, tags) in CATALOG.items():
        data = _offline_pack(dataset, include_text=False)
        documents = data["documents"] if data else []
        pinned = REMOTE_PACKS.get(dataset)
        stored_count = int(data.get("docs_count") or 0) if data else (pinned[1] if pinned else 0)
        included = data is not None
        downloadable = pinned is not None and not included
        reason = None if included or downloadable else "missing"
        if included and dataset == "vidore_tatdqa" and not supports_vision:
            reason = "vision"
        cards.append(
            {
                "id": dataset,
                "category": "dynamic" if dataset in DYNAMIC_DATASETS else "static",
                "title_zh": title_zh,
                "title_en": title_en,
                "desc_zh": desc_zh,
                "desc_en": desc_en,
                "source_url": source_url,
                "tags": tags,
                "docs_count": stored_count or len({doc["external_id"] for doc in documents}),
                "commits_count": stored_count or len(documents),
                "cases": data["cases"] if data else [],
                "unavailable_reason": reason,
                "included": included,
                "remote": pinned is not None,
                "downloadable": downloadable,
                "setup": MISSING_SETUP.get(dataset, "") if reason == "missing" else "",
            }
        )
    return cards


def _visual_page(doc: dict, path: Path) -> ParseResult:
    image = path.read_bytes()
    page = doc["page"]
    digest = compute_visual_exact_hash(image)
    region = ParsedUnit(
        modality="visual_region",
        section_path=doc["title"],
        page_num=page,
        bbox=BBox(l=0.0, t=0.0, r=1.0, b=1.0),
        text_content="",
        image_bytes=image,
        exact_hash=digest,
        perceptual_hash=compute_phash(image),
    )
    return ParseResult(
        units=[region],
        toc_tree=_build_toc_tree_from_headings([(1, doc["title"], doc["title"], page)], [region]),
        page_fingerprints={str(page): digest},
        pages_total=1,
        source_format="pdf",
    )


async def seed_public_datasets(
    service: DeltaRAGService, collection: str, dataset: str
) -> list[DiffReceipt]:
    target = await service.get_collection(collection)
    embedder = service.embedder_for_collection(target) if target else service.embedder
    if dataset in DATASET_GROUPS:
        targets = [
            card["id"]
            for card in list_sample_datasets(embedder.supports_vision)
            if card["unavailable_reason"] is None and (dataset == "all" or card["category"] == dataset)
        ]
        if not targets:
            raise ValueError(
                "No sample data is available. Run benchmarks/prepare_studio_samples.py."
            )
    else:
        targets = [dataset]
    prepared: list[tuple[str, dict[str, Any]]] = []
    for name in targets:
        data = await asyncio.to_thread(_load, name, include_text=True, fetch=True)
        if data is None:
            hint = MISSING_SETUP.get(name) or "Run benchmarks/prepare_studio_samples.py."
            raise ValueError(f"{name} is unavailable. {hint}")
        if name == "vidore_tatdqa" and not embedder.supports_vision:
            raise ValueError("ViDoRe TAT-DQA requires a vision embedding model.")
        prepared.append((name, data))
    receipts = []
    for _name, data in prepared:
        for doc in data["documents"]:
            args = {
                "collection_name": collection,
                "external_id": doc["external_id"],
                "title": doc["title"],
            }
            if date := doc.get("valid_from"):
                args["valid_from"] = ensure_utc(datetime.fromisoformat(date))
            if doc.get("kind") == "pdf":
                receipt = await service.upsert_file(
                    **args,
                    file_path=_asset(doc["asset"]),
                    async_embed=True,
                )
            elif doc.get("kind") == "visual":
                receipt = await service.upsert_parsed(
                    **args,
                    parsed=_visual_page(doc, _asset(doc["asset"])),
                )
            else:
                receipt = await service.upsert_text(
                    **args,
                    text_content=f"# {doc['title']}\n\n{doc['text']}\n",
                )
            receipts.append(receipt)
    return receipts
