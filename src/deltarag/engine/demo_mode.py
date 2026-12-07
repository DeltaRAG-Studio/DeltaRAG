"""Online demo sandbox: zero-cost mock seeding, rate limiting, and mutation guards."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import tempfile
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import pymupdf
from fastapi import HTTPException, Request

from deltarag.config import enforce_demo_config
from deltarag.engine.demo_seed import seed_demo_documents
from deltarag.engine.public_samples import CATALOG
from deltarag.engine.public_samples import _load as load_public_sample

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

logger = logging.getLogger(__name__)

DEMO_BOOTSTRAP_STATE_KEY = "demo_bootstrap_state"
DEMO_BOOTSTRAP_VERSION = 1
DEMO_SHOWCASE_CONV_ID = "demo-showcase-conversation"
DEMO_BENCHMARK_DATASET = "deltarag_core"
DEMO_MAX_VISITOR_CONVERSATIONS = 20

# Controlled 50-page PDF revision markers (self-contained so demo works without benchmarks/ on sys.path)
_OPS_OLD = "ORCHIDLIMIT 30 days"
_OPS_NEW = "ORCHIDLIMIT 60 days"
_OPS_MOVED = "COPPERANCHOR"
_OPS_DELETED = "AMBERRETIRED"
_OPS_INSERTED = "JUNIPERINSERT"
_OPS_TABLE = "INDIGOTABLECELL 410"
_OPS_FUTURE = "MAGENTAFUTURE"


class DemoRateLimiter:
    """Bounded in-memory sliding-window rate limiter for public demo endpoints."""

    def __init__(self, *, max_keys: int = 4096) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._max_keys = max_keys

    def check(
        self, bucket: str, key: str, *, limit: int, window_seconds: int = 60
    ) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - max(1, window_seconds)
        slot_key = (bucket, key)
        events = self._buckets.get(slot_key)
        if events is None:
            if len(self._buckets) >= self._max_keys:
                self._evict_stale(now, window_seconds)
            events = deque()
            self._buckets[slot_key] = events

        while events and events[0] <= cutoff:
            events.popleft()

        if len(events) >= max(1, limit):
            retry_after = max(1, int(events[0] + window_seconds - now) + 1)
            return False, retry_after

        events.append(now)
        return True, 0

    def _evict_stale(self, now: float, default_window: int) -> None:
        cutoff = now - max(60, default_window)
        stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            self._buckets.pop(k, None)
        if len(self._buckets) >= self._max_keys:
            # Drop oldest quarter if still at capacity
            for k in list(self._buckets.keys())[: max(1, self._max_keys // 4)]:
                self._buckets.pop(k, None)


def client_ip_from_request(
    request: Request, trusted_proxy_ips: tuple[str, ...] | None = None,
) -> str:
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_ips is None:
        trusted_proxy_ips = tuple(ip.strip() for ip in os.getenv("DELTARAG_TRUSTED_PROXY_IPS", "").split(",") if ip.strip())
    trusted = set(trusted_proxy_ips)
    if peer not in trusted:
        return peer[:64]
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip", "")
    for entry in reversed(forwarded.split(",")):
        try:
            ip = str(ipaddress.ip_address(entry.strip()))
        except ValueError:
            return peer[:64]
        if ip not in trusted:
            return ip
    return peer[:64]


def reject_in_demo_mode(service: DeltaRAGService, feature: str = "This action") -> None:
    """Raise HTTP 403 when online demo mode forbids a configuration or write endpoint."""
    if service.cfg.demo.enabled:
        raise HTTPException(
            status_code=403,
            detail=f"{feature} is disabled in online demo mode.",
        )


def enforce_demo_rate_limit(
    service: DeltaRAGService,
    request: Request,
    *,
    bucket: str,
    limit: int | None = None,
    window_seconds: int = 60,
) -> None:
    if not service.cfg.demo.enabled:
        return
    eff_limit = limit if limit is not None else service.cfg.demo.rate_limit_rpm
    allowed, retry_after = service.demo_limiter.check(
        bucket, client_ip_from_request(request), limit=eff_limit, window_seconds=window_seconds
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Demo rate limit exceeded. Please retry in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )


def demo_status_payload(service: DeltaRAGService) -> dict[str, Any]:
    demo = service.cfg.demo
    return {
        "enabled": demo.enabled,
        "workspace_name": demo.workspace_name,
        "reset_interval_hours": demo.reset_interval_hours,
        "readonly": True,
        "max_chat_turns": demo.max_chat_turns_per_session,
        "max_chat_message_chars": demo.max_chat_message_chars,
        "allowed_benchmark_datasets": [DEMO_BENCHMARK_DATASET],
    }


def _render_ops_page(doc: pymupdf.Document, key: int, version: int) -> None:
    page = doc.new_page()
    title = f"{key}. Operations section {key}"
    if key == 4 and version >= 3:
        title = "4. Recovery and continuity"
    offset = 55
    page.insert_text((50, 72 + offset), title, fontsize=20)
    page.insert_text(
        (50, 115 + offset),
        f"Section {key} contains a distinct maintenance procedure and checkpoint.",
    )
    if key == 2:
        value = _OPS_OLD if version == 1 else _OPS_NEW
        page.insert_text((50, 152 + offset), f"{value} for production access and retention.")
    if key == (4 if version >= 3 else 3):
        page.insert_text(
            (50, 152 + offset),
            f"{_OPS_MOVED} identifies the immutable recovery checkpoint.",
        )
    if key == 6:
        page.insert_text(
            (50, 152 + offset),
            f"{_OPS_DELETED} identifies the retired review procedure.",
        )
    if key == 51:
        page.insert_text(
            (50, 152 + offset),
            f"{_OPS_INSERTED} records an additional approval checkpoint.",
        )
    if key == 52:
        page.insert_text(
            (50, 152 + offset),
            f"{_OPS_FUTURE} records the upcoming approval checkpoint.",
        )
    if key in {8, 9}:
        for row in range(5):
            y = 210 + row * 20
            page.draw_line((50, y), (330, y))
        for x in (50, 180, 330):
            page.draw_line((x, 210), (x, 290))
        page.insert_text((56, 227 + offset), "Allocation")
        page.insert_text((56, 247 + offset), _OPS_TABLE if key == 9 else "Primary row 210")
    if key == 10:
        for bar in range(6):
            x = 55 + bar * 25
            height = 50 if version == 1 or bar != 2 else 70
            page.draw_rect((x, 290 - height, x + 15, 290), fill=(0.2, 0.4, 0.8))


def _build_50page_pdf_revisions(directory: Path) -> list[tuple[str, Path, datetime | None]]:
    """Build 5 controlled 50-52 page PDF revisions demonstrating Stage-0 page-skip & staging."""
    now = datetime.now(UTC)
    specs: list[tuple[str, datetime | None]] = [
        ("v1-baseline", now - timedelta(days=60)),
        ("v2-numeric-and-chart-edit", now - timedelta(days=40)),
        ("v3-insert-and-section-rename", now - timedelta(days=25)),
        ("v4-delete-retired-section", now - timedelta(days=10)),
        ("v5-scheduled-future-policy", now + timedelta(days=30)),
    ]
    outputs: list[tuple[str, Path, datetime | None]] = []
    for version, (name, valid_from) in enumerate(specs, start=1):
        keys = list(range(1, 51))
        if version >= 3:
            keys.insert(1, 51)
            keys.insert(keys.index(9), 53)
        if version >= 4:
            keys.remove(6)
        if version == 5:
            keys.append(52)
        path = directory / f"operations-{name}.pdf"
        with pymupdf.open() as doc:
            for key in keys:
                _render_ops_page(doc, key, version)
            doc.save(path, no_new_id=True)
        outputs.append((name, path, valid_from))
    return outputs


async def _seed_showcase_conversation(service: DeltaRAGService, viewer_user_id: str) -> None:
    """Create a rich pre-populated conversation showcasing citations, diffs, and visual charts."""
    existing = await service.storage.get_conversation(DEMO_SHOWCASE_CONV_ID)
    if existing is not None:
        return

    docs = await service.list_documents("default", include_deleted=False)
    pricing_doc = next((d for d in docs if d.external_id == "docs/pricing-and-sla.md"), None)
    report_doc = next(
        (d for d in docs if d.external_id == "reports/q3-multimodal-benchmark.pdf"), None
    )

    chart_blob = ""
    if report_doc is not None:
        chunks = await service.storage.get_active_chunks_for_lineage(report_doc.lineage_id)
        visual = next((c for c in chunks if c.modality == "visual_region" and c.blob_uri), None)
        if visual and visual.blob_uri:
            chart_blob = f"/{visual.blob_uri.lstrip('/')}"

    pricing_link = (
        f"/kb/doc/default/{quote(pricing_doc.lineage_id, safe='')}?v={pricing_doc.current_version}"
        if pricing_doc
        else "/documents"
    )
    report_link = (
        f"/kb/doc/default/{quote(report_doc.lineage_id, safe='')}?v={report_doc.current_version}"
        if report_doc
        else "/documents"
    )

    await service.storage.create_conversation(
        conversation_id=DEMO_SHOWCASE_CONV_ID,
        collection_name="default",
        title="DeltaCloud 定价变迁与多模态基准分析",
        model="demo-retrieval",
        tenant_id="default",
        owner_user_id=viewer_user_id,
    )
    await service.rbac.assign_conversation(
        DEMO_SHOWCASE_CONV_ID, "default", user_id=viewer_user_id
    )

    await service.storage.append_chat_message(
        message_id="demo-msg-user-1",
        conversation_id=DEMO_SHOWCASE_CONV_ID,
        role="user",
        content="DeltaCloud 基础版年费从 v1 到 v2 有哪些变化？同时展示 Q3 多模态更新延迟对比图。",
        model="demo-retrieval",
    )

    chart_md = f"\n![Q3 Multimodal Ingestion Latency Comparison]({chart_blob})\n" if chart_blob else ""
    answer = (
        "### 1. DeltaCloud 定价与鉴权变更（`v1` → `v2`）\n\n"
        f"依据最新版本 [DeltaCloud API 定价与安全规范 · v2]({pricing_link})：\n\n"
        "| 变更项 | v1（历史版本） | v2（现行版本） |\n"
        "| --- | --- | --- |\n"
        "| 基础版 (Starter) 年费 | 999 元/年 | **1,299 元/年** |\n"
        "| 基础版并发配额 | 60 req/min | **300 req/min** |\n"
        "| 鉴权机制 | 保留旧版 Basic Auth | 废止 Basic Auth，新增 **Webhook HMAC-SHA256** 签名验证 |\n\n"
        "> 在 `/playground` 切换「历史时间点检索」即可验证 `v1` 历史快照，现行检索严格保持 **0% 过期条款污染**。\n\n"
        "### 2. Q3 多模态增量更新延迟对比\n\n"
        f"来自 [Q3 Multimodal Engineering Report · v2]({report_link})：启用 Stage-0 页流指纹跳过后，"
        "50 页 PDF 局部修订延迟由 `3.8s` 降至 **`0.62s`**，且未变化的系统拓扑图从第 2 页移至第 3 页时自动 `SHIFTED` 复用、零重算嵌入。\n"
        f"{chart_md}"
    )

    tool_calls = [
        {
            "id": "demo_call_1",
            "name": "compare_versions",
            "arguments": {"external_id": "docs/pricing-and-sla.md", "version_a": 1, "version_b": 2},
            "result": {
                "ok": True,
                "summary": "Compared v1 -> v2: pricing updated (999 -> 1,299 RMB/yr), Basic Auth expired, Webhook HMAC added.",
                "latency_ms": 4.2,
            },
            "latency_ms": 4.2,
            "status": "done",
        },
        {
            "id": "demo_call_2",
            "name": "search_latest",
            "arguments": {"query": "Q3 Multimodal Ingestion Latency", "collections": ["default"], "top_k": 3},
            "result": {
                "ok": True,
                "summary": "2 hits (1 visual_region chart, 1 text)",
                "latency_ms": 6.8,
            },
            "latency_ms": 6.8,
            "status": "done",
        },
    ]

    await service.storage.append_chat_message(
        message_id="demo-msg-asst-1",
        conversation_id=DEMO_SHOWCASE_CONV_ID,
        role="assistant",
        content=answer,
        tool_calls=tool_calls,
        model="demo-retrieval",
    )


async def _ensure_demo_benchmark_run(service: DeltaRAGService, viewer_user_id: str) -> None:
    """Populate a completed offline deltarag_core benchmark run so /benchmark is immediately rich."""
    if not service.cfg.demo.seed_benchmark:
        return
    runner = service.benchmark_runner()
    if runner.recent("default", viewer_user_id, limit=1):
        return
    try:
        run = await runner.start(
            dataset=DEMO_BENCHMARK_DATASET,
            mode="full",
            top_k=10,
            tenant_id="default",
            user_id=viewer_user_id,
            latency_mode="accurate",
            fusion_mode="rrf",
        )
        # Wait briefly for the tiny 10-doc offline core benchmark to finish cleanly
        for _ in range(80):
            current = runner.get(run["run_id"], "default", viewer_user_id)
            if current and current["status"] in {"completed", "failed"}:
                break
            await asyncio.sleep(0.05)
    except Exception as exc:
        logger.warning("Demo benchmark pre-run skipped: %s", exc)


async def bootstrap_demo_environment(service: DeltaRAGService) -> dict[str, Any]:
    """Idempotently prepare accounts, multi-version demo libraries, chat, and benchmark report."""
    enforce_demo_config(service.cfg)
    demo = service.cfg.demo

    viewer = await service.rbac.ensure_demo_accounts(
        workspace_name=demo.workspace_name,
        viewer_email=demo.viewer_email,
        viewer_name=demo.viewer_name,
    )
    viewer_id = viewer["user_id"]

    marker = await service.storage.get_setting(DEMO_BOOTSTRAP_STATE_KEY)
    already_seeded = (
        marker is not None
        and isinstance(marker[0], dict)
        and marker[0].get("version") == DEMO_BOOTSTRAP_VERSION
        and bool(marker[0].get("seeded"))
    )

    seeded_collections: list[str] = []
    if not already_seeded:
        # 1. Default collection: SLA pricing v1->v2, Privacy v1->v2->v3, Multimodal Q3 report v1->v2
        await service.ensure_collection(
            "default",
            description="DeltaCloud SLA / 隐私条款多版本演进 & 多模态图表库",
            tenant_id="default",
            created_by="usr_demo_admin",
        )
        await service.rbac.assign_collection("default", "default")
        await seed_demo_documents(service, "default", "saas_sla", historical_spacing=True)
        await seed_demo_documents(service, "default", "legal_compliance", historical_spacing=True)
        seeded_collections.append("default")

        # 2. Financial reports + scheduled future-effective guidance + visual revenue charts
        await service.ensure_collection(
            "finance-reports",
            description="财报演进、视觉营收柱状图与预约生效（Staged）双时态隔离",
            tenant_id="default",
            created_by="usr_demo_admin",
        )
        await service.rbac.assign_collection("finance-reports", "default")
        await seed_demo_documents(service, "finance-reports", "finance_earnings", historical_spacing=True)
        seeded_collections.append("finance-reports")

        # 3. 50-page -> 52-page controlled multi-version PDF (Stage-0 page skip + scheduled v5)
        if demo.seed_50page_pdf:
            await service.ensure_collection(
                "operations-50p-pdf",
                description="50 页运维手册 PDF 五版演进（页流跳过 / 重排 / 删页 / 预约生效）",
                tenant_id="default",
                created_by="usr_demo_admin",
            )
            await service.rbac.assign_collection("operations-50p-pdf", "default")
            with tempfile.TemporaryDirectory(prefix="deltarag_demo_50p_") as tmpdir:
                revisions = _build_50page_pdf_revisions(Path(tmpdir))
                for _rev_name, pdf_path, valid_from in revisions:
                    await service.upsert_file(
                        collection_name="operations-50p-pdf",
                        external_id="operations/manual-50p.pdf",
                        title="Operations Manual (50-Page PDF)",
                        file_path=pdf_path,
                        valid_from=valid_from,
                    )
                    await asyncio.sleep(0.02)
            seeded_collections.append("operations-50p-pdf")

        # 4. Official public evaluation samples if dataset assets are present locally
        if demo.seed_public_samples:
            available_public = [
                ds for ds in ("beir_scifact", "beir_fiqa")
                if ds in CATALOG and load_public_sample(ds) is not None
            ]
            if available_public:
                await service.ensure_collection(
                    "official-samples",
                    description="官方评测语料样例（BEIR SciFact / FiQA 检索对照）",
                    tenant_id="default",
                    created_by="usr_demo_admin",
                )
                await service.rbac.assign_collection("official-samples", "default")
                for ds in available_public:
                    await seed_demo_documents(service, "official-samples", ds)
                seeded_collections.append("official-samples")

        await _seed_showcase_conversation(service, viewer_id)

        state = {
            "version": DEMO_BOOTSTRAP_VERSION,
            "seeded": True,
            "seeded_at": datetime.now(UTC).isoformat(),
            "collections": seeded_collections,
        }
        await service.storage.put_setting(DEMO_BOOTSTRAP_STATE_KEY, state)
        logger.info("Online demo environment seeded collections: %s", seeded_collections)

    await _ensure_demo_benchmark_run(service, viewer_id)
    return {"viewer": viewer, "seeded": not already_seeded, "collections": seeded_collections}
