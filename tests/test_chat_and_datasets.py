from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def test_sample_datasets_and_real_sre_pdf(tmp_path: Path) -> None:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "datasets.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "mock"

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        ds_list = client.get("/api/v1/system/sample-datasets").json()
        ds_ids = {d["id"] for d in ds_list}
        assert {"beir_scifact", "hotpotqa_distractor", "nist_fips203"} <= ds_ids
        assert {"saas_sla", "finance_earnings", "legal_compliance", "sre_pdf_runbook"}.isdisjoint(ds_ids)

        # Seed real 5-page SRE PDF runbook v1 -> v2
        resp = client.post("/api/v1/collections/default/seed-demo?dataset=sre_pdf_runbook")
        assert resp.status_code == 200
        receipts = resp.json()
        assert len(receipts) == 2
        assert receipts[1]["version"] == 2
        assert receipts[1]["summary"]["pages_total"] == 5
        assert receipts[1]["summary"]["pages_skipped"] >= 4
        assert receipts[1]["summary"]["reuse_ratio"] >= 0.75

        # Seed finance dataset with scheduled future guidance
        fin_resp = client.post("/api/v1/collections/default/seed-demo?dataset=finance_earnings")
        assert fin_resp.status_code == 200
        assert len(fin_resp.json()) == 5


def test_chat_conversations_streaming_mcp_and_harnesses(tmp_path: Path) -> None:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "chat.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "mock"
    cfg.models.llm.provider = "none"  # Exercise deterministic KB MCP fallback stream

    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        # Verify MCP harness descriptors & deep-links
        mcp = client.get("/api/v1/system/mcp-config").json()
        harness_ids = {h["id"] for h in mcp["harnesses"]}
        assert {"cursor", "claude_desktop", "claude_code", "vscode", "windsurf", "codex"} <= harness_ids
        cursor = next(h for h in mcp["harnesses"] if h["id"] == "cursor")
        assert cursor["deeplink"].startswith("cursor://anysphere.cursor-deeplink/mcp/install?")

        # Seed sample doc so MCP search returns real hits
        assert client.post("/api/v1/collections/default/seed-demo?dataset=saas_sla").status_code == 200

        # Chat metadata
        meta = client.get("/api/v1/chat/meta").json()
        assert len(meta["skills"]) >= 4
        assert any(t["name"] == "search_latest" for t in meta["tools"])

        # Create conversation
        conv = client.post(
            "/api/v1/chat/conversations",
            json={"collection_name": "default", "title": "New Chat"},
        ).json()
        conv_id = conv["conversation_id"]

        # Stream a message -> executes search_latest MCP tool and persists messages
        stream_resp = client.post(
            f"/api/v1/chat/conversations/{conv_id}/stream",
            data={
                "message": "基础版年费和并发配额是多少？",
                "collection_name": "default",
                "reasoning_effort": "medium",
            },
        )
        assert stream_resp.status_code == 200
        events = [
            json.loads(line[5:].strip())
            for line in stream_resp.text.splitlines()
            if line.startswith("data:")
        ]
        ev_types = [e["type"] for e in events]
        assert "tool_call" in ev_types
        assert "tool_result" in ev_types
        assert "content" in ev_types
        assert "done" in ev_types

        # Verify persistence + auto-titling + rename + delete
        msgs = client.get(f"/api/v1/chat/conversations/{conv_id}/messages").json()
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"
        assert len(msgs[1]["tool_calls"]) == 1
        assert msgs[1]["tool_calls"][0]["name"] == "search_latest"

        renamed = client.patch(
            f"/api/v1/chat/conversations/{conv_id}",
            json={"title": "Pricing Audit"},
        ).json()
        assert renamed["title"] == "Pricing Audit"

        assert client.delete(f"/api/v1/chat/conversations/{conv_id}").status_code == 200
