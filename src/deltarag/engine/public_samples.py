"""Import reproducible samples prepared from public datasets."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from deltarag.engine.hasher import compute_phash, compute_visual_exact_hash
from deltarag.models import BBox, DiffReceipt, ParsedUnit
from deltarag.parsers.base import ParseResult
from deltarag.parsers.docling_parser import _build_toc_tree_from_headings

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

DATASETS_DIR = Path(
    os.getenv(
        "DELTARAG_SAMPLE_DATASETS_DIR",
        str(Path(__file__).resolve().parents[3] / "benchmarks" / "datasets"),
    )
).resolve()

CATALOG = {
    "beir_scifact": (
        "BEIR SciFact · 科学事实检索",
        "BEIR SciFact · Scientific retrieval",
        "原始科学摘要、官方查询和相关性标注，包含词法相似的干扰文献。",
        "Original scientific abstracts, labeled queries, and lexical distractors.",
        "https://github.com/beir-cellar/beir/wiki/Datasets-available",
        ["BEIR", "Retrieval"],
    ),
    "beir_nfcorpus": (
        "BEIR NFCorpus · 医学文献检索",
        "BEIR NFCorpus · Medical retrieval",
        "原始医学文献和分级相关性标注，适合对照召回与排序。",
        "Medical documents and graded relevance labels for recall and ranking checks.",
        "https://github.com/beir-cellar/beir/wiki/Datasets-available",
        ["BEIR", "Graded relevance"],
    ),
    "hotpotqa_distractor": (
        "HotpotQA · 多跳问答",
        "HotpotQA · Multi-hop QA",
        "使用官方 distractor 验证集，保留维基百科干扰段落、参考答案和支持事实来源。",
        "Official distractor validation examples with Wikipedia distractors, reference answers and supporting sources.",
        "https://hotpotqa.github.io/",
        ["QA", "Supporting facts"],
    ),
    "vidore_tatdqa": (
        "ViDoRe TAT-DQA · 财报视觉页",
        "ViDoRe TAT-DQA · Financial page retrieval",
        "官方测试集已在本地：277 张财报页、1663 条查询。导入使用这些图片，不再重新下载。需要视觉嵌入模型。",
        "The official test split is stored locally: 277 financial pages and 1,663 queries. Import uses those images. A vision embedding model is required.",
        "https://huggingface.co/datasets/vidore/tatdqa_test",
        ["ViDoRe", "Vision"],
    ),
    "beir_fiqa": (
        "BEIR FiQA-2018 · 金融问答检索",
        "BEIR FiQA-2018 · Financial QA",
        "StackExchange 金融问答的官方语料、查询和相关性标注，用来核对专业问答的召回。",
        "Official financial QA passages, queries, and relevance labels from the BEIR FiQA-2018 task.",
        "https://sites.google.com/view/fiqa/",
        ["BEIR", "Finance"],
    ),
    "nist_fips203": (
        "NIST FIPS 203 · 草案与终稿",
        "NIST FIPS 203 · Draft and final",
        "将官方草案和发布版作为同一文档的两个版本，体验差异和历史时间点检索。",
        "Compare the official draft and final PDF as two versions of one document, with a point-in-time query.",
        "https://csrc.nist.gov/pubs/fips/203/final",
        ["PDF", "Point in time"],
    ),
    "ultradomain_agriculture": (
        "UltraDomain · 农业",
        "UltraDomain · Agriculture",
        "LightRAG 评测用的农业长文档，已保存在本地，导入不再重新下载。",
        "The agriculture long documents used by the LightRAG evaluation, stored locally.",
        "https://huggingface.co/datasets/TommyChien/UltraDomain",
        ["UltraDomain", "Long document"],
    ),
    "ultradomain_cs": (
        "UltraDomain · 计算机",
        "UltraDomain · Computer science",
        "LightRAG 评测用的计算机长文档，已保存在本地，导入不再重新下载。",
        "The computer-science long documents used by the LightRAG evaluation, stored locally.",
        "https://huggingface.co/datasets/TommyChien/UltraDomain",
        ["UltraDomain", "Long document"],
    ),
    "ultradomain_legal": (
        "UltraDomain · 法律",
        "UltraDomain · Legal",
        "LightRAG 评测用的法律长文档，已保存在本地，导入不再重新下载。",
        "The legal long documents used by the LightRAG evaluation, stored locally.",
        "https://huggingface.co/datasets/TommyChien/UltraDomain",
        ["UltraDomain", "Long document"],
    ),
    "ultradomain_mix": (
        "UltraDomain · 混合",
        "UltraDomain · Mix",
        "LightRAG 评测用的混合域长文档，已保存在本地，导入不再重新下载。",
        "The mixed-domain long documents used by the LightRAG evaluation, stored locally.",
        "https://huggingface.co/datasets/TommyChien/UltraDomain",
        ["UltraDomain", "Long document"],
    ),
}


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


def _load(dataset: str, *, include_text: bool = False) -> dict[str, Any] | None:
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


def list_sample_datasets(supports_vision: bool = True) -> list[dict[str, Any]]:
    cards = []
    for dataset, (title_zh, title_en, desc_zh, desc_en, source_url, tags) in CATALOG.items():
        data = _load(dataset)
        documents = data["documents"] if data else []
        requires_vision = dataset == "vidore_tatdqa"
        stored_count = int(data.get("docs_count") or 0) if data else 0
        cards.append(
            {
                "id": dataset,
                "title_zh": title_zh,
                "title_en": title_en,
                "desc_zh": desc_zh,
                "desc_en": desc_en,
                "source_url": source_url,
                "tags": tags,
                "docs_count": stored_count or len({doc["external_id"] for doc in documents}),
                "commits_count": stored_count or len(documents),
                "cases": data["cases"] if data else [],
                "unavailable_reason": "missing"
                if data is None
                else ("vision" if requires_vision and not supports_vision else None),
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
    if dataset == "all":
        targets = [
            card["id"]
            for card in list_sample_datasets(service.embedder.supports_vision)
            if card["unavailable_reason"] is None
        ]
        if not targets:
            raise ValueError(
                "No sample data is available. Run benchmarks/prepare_studio_samples.py."
            )
    else:
        targets = [dataset]
    receipts = []
    for name in targets:
        data = _load(name, include_text=True)
        if data is None:
            raise ValueError(f"{name} is unavailable. Run benchmarks/prepare_studio_samples.py.")
        if name == "vidore_tatdqa" and not service.embedder.supports_vision:
            raise ValueError("ViDoRe TAT-DQA requires a vision embedding model.")
        for doc in data["documents"]:
            args = {
                "collection_name": collection,
                "external_id": doc["external_id"],
                "title": doc["title"],
            }
            if doc.get("kind") == "pdf":
                receipt = await service.upsert_file(
                    **args,
                    file_path=_asset(doc["asset"]),
                    async_embed=True,
                    valid_from=datetime.fromisoformat(doc["valid_from"]).replace(tzinfo=UTC),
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
