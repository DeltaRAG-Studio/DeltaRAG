from __future__ import annotations

import asyncio
import io
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pymupdf as fitz
from PIL import Image, ImageDraw

from deltarag.engine.hasher import (
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
)
from deltarag.models import BBox, DiffReceipt, ParsedUnit
from deltarag.parsers.base import ParseResult
from deltarag.parsers.docling_parser import _build_toc_tree_from_headings

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

_BENCH_DATASETS_DIR = Path(__file__).resolve().parents[3] / "benchmarks" / "datasets"

SAMPLE_DATASETS: list[dict[str, Any]] = [
    {
        "id": "beir_scifact",
        "title_zh": "BEIR SciFact 科学事实验证语料（官方评测集）",
        "title_en": "BEIR SciFact Scientific Abstracts (Official Benchmark)",
        "desc_zh": "来自 NeurIPS 2021 BEIR 官方基准的 15 篇真实 PubMed 生物医学论文摘要（含 1 篇 v1→v2 修订演示），可直接测试专业文献检索与精准引证。",
        "desc_en": "15 authentic PubMed abstracts from official BEIR SciFact (NeurIPS 2021) plus a v1→v2 amendment commit for testing scientific retrieval & delta diff.",
        "docs_count": 15,
        "commits_count": 16,
        "tags": ["Official Benchmark", "BEIR", "PubMed"],
    },
    {
        "id": "beir_nfcorpus",
        "title_zh": "BEIR NFCorpus 医学营养检索语料（官方评测集）",
        "title_en": "BEIR NFCorpus Medical Corpus (Official Benchmark)",
        "desc_zh": "来自 BEIR 官方分级相关性基准的 15 篇真实 NutritionFacts 医学研究文献，适合验证语义理解与多级精排效果。",
        "desc_en": "15 authentic medical research articles from official BEIR NFCorpus for evaluating hybrid semantic retrieval & reranking.",
        "docs_count": 15,
        "commits_count": 15,
        "tags": ["Official Benchmark", "BEIR", "Medical"],
    },
    {
        "id": "vidore_tatdqa",
        "title_zh": "ViDoRe TAT-DQA 真实财报 PDF 视觉页（官方多模态基准）",
        "title_en": "ViDoRe TAT-DQA Financial PDF Pages (Official Multimodal)",
        "desc_zh": "来自 HuggingFace ICLR 2025 ViDoRe 基准的 8 页真实上市公司财报图像（含资产负债表与复杂附注），零 OCR 纯视觉入库，可直接用自然语言提问。",
        "desc_en": "8 real financial report PDF pages from HuggingFace ViDoRe (ICLR 2025), indexed 100% visually with zero OCR for multimodal table/chart QA.",
        "docs_count": 8,
        "commits_count": 8,
        "tags": ["Official Benchmark", "ViDoRe", "Zero-OCR Vision"],
    },
    {
        "id": "saas_sla",
        "title_zh": "SaaS 定价协议与多模态基准报告",
        "title_en": "SaaS Pricing SLA & Multimodal Benchmark",
        "desc_zh": "包含中英文 API 规范 v1→v2、已删除旧条款零召回验证、性能对比柱状图及跨页架构图。",
        "desc_en": "Bilingual API pricing v1→v2, removed legacy clause test, latency bar charts, and shifted topology diagram.",
        "docs_count": 2,
        "commits_count": 4,
        "tags": ["Multimodal", "v1→v2", "Charts"],
    },
    {
        "id": "finance_earnings",
        "title_zh": "科技企业季报修订与财务图表",
        "title_en": "Quarterly Financial Report & Charts (10-Q)",
        "desc_zh": "模拟真实财报 Q2→Q3 营收与毛利率更新、交叉引用条款、财务柱状图以及预约生效的 Q4 指引。",
        "desc_en": "Realistic Q2→Q3 earnings update with revenue charts, cross-referenced tables, and scheduled Q4 guidance.",
        "docs_count": 2,
        "commits_count": 4,
        "tags": ["Finance", "Charts", "Scheduled"],
    },
    {
        "id": "legal_compliance",
        "title_zh": "企业隐私与数据合规政策 (v1→v3)",
        "title_en": "Enterprise Privacy & Compliance Policy (v1→v3)",
        "desc_zh": "3 个历史版本演进，覆盖条款拆分、合规修订引用与历史时间点回溯审计。",
        "desc_en": "3-version policy evolution with clause splits, amendment cross-refs, and point-in-time audit trail.",
        "docs_count": 1,
        "commits_count": 3,
        "tags": ["Legal", "v1→v3", "Time-Travel"],
    },
    {
        "id": "sre_pdf_runbook",
        "title_zh": "云原生 SRE 运维手册（真实 5 页 PDF）",
        "title_en": "Cloud-Native SRE Runbook (Real 5-Page PDF)",
        "desc_zh": "动态生成真实 5 页多章节 PDF，v2 仅修改第 3 页故障排查流程，直观验证页级跳过与高复用率。",
        "desc_en": "Real 5-page PDF v1→v2 where only page 3 changes, demonstrating 80% page-skip and delta reuse.",
        "docs_count": 1,
        "commits_count": 2,
        "tags": ["Real PDF", "Page-Skip", "SRE"],
    },
]


