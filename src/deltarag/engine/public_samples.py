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
        "真实财报页面、官方问题和参考答案。导入需要支持视觉嵌入的模型。",
        "Real financial report pages and labeled QA. Import requires a vision embedding model.",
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
}


def _asset(relative: str) -> Path:
    path = (DATASETS_DIR / relative).resolve()
    if not path.is_relative_to(DATASETS_DIR):
        raise ValueError("Sample asset is outside the dataset directory.")
    return path


def _load(dataset: str) -> dict[str, Any] | None:
    path = DATASETS_DIR / "studio" / f"{dataset}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    docs = data["documents"]
    if not docs or any(doc.get("asset") and not _asset(doc["asset"]).is_file() for doc in docs):
        return None
    return data


def list_sample_datasets(supports_vision: bool = True) -> list[dict[str, Any]]:
    cards = []
    for dataset, (title_zh, title_en, desc_zh, desc_en, source_url, tags) in CATALOG.items():
        data = _load(dataset)
        documents = data["documents"] if data else []
        requires_vision = dataset == "vidore_tatdqa"
        cards.append(
            {
                "id": dataset,
                "title_zh": title_zh,
                "title_en": title_en,
                "desc_zh": desc_zh,
                "desc_en": desc_en,
                "source_url": source_url,
                "tags": tags,
                "docs_count": len({doc["external_id"] for doc in documents}),
                "commits_count": len(documents),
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
        data = _load(name)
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
