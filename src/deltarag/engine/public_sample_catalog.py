"""Catalog metadata for public samples prepared from external sources."""

from typing import Any, Literal

from pydantic import BaseModel


class SampleDatasetInfo(BaseModel):
    id: str
    category: Literal["static", "dynamic"]
    title_zh: str
    title_en: str
    desc_zh: str
    desc_en: str
    source_url: str
    tags: list[str]
    docs_count: int
    commits_count: int
    cases: list[dict[str, Any]]
    unavailable_reason: Literal["missing", "vision"] | None
    included: bool = False
    remote: bool = False
    downloadable: bool = False
    setup: str = ""


_ULTRA = (
    "UltraDomain is not redistributed. Obtain it from "
    "https://huggingface.co/datasets/TommyChien/UltraDomain and prepare a local studio pack "
    "with benchmarks/prepare_studio_samples.py. DeltaRAG will not substitute another sample."
)
MISSING_SETUP = {
    "vidore_tatdqa": (
        "Official pages stay at https://huggingface.co/datasets/vidore/tatdqa_test. "
        "Prepare a local studio pack with benchmarks/prepare_studio_samples.py. "
        "DeltaRAG does not download this dataset."
    ),
    "nist_fips203": (
        "Official PDFs: https://csrc.nist.gov/pubs/fips/203/final. "
        "Prepare them locally with benchmarks/prepare_studio_samples.py. "
        "DeltaRAG does not republish these files."
    ),
    "ultradomain_agriculture": _ULTRA,
    "ultradomain_cs": _ULTRA,
    "ultradomain_legal": _ULTRA,
    "ultradomain_mix": _ULTRA,
}


FILE_BACKED_CATALOG = {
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