def list_sample_datasets() -> list[dict[str, Any]]:
    return list(SAMPLE_DATASETS)


def _render_bar_chart_png(title: str, subtitle: str, bars: list[tuple[str, float, str]]) -> bytes:
    """Render a clean engineering bar chart PNG for multimodal visual diff & retrieval demos."""
    w, h = 760, 420
    img = Image.new("RGB", (w, h), (18, 20, 24))
    draw = ImageDraw.Draw(img)

    draw.rectangle([16, 16, w - 16, h - 16], outline=(52, 58, 70), width=2)
    draw.text((40, 34), title, fill=(241, 245, 249))
    draw.text((40, 56), subtitle, fill=(148, 163, 184))

    chart_top, chart_bottom = 105, 340
    chart_left, chart_right = 70, w - 50
    for i in range(5):
        y = chart_top + int((chart_bottom - chart_top) * i / 4)
        draw.line([(chart_left, y), (chart_right, y)], fill=(38, 42, 52), width=1)

    max_val = max(v for _, v, _ in bars) or 1.0
    n = len(bars)
    slot = (chart_right - chart_left) / max(1, n)
    bar_w = int(slot * 0.52)

    palette = {
        "emerald": (16, 185, 129),
        "sky": (14, 165, 233),
        "amber": (245, 158, 11),
        "violet": (139, 92, 246),
        "slate": (100, 116, 139),
    }

    for idx, (label, val, color_key) in enumerate(bars):
        cx = int(chart_left + slot * (idx + 0.5))
        bh = int((val / max_val) * (chart_bottom - chart_top - 24))
        x0, x1 = cx - bar_w // 2, cx + bar_w // 2
        y0, y1 = chart_bottom - bh, chart_bottom
        color = palette.get(color_key, (14, 165, 233))
        draw.rectangle([x0, y0, x1, y1], fill=color, outline=(226, 232, 240), width=1)
        draw.text((x0 + 6, max(chart_top, y0 - 18)), f"{val:g}", fill=(248, 250, 252))
        draw.text((x0, chart_bottom + 12), label, fill=(203, 213, 225))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_topology_diagram_png() -> bytes:
    """Render an unchanged architecture topology diagram PNG (used to demonstrate SHIFTED zero-recompute)."""
    w, h = 760, 380
    img = Image.new("RGB", (w, h), (15, 17, 21))
    draw = ImageDraw.Draw(img)
    draw.rectangle([16, 16, w - 16, h - 16], outline=(52, 58, 70), width=2)
    draw.text((40, 34), "DeltaRAG Bi-Temporal Ingestion & Retrieval Topology", fill=(241, 245, 249))
    draw.text((40, 56), "Unchanged Architecture Diagram (CAS Deduplicated)", fill=(148, 163, 184))

    boxes = [
        (50, 130, 210, 230, "Docling Parser\n+ Page Skip", (14, 165, 233)),
        (285, 130, 465, 230, "Exact Diff Engine\n+ Anchor Align", (245, 158, 11)),
        (540, 100, 710, 175, "Hot: chunks_active\nHNSW + BM25", (16, 185, 129)),
        (540, 205, 710, 280, "Cold: chunks_history\nTSTZRANGE GiST", (100, 116, 139)),
    ]
    for x0, y0, x1, y1, text, col in boxes:
        draw.rectangle([x0, y0, x1, y1], fill=(24, 28, 36), outline=col, width=2)
        draw.multiline_text((x0 + 14, y0 + 22), text, fill=(241, 245, 249), spacing=6)

    draw.line([(210, 180), (285, 180)], fill=(148, 163, 184), width=2)
    draw.line([(465, 165), (540, 138)], fill=(16, 185, 129), width=2)
    draw.line([(465, 195), (540, 242)], fill=(100, 116, 139), width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


PRICING_V1_MD = """# DeltaCloud API 定价与安全规范

## 1. 概述与适用范围
本规范定义了 DeltaCloud 商业版 API 网关的计费标准、鉴权策略与服务等级协议（SLA），适用于所有生产环境租户。

## 2. 订阅定价标准
| 套餐等级 | 年费标准 | 并发配额 | 多模态索引上限 |
| --- | --- | --- | --- |
| 基础版 (Starter) | 999 元/年 | 60 req/min | 50,000 切片 |
| 专业版 (Pro) | 2,999 元/年 | 300 req/min | 500,000 切片 |

基础版年费为 999 元，默认包含每日定时冷备与标准工单支持。

## 3. 接口鉴权机制
### 3.1 OAuth2 与 Bearer Token
所有线上客户端必须通过标准 HTTPS 头部 `Authorization: Bearer <token>` 发起请求，Token 有效期 24 小时。

### 3.2 旧版 Basic Auth（待废弃）
为兼容 2024 年早期接入的遗留脚本，系统暂时保留 `Basic base64(user:pass)` 鉴权入口，但仅限内网白名单 IP 调用。

## 4. 服务等级协议 (SLA)
核心检索服务承诺月度可用性不低于 99.9%，单次热表混合检索 P95 延迟低于 150ms；故障响应时间不超过 30 分钟。

## 5. 数据隔离与合规
所有租户向量与原始图像切片均按 `collection_id` 严格逻辑隔离，支持一键合规硬删除（Hard Purge）物理擦除本地 CAS 文件。
"""

PRICING_V2_MD = """# DeltaCloud API 定价与安全规范

## 1. 概述与适用范围
本规范定义了 DeltaCloud 商业版 API 网关的计费标准、鉴权策略与服务等级协议（SLA），适用于所有生产环境租户。

## 2. 订阅定价标准
| 套餐等级 | 年费标准 | 并发配额 | 多模态索引上限 |
| --- | --- | --- | --- |
| 基础版 (Starter) | 1,299 元/年 | 300 req/min | 100,000 切片 |
| 专业版 (Pro) | 2,999 元/年 | 600 req/min | 1,000,000 切片 |

自 2026 年 Q4 起，基础版年费由 999 元上调为 1,299 元，同时将并发限流从 60 req/min 免费提升至 300 req/min。

## 3. 接口鉴权机制
### 3.1 OAuth2 与 Bearer Token
所有线上客户端必须通过标准 HTTPS 头部 `Authorization: Bearer <token>` 发起请求，Token 有效期 24 小时。

### 3.3 Webhook 签名验证（新增）
文档变更 Webhook（飞书 / Notion / GitHub）统一采用 `X-Delta-Signature-256` HMAC-SHA256 签名，防重放窗口为 5 分钟。

## 4. 服务等级协议 (SLA)
核心检索服务承诺月度可用性不低于 99.9%，单次热表混合检索 P95 延迟低于 150ms；故障响应时间不超过 30 分钟。

## 5. 数据隔离与合规
所有租户向量与原始图像切片均按 `collection_id` 严格逻辑隔离，支持一键合规硬删除（Hard Purge）物理擦除本地 CAS 文件。
"""

FINANCE_Q2_MD = """# NebulaAI 2026 财年季度财务报告

## 1. 业绩摘要
2026 年 Q2 公司实现总营收 18.4 亿元，同比增长 31.2%；综合毛利率为 64.5%，经营现金流净额 4.1 亿元。

## 2. 分业务收入拆解
| 业务板块 | Q2 营收（亿元） | 同比增速 | 毛利率 |
| --- | --- | --- | --- |
| 云端推理 API | 10.6 | +48.0% | 68.2% |
| 私有化企业平台 | 5.8 | +19.5% | 61.0% |
| 技术咨询与服务 | 2.0 | +6.2% | 55.4% |

云端推理 API 首次突破 10 亿元大关，详见附表 2.1 的区域客户留存数据。

## 3. 研发投入与算力资本开支
本季度研发费用 4.8 亿元，占总营收 26.1%；新增 GPU 集群资本开支（CapEx）为 3.2 亿元，主要用于多模态模型训练与长上下文优化。

## 4. 风险因素与汇兑敞口
公司海外收入占比 22%，汇率波动与上游算力供应链周期仍是主要外部风险，参见第 3 节资本开支计划。
"""

FINANCE_Q3_MD = """# NebulaAI 2026 财年季度财务报告

## 1. 业绩摘要
2026 年 Q3 公司实现总营收 22.9 亿元，同比增长 39.8%（环比增长 24.5%）；综合毛利率提升至 67.8%，经营现金流净额达 5.9 亿元。

## 2. 分业务收入拆解
| 业务板块 | Q3 营收（亿元） | 同比增速 | 毛利率 |
| --- | --- | --- | --- |
| 云端推理 API | 14.1 | +62.4% | 71.5% |
| 私有化企业平台 | 6.6 | +24.1% | 63.2% |
| 技术咨询与服务 | 2.2 | +8.0% | 56.0% |

受益于多模态向量与重排调用量翻倍，云端推理 API 营收占比升至 61.6%，详见附表 2.1 的区域客户留存数据。

## 3. 研发投入与算力资本开支
本季度研发费用 5.3 亿元，占总营收 23.1%；新增 GPU 集群资本开支（CapEx）上调至 4.6 亿元，用于推理集群扩容。

## 4. 风险因素与汇兑敞口
公司海外收入占比 22%，汇率波动与上游算力供应链周期仍是主要外部风险，参见第 3 节资本开支计划。
"""

FINANCE_Q4_GUIDANCE_MD = """# NebulaAI 2026 Q4 业绩指引（预约生效）

## 1. Q4 营收展望
预计 2026 年 Q4 总营收位于 26.0 亿至 27.5 亿元区间，综合毛利率维持在 68% 以上。

## 2. 资本开支计划
修订第 3 节年度算力 CapEx 预算，由 14 亿元调整为 16.5 亿元。
"""

PRIVACY_V1_MD = """# 企业数据隐私与合规政策

## 1. 数据收集范围
我们仅收集提供云服务所必需的账户信息、API 调用日志与用户主动上传的知识库文件。

## 2. 数据留存与删除
用户日志默认留存 180 天；知识库删除后将在 30 天冷备周期内完成彻底清理。

## 3. 跨境传输与加密
所有传输数据均采用 TLS 1.3 加密，静态数据采用 AES-256 加密存储于主数据中心。

## 4. 第三方子处理方
系统允许向经审计的分析服务商共享脱敏后的使用统计指标，用于产品稳定性监测。
"""

PRIVACY_V2_MD = """# 企业数据隐私与合规政策

## 1. 数据收集范围
我们仅收集提供云服务所必需的账户信息、API 调用日志与用户主动上传的知识库文件。

## 2. 数据留存与删除
### 2.1 日志留存周期
修订第 2 节：API 调用日志留存周期由 180 天缩短至 90 天，超期自动匿名化。

### 2.2 即时合规擦除
知识库支持一键物理删除，不再等待 30 天冷备周期，删除请求在 24 小时内同步清除所有副本与图片缓存。

## 3. 跨境传输与加密
所有传输数据均采用 TLS 1.3 加密，静态数据采用 AES-256 加密存储于主数据中心。

## 4. 第三方子处理方
系统允许向经审计的分析服务商共享脱敏后的使用统计指标，用于产品稳定性监测。
"""

PRIVACY_V3_MD = """# 企业数据隐私与合规政策

## 1. 数据收集范围
我们仅收集提供云服务所必需的账户信息、API 调用日志与用户主动上传的知识库文件。

## 2. 数据留存与删除
### 2.1 日志留存周期
修订第 2 节：API 调用日志留存周期由 180 天缩短至 90 天，超期自动匿名化。

### 2.2 即时合规擦除
知识库支持一键物理删除，不再等待 30 天冷备周期，删除请求在 24 小时内同步清除所有副本与图片缓存。

## 3. 跨境传输与加密
所有传输数据均采用 TLS 1.3 加密，静态数据采用 AES-256 加密存储于主数据中心；企业版客户可指定欧盟或中国大陆独立区域部署。

## 5. 模型训练零使用承诺（新增）
我们郑重承诺：客户上传的私有文档、对话上下文与向量索引绝不用于任何基础模型的预训练或微调。
"""


def _build_multimodal_report_parse(version: int) -> ParseResult:
    topology_png = _render_topology_diagram_png()
    if version == 1:
        chart_png = _render_bar_chart_png(
            "Q3 Multimodal Ingestion Latency (seconds) - v1",
            "50-page PDF with 2-paragraph update (Baseline vs DeltaRAG)",
            [("LightRAG", 1080, "slate"), ("Naive Full", 48, "amber"), ("DeltaRAG v1", 3.8, "sky")],
        )
        chart_caption = (
            "Chart 1 (v1): Q3 50-page PDF partial update latency — LightRAG 1080s, Naive Full 48s, DeltaRAG v1 3.8s."
        )
        units = [
            ParsedUnit(
                modality="text",
                section_path="Q3 Engineering Report > 1. Executive Summary",
                text_content="This report benchmarks incremental multimodal indexing throughput and retrieval accuracy across evolving technical manuals.",
                page_num=1,
            ),
            ParsedUnit(
                modality="visual_region",
                section_path="Q3 Engineering Report > 2. Latency Benchmarks",
                text_content=chart_caption,
                page_num=1,
                bbox=BBox(l=0.08, t=0.32, r=0.92, b=0.82),
                image_bytes=chart_png,
                perceptual_hash=compute_phash(chart_png),
            ),
            ParsedUnit(
                modality="visual_region",
                section_path="Q3 Engineering Report > 3. System Topology",
                text_content="Figure 2: DeltaRAG Bi-Temporal Ingestion and Retrieval Topology (Docling -> Exact Diff -> Hot/Cold PG).",
                page_num=2,
                bbox=BBox(l=0.08, t=0.18, r=0.92, b=0.72),
                image_bytes=topology_png,
                perceptual_hash=compute_phash(topology_png),
            ),
            ParsedUnit(
                modality="text",
                section_path="Q3 Engineering Report > 4. Storage Efficiency",
                text_content="Using 1024-dim MRL embeddings and SHA-256 local CAS deduplication keeps multi-version storage growth sub-linear.",
                page_num=2,
            ),
        ]
        headings = [
            (1, "Q3 Engineering Report", "Q3 Engineering Report", 1),
            (2, "1. Executive Summary", "Q3 Engineering Report > 1. Executive Summary", 1),
            (2, "2. Latency Benchmarks", "Q3 Engineering Report > 2. Latency Benchmarks", 1),
            (2, "3. System Topology", "Q3 Engineering Report > 3. System Topology", 2),
            (2, "4. Storage Efficiency", "Q3 Engineering Report > 4. Storage Efficiency", 2),
        ]
        pages_total = 2
    else:
        chart_png = _render_bar_chart_png(
            "Q3 Multimodal Ingestion Latency (seconds) - v2 (Page Skip)",
            "50-page PDF with 2-paragraph update (Page-Skip enabled)",
            [("LightRAG", 1080, "slate"), ("Naive Full", 48, "amber"), ("DeltaRAG v2", 0.62, "emerald")],
        )
        chart_caption = (
            "Chart 1 (v2): After enabling PDF page-stream skip, DeltaRAG v2 drops 50-page partial update latency from 3.8s down to 0.62s."
        )
        units = [
            ParsedUnit(
                modality="text",
                section_path="Q3 Engineering Report > 1. Executive Summary",
                text_content="This report benchmarks incremental multimodal indexing throughput and retrieval accuracy across evolving technical manuals.",
                page_num=1,
            ),
            ParsedUnit(
                modality="text",
                section_path="Q3 Engineering Report > 1.1 Page Skip Update",
                text_content="Newly introduced PDF stream fingerprinting skips unchanged pages before layout models execute, cutting p95 latency by 83%.",
                page_num=2,
            ),
            ParsedUnit(
                modality="visual_region",
                section_path="Q3 Engineering Report > 2. Latency Benchmarks",
                text_content=chart_caption,
                page_num=2,
                bbox=BBox(l=0.08, t=0.35, r=0.92, b=0.85),
                image_bytes=chart_png,
                perceptual_hash=compute_phash(chart_png),
            ),
            ParsedUnit(
                modality="visual_region",
                section_path="Q3 Engineering Report > 3. System Topology",
                text_content="Figure 2: DeltaRAG Bi-Temporal Ingestion and Retrieval Topology (Docling -> Exact Diff -> Hot/Cold PG).",
                page_num=3,
                bbox=BBox(l=0.08, t=0.18, r=0.92, b=0.72),
                image_bytes=topology_png,
                perceptual_hash=compute_phash(topology_png),
            ),
            ParsedUnit(
                modality="text",
                section_path="Q3 Engineering Report > 4. Storage Efficiency",
                text_content="Using 1024-dim MRL embeddings and SHA-256 local CAS deduplication keeps multi-version storage growth sub-linear.",
                page_num=3,
            ),
        ]
        headings = [
            (1, "Q3 Engineering Report", "Q3 Engineering Report", 1),
            (2, "1. Executive Summary", "Q3 Engineering Report > 1. Executive Summary", 1),
            (3, "1.1 Page Skip Update", "Q3 Engineering Report > 1.1 Page Skip Update", 2),
            (2, "2. Latency Benchmarks", "Q3 Engineering Report > 2. Latency Benchmarks", 2),
            (2, "3. System Topology", "Q3 Engineering Report > 3. System Topology", 3),
            (2, "4. Storage Efficiency", "Q3 Engineering Report > 4. Storage Efficiency", 3),
        ]
        pages_total = 3

    for u in units:
        if u.modality == "visual_region" and u.image_bytes:
            u.exact_hash = compute_visual_exact_hash(u.image_bytes, u.text_content)
        else:
            u.exact_hash = compute_text_exact_hash(u.text_content)

    toc = _build_toc_tree_from_headings(headings, units)
    return ParseResult(
        units=units,
        toc_tree=toc,
        page_fingerprints={},
        pages_total=pages_total,
        pages_skipped=1 if version == 2 else 0,
        source_format="pdf",
        parser_used="demo-multimodal-fixture",
    )


def _build_finance_charts_parse(version: int) -> ParseResult:
    if version == 1:
        chart = _render_bar_chart_png(
            "NebulaAI Quarterly Revenue Breakdown (100M RMB) - Q2 2026",
            "Cloud API vs Enterprise Platform vs Consulting",
            [("Cloud API", 10.6, "sky"), ("Enterprise", 5.8, "violet"), ("Services", 2.0, "slate")],
        )
        caption = "Q2 2026 Revenue Chart: Cloud Inference API 10.6B, Enterprise Platform 5.8B, Services 2.0B (Total 18.4B RMB)."
    else:
        chart = _render_bar_chart_png(
            "NebulaAI Quarterly Revenue Breakdown (100M RMB) - Q3 2026",
            "Cloud API surged +62.4% YoY to 14.1B RMB",
            [("Cloud API", 14.1, "emerald"), ("Enterprise", 6.6, "violet"), ("Services", 2.2, "slate")],
        )
        caption = "Q3 2026 Revenue Chart: Cloud Inference API 14.1B (+62.4% YoY), Enterprise Platform 6.6B, Services 2.2B (Total 22.9B RMB)."

    units = [
        ParsedUnit(
            modality="visual_region",
            section_path="NebulaAI Financial Charts > 1. Revenue Breakdown",
            text_content=caption,
            page_num=1,
            bbox=BBox(l=0.06, t=0.14, r=0.94, b=0.84),
            image_bytes=chart,
            perceptual_hash=compute_phash(chart),
            exact_hash=compute_visual_exact_hash(chart, caption),
        )
    ]
    headings = [
        (1, "NebulaAI Financial Charts", "NebulaAI Financial Charts", 1),
        (2, "1. Revenue Breakdown", "NebulaAI Financial Charts > 1. Revenue Breakdown", 1),
    ]
    return ParseResult(
        units=units,
        toc_tree=_build_toc_tree_from_headings(headings, units),
        page_fingerprints={},
        pages_total=1,
        pages_skipped=0,
        source_format="pdf",
        parser_used="demo-finance-fixture",
    )


def _create_sre_runbook_pdf(path: Path, version: int) -> None:
    """Create a genuine 5-page SRE runbook PDF where only Page 3 changes in v2."""
    doc = fitz.open()
    pages_content = [
        (
            "1. Production Cluster Architecture",
            (
                "Cluster Topology: 3 availability zones (cn-beijing-a/b/c) running Kubernetes 1.31.\n"
                "Ingress Gateway uses Envoy with mutual TLS enabled for all internal microservices.\n"
                "Primary PostgreSQL 18 cluster uses synchronous standby replication with RPO = 0."
            ),
        ),
        (
            "2. Alerting & SLO Thresholds",
            (
                "API P99 latency SLO: < 250ms over rolling 30-day window.\n"
                "Error budget burn rate alert triggers PagerDuty SEV-2 at 14.4x over 1 hour.\n"
                "Disk utilization warning at 75%, critical auto-expansion trigger at 85%."
            ),
        ),
        (
            "3. Database Failover & Recovery Runbook",
            (
                "v1 Standard Failover Procedure:\n"
                "Step 1: Verify primary health via `pg_isready -h pg-primary.internal`.\n"
                "Step 2: Manually promote standby with `pg_ctl promote` and wait 120 seconds.\n"
                "Step 3: Update PgBouncer pool endpoint and verify connection count returns to normal."
                if version == 1
                else "v2 Automated Patroni Failover Procedure (Updated):\n"
                "Step 1: Inspect cluster state via `patronictl -c /etc/patroni.yml list`.\n"
                "Step 2: Trigger zero-downtime switchover via `patronictl switchover --force` (target RTO < 15s).\n"
                "Step 3: Confirm PgBouncer auto-reloaded and HNSW read replicas resumed within 5 seconds."
            ),
        ),
        (
            "4. Redis & Queue Backpressure Playbook",
            (
                "When Celery / async embedding queue depth exceeds 10,000 tasks:\n"
                "Scale worker deployment `deltarag-embed-worker` from 4 to 16 replicas.\n"
                "Monitor GPU memory headroom and batch concurrency semaphore limits."
            ),
        ),
        (
            "5. Post-Incident Review Checklist",
            (
                "Publish blameless postmortem within 48 hours of SEV-1/SEV-2 resolution.\n"
                "Every action item must link to a tracked issue with owner and target milestone.\n"
                "Archive incident timeline snapshots for quarterly compliance review."
            ),
        ),
    ]

    for idx, (heading, body) in enumerate(pages_content, start=1):
        page = doc.new_page(width=595, height=842)
        page.insert_text((52, 68), heading, fontsize=16, fontname="helv")
        page.insert_textbox(
            fitz.Rect(52, 104, 543, 740),
            body,
            fontsize=11.5,
            fontname="helv",
            lineheight=1.5,
        )
        page.insert_text((52, 800), f"SRE Production Runbook — Page {idx} of 5", fontsize=9, fontname="helv")

    doc.save(str(path))
    doc.close()


def _load_beir_subset(dataset_dir: str, limit: int = 15) -> list[dict[str, str]]:
    """Load real documents from a local official BEIR benchmark directory, prioritizing qrel positives."""
    base = _BENCH_DATASETS_DIR / dataset_dir
    corpus_path = base / "corpus.jsonl"
    qrels_path = base / "qrels" / "test.tsv"
    if not corpus_path.exists():
        raise FileNotFoundError(
            f"Official BEIR dataset '{dataset_dir}' is not present at {corpus_path}. "
            "Run benchmarks/download_datasets.py first."
        )

    priority_ids: list[str] = []
    if qrels_path.exists():
        seen: set[str] = set()
        for line in qrels_path.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.strip().split("\t")
            if len(parts) >= 3 and int(parts[2]) > 0 and parts[1] not in seen:
                seen.add(parts[1])
                priority_ids.append(parts[1])
                if len(priority_ids) >= limit:
                    break

    needed = set(priority_ids)
    matched: dict[str, dict[str, str]] = {}
    fallback: list[dict[str, str]] = []
    with corpus_path.open("r", encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            item = json.loads(raw)
            doc_id = str(item.get("_id", ""))
            rec = {
                "doc_id": doc_id,
                "title": str(item.get("title", "")).strip() or f"{dataset_dir.upper()} #{doc_id}",
                "text": str(item.get("text", "")).strip(),
            }
            if doc_id in needed:
                matched[doc_id] = rec
            elif len(fallback) < limit:
                fallback.append(rec)
            if len(matched) == len(needed) and len(matched) >= limit:
                break

    ordered = [matched[did] for did in priority_ids if did in matched]
    if len(ordered) < limit:
        for rec in fallback:
            if rec["doc_id"] not in matched:
                ordered.append(rec)
                if len(ordered) >= limit:
                    break
    return ordered[:limit]


def _load_vidore_tatdqa_subset(limit: int = 8) -> list[dict[str, Any]]:
    """Load real financial PDF page images from the local official ViDoRe TAT-DQA benchmark."""
    base = _BENCH_DATASETS_DIR / "vidore_tatdqa"
    manifest_path = base / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(
            f"Official ViDoRe TAT-DQA dataset is not present at {manifest_path}. "
            "Run benchmarks/download_datasets.py first."
        )
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = data.get("pages", [])[:limit]
    results: list[dict[str, Any]] = []
    for p in pages:
        raw_img = Path(p.get("image_path", ""))
        if not raw_img.exists():
            raw_img = base / "images" / f"{p['doc_id']}.jpg"
        if not raw_img.exists():
            continue
        results.append(
            {
                "doc_id": str(p["doc_id"]),
                "page": int(p.get("page", 1) or 1),
                "source_pdf": str(p.get("source_pdf", p["doc_id"])),
                "image_bytes": raw_img.read_bytes(),
            }
        )
    return results


async def seed_demo_documents(
    service: DeltaRAGService,
    collection_name: str,
    dataset: str = "saas_sla",
) -> list[DiffReceipt]:
    """Seed one or all curated + official benchmark datasets into a collection."""
    receipts: list[DiffReceipt] = []
    if dataset == "all":
        targets: list[str] = []
        if (_BENCH_DATASETS_DIR / "scifact" / "corpus.jsonl").exists():
            targets.append("beir_scifact")
        if (_BENCH_DATASETS_DIR / "nfcorpus" / "corpus.jsonl").exists():
            targets.append("beir_nfcorpus")
        if (_BENCH_DATASETS_DIR / "vidore_tatdqa" / "manifest.json").exists():
            targets.append("vidore_tatdqa")
        targets.extend(["saas_sla", "finance_earnings", "legal_compliance", "sre_pdf_runbook"])
    else:
        targets = [dataset]

    for ds in targets:
        if ds == "beir_scifact":
            docs = _load_beir_subset("scifact", limit=15)
            for idx, item in enumerate(docs):
                md_v1 = (
                    f"# {item['title']}\n\n"
                    f"## Abstract (BEIR SciFact · PubMed #{item['doc_id']})\n\n"
                    f"{item['text']}\n"
                )
                r = await service.upsert_text(
                    collection_name=collection_name,
                    external_id=f"beir/scifact/{item['doc_id']}.md",
                    title=item["title"],
                    text_content=md_v1,
                    source_format="md",
                )
                receipts.append(r)
                # Demonstrate incremental v1 -> v2 editorial addendum on the first official paper
                if idx == 0:
                    await asyncio.sleep(0.05)
                    md_v2 = (
                        md_v1
                        + "\n## Editorial Erratum (v2 Incremental Revision)\n\n"
                        + "Clarification note added in v2: all primary statistical endpoints and sample counts in the "
                        + "original PubMed abstract remain unchanged; only this erratum section was appended to "
                        + "demonstrate BLAKE3 chunk-level reuse in DeltaRAG.\n"
                    )
                    r2 = await service.upsert_text(
                        collection_name=collection_name,
                        external_id=f"beir/scifact/{item['doc_id']}.md",
                        title=item["title"],
                        text_content=md_v2,
                        source_format="md",
                    )
                    receipts.append(r2)

        elif ds == "beir_nfcorpus":
            docs = _load_beir_subset("nfcorpus", limit=15)
            for item in docs:
                md = (
                    f"# {item['title']}\n\n"
                    f"## Clinical & Nutrition Summary (BEIR NFCorpus · {item['doc_id']})\n\n"
                    f"{item['text']}\n"
                )
                r = await service.upsert_text(
                    collection_name=collection_name,
                    external_id=f"beir/nfcorpus/{item['doc_id']}.md",
                    title=item["title"],
                    text_content=md,
                    source_format="md",
                )
                receipts.append(r)

        elif ds == "vidore_tatdqa":
            pages = _load_vidore_tatdqa_subset(limit=8)
            for idx, pg in enumerate(pages, start=1):
                img_bytes = pg["image_bytes"]
                doc_id = pg["doc_id"]
                page_no = pg["page"]
                title = f"ViDoRe TAT-DQA Financial Page #{idx} ({doc_id})"
                caption = (
                    f"Official ViDoRe TAT-DQA financial report PDF page ({doc_id}, page {page_no}). "
                    f"Indexed directly via pure visual multimodal embedding with zero OCR."
                )
                unit = ParsedUnit(
                    modality="visual_region",
                    section_path=f"ViDoRe TAT-DQA / {doc_id}",
                    page_num=page_no,
                    bbox=BBox(l=0.0, t=0.0, r=1.0, b=1.0),
                    text_content=caption,
                    image_bytes=img_bytes,
                    exact_hash=compute_visual_exact_hash(img_bytes),
                    perceptual_hash=compute_phash(img_bytes),
                )
                parsed = ParseResult(
                    units=[unit],
                    toc_tree=_build_toc_tree_from_headings(
                        [(1, title, unit.section_path, page_no)],
                        [unit],
                    ),
                    page_fingerprints={str(page_no): compute_visual_exact_hash(img_bytes)},
                    pages_total=1,
                    source_format="pdf",
                )
                r = await service.upsert_parsed(
                    collection_name=collection_name,
                    external_id=f"vidore/tatdqa/{doc_id}.pdf",
                    title=title,
                    parsed=parsed,
                )
                receipts.append(r)

        elif ds == "saas_sla":
            r1 = await service.upsert_text(
                collection_name=collection_name,
                external_id="docs/pricing-and-sla.md",
                title="DeltaCloud API 定价与安全规范",
                text_content=PRICING_V1_MD,
                source_format="md",
            )
            receipts.append(r1)
            await asyncio.sleep(0.05)
            r2 = await service.upsert_text(
                collection_name=collection_name,
                external_id="docs/pricing-and-sla.md",
                title="DeltaCloud API 定价与安全规范",
                text_content=PRICING_V2_MD,
                source_format="md",
            )
            receipts.append(r2)

            await asyncio.sleep(0.05)
            r3 = await service.upsert_parsed(
                collection_name=collection_name,
                external_id="reports/q3-multimodal-benchmark.pdf",
                title="Q3 Multimodal Engineering Report",
                parsed=_build_multimodal_report_parse(1),
            )
            receipts.append(r3)
            await asyncio.sleep(0.05)
            r4 = await service.upsert_parsed(
                collection_name=collection_name,
                external_id="reports/q3-multimodal-benchmark.pdf",
                title="Q3 Multimodal Engineering Report",
                parsed=_build_multimodal_report_parse(2),
            )
            receipts.append(r4)

        elif ds == "finance_earnings":
            r1 = await service.upsert_text(
                collection_name=collection_name,
                external_id="finance/nebula-2026-quarterly-report.md",
                title="NebulaAI 2026 季度财务报告",
                text_content=FINANCE_Q2_MD,
                source_format="md",
            )
            receipts.append(r1)
            await asyncio.sleep(0.05)
            r2 = await service.upsert_text(
                collection_name=collection_name,
                external_id="finance/nebula-2026-quarterly-report.md",
                title="NebulaAI 2026 季度财务报告",
                text_content=FINANCE_Q3_MD,
                source_format="md",
            )
            receipts.append(r2)
            await asyncio.sleep(0.05)
            # Scheduled future-effective guidance (staged safely until valid_from)
            r_future = await service.upsert_text(
                collection_name=collection_name,
                external_id="finance/nebula-2026-q4-guidance.md",
                title="NebulaAI Q4 业绩指引（预约生效）",
                text_content=FINANCE_Q4_GUIDANCE_MD,
                source_format="md",
                valid_from=datetime.now(UTC) + timedelta(days=30),
            )
            receipts.append(r_future)
            await asyncio.sleep(0.05)
            r3 = await service.upsert_parsed(
                collection_name=collection_name,
                external_id="finance/nebula-revenue-charts.pdf",
                title="NebulaAI 季度营收结构图表",
                parsed=_build_finance_charts_parse(1),
            )
            receipts.append(r3)
            await asyncio.sleep(0.05)
            r4 = await service.upsert_parsed(
                collection_name=collection_name,
                external_id="finance/nebula-revenue-charts.pdf",
                title="NebulaAI 季度营收结构图表",
                parsed=_build_finance_charts_parse(2),
            )
            receipts.append(r4)

        elif ds == "legal_compliance":
            for body in (PRIVACY_V1_MD, PRIVACY_V2_MD, PRIVACY_V3_MD):
                receipts.append(
                    await service.upsert_text(
                        collection_name=collection_name,
                        external_id="legal/enterprise-privacy-policy.md",
                        title="企业数据隐私与合规政策",
                        text_content=body,
                        source_format="md",
                    )
                )
                await asyncio.sleep(0.05)

        elif ds == "sre_pdf_runbook":
            with tempfile.TemporaryDirectory(prefix="deltarag_sre_") as tmpdir:
                p1 = Path(tmpdir) / "sre_v1.pdf"
                p2 = Path(tmpdir) / "sre_v2.pdf"
                _create_sre_runbook_pdf(p1, 1)
                _create_sre_runbook_pdf(p2, 2)
                receipts.append(
                    await service.upsert_file(
                        collection_name=collection_name,
                        external_id="sre/production-runbook.pdf",
                        title="Production SRE Runbook (5-Page PDF)",
                        file_path=p1,
                    )
                )
                await asyncio.sleep(0.05)
                receipts.append(
                    await service.upsert_file(
                        collection_name=collection_name,
                        external_id="sre/production-runbook.pdf",
                        title="Production SRE Runbook (5-Page PDF)",
                        file_path=p2,
                    )
                )
        else:
            raise ValueError(f"Unknown sample dataset: {ds}")

    return receipts
