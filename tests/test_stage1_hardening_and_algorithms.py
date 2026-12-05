from __future__ import annotations

import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.chat_engine import execute_mcp_tool
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.models import ChunkRecord, ParsedUnit


def _make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "stage1.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.server.serve_frontend_dist = True
    return DeltaRAGService(cfg)


def test_spa_404_handler_preserves_api_404_405_and_307(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    # Create a temporary frontend/dist/index.html in tmp_path and chdir
    dist = tmp_path / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>SPA</body></html>", encoding="utf-8")
    (dist / "assets").mkdir()
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    svc = _make_service(tmp_path)
    app = create_app(svc)

    with TestClient(app) as client:
        # 1. Unknown API POST must be 404 (NEVER 405 Allow: GET!)
        r_unknown_post = client.post("/api/v1/does-not-exist", json={})
        assert r_unknown_post.status_code == 404

        # 2. Existing POST-only API receiving GET must stay 405 (NEVER swallowed into 404!)
        r_wrong_method = client.get("/api/v1/auth/login")
        assert r_wrong_method.status_code == 405

        # 3. Trailing slash on API PATCH must keep Starlette 307 redirect (NEVER 405 Allow: GET!)
        r_trailing = client.patch(
            "/api/v1/auth/profile/", json={"username": "test"}, follow_redirects=False
        )
        assert r_trailing.status_code == 307
        assert r_trailing.headers["location"].endswith("/api/v1/auth/profile")

        # 4. SPA HTML navigation serves index.html (200)
        r_spa = client.get("/settings/profile", headers={"Accept": "text/html"})
        assert r_spa.status_code == 200
        assert "SPA" in r_spa.text

        # 5. Existing static asset serves cleanly; missing static asset stays 404
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/assets/missing.js").status_code == 404


def test_rbac_idor_blobs_avatar_and_chat_tool_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    svc = _make_service(tmp_path)
    app = create_app(svc)

    # Valid minimal 1x1 PNG bytes
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    with TestClient(app) as client:
        # Register admin in default workspace
        r_adm = client.post(
            "/api/v1/auth/register",
            json={"email": "admin@ex.io", "username": "Admin", "password": "password123"},
        )
        assert r_adm.status_code == 200
        admin_tok = r_adm.json()["token"]
        admin_h = {"Authorization": f"Bearer {admin_tok}"}

        # Anonymous status hides tenants once initialized
        client.cookies.clear()
        anon_st = client.get("/api/v1/auth/status").json()
        assert anon_st["initialized"] is True
        assert anon_st["tenants"] == []
        assert anon_st["active_tenant"] is None

        # activate-staged requires auth once initialized
        assert client.post("/api/v1/system/activate-staged").status_code == 401
        assert client.post("/api/v1/system/activate-staged", headers=admin_h).status_code == 200

        # Create Workspace B + user Bob in Workspace B
        tn_b = client.post(
            "/api/v1/tenants", json={"name": "Tenant B", "plan": "team"}, headers=admin_h
        ).json()
        tid_b = tn_b["tenant_id"]

        r_bob = client.post(
            "/api/v1/admin/users",
            json={
                "email": "bob@ex.io",
                "username": "Bob",
                "password": "password123",
                "role": "member",
                "tenant_ids": [tid_b],
            },
            headers=admin_h,
        )
        assert r_bob.status_code == 200
        bob_tok = client.post(
            "/api/v1/auth/login", json={"email": "bob@ex.io", "password": "password123"}
        ).json()["token"]
        client.cookies.clear()
        bob_h = {"Authorization": f"Bearer {bob_tok}"}

        # Upsert secret doc in default workspace
        up_default = client.post(
            "/api/v1/collections/default/documents/upsert-text",
            json={
                "external_id": "secret.md",
                "title": "Secret Plan",
                "content": "# Secret\n\nALPHA_CONFIDENTIAL_TOKEN_991",
            },
            headers=admin_h,
        )
        assert up_default.status_code == 200
        secret_lineage_id = up_default.json()["lineage_id"]

        # Bob's workspace collection name
        bob_cols = client.get("/api/v1/collections", headers=bob_h).json()
        bob_col = bob_cols[0]["name"]

        # 1. Cross-collection lineage_id IDOR MUST return 404!
        assert (
            client.get(
                f"/api/v1/collections/{bob_col}/lineages/{secret_lineage_id}/versions",
                headers=bob_h,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/collections/{bob_col}/lineages/{secret_lineage_id}/diff",
                headers=bob_h,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/collections/{bob_col}/lineages/{secret_lineage_id}/tree",
                headers=bob_h,
            ).status_code
            == 404
        )

        # 2. Conversation PATCH cannot switch to another workspace's collection
        bob_conv = client.post(
            "/api/v1/chat/conversations",
            json={"collection_name": bob_col, "title": "Bob Chat"},
            headers=bob_h,
        ).json()
        bad_patch = client.patch(
            f"/api/v1/chat/conversations/{bob_conv['conversation_id']}",
            json={"collection_name": "default"},
            headers=bob_h,
        )
        assert bad_patch.status_code == 403

        # 3. Avatar upload authenticates BEFORE touching CAS & verifies magic bytes
        before_blobs, _ = svc.cas.stats()
        bad_auth_up = client.post(
            "/api/v1/auth/profile/avatar",
            files={"file": ("a.png", png_1x1, "image/png")},
            headers={"Authorization": "Bearer invalid-token"},
        )
        assert bad_auth_up.status_code == 401
        assert svc.cas.stats()[0] == before_blobs

        bad_magic = client.post(
            "/api/v1/auth/profile/avatar",
            files={"file": ("evil.png", b"<script>alert(1)</script>", "image/png")},
            headers=bob_h,
        )
        assert bad_magic.status_code == 400

        ok_avatar = client.post(
            "/api/v1/auth/profile/avatar",
            files={"file": ("ok.png", png_1x1, "image/png")},
            headers=bob_h,
        )
        assert ok_avatar.status_code == 200
        avatar_url = ok_avatar.json()["avatar_url"]
        # Unauthenticated blob read fails (401); Bob can read own avatar (200)
        assert client.get(avatar_url).status_code == 401
        assert client.get(avatar_url, headers=bob_h).status_code == 200

        # Profile PATCH blocks arbitrary external tracker URLs
        bad_ext_url = client.patch(
            "/api/v1/auth/profile",
            json={"avatar_url": "https://evil.example/track.png"},
            headers=bob_h,
        )
        assert bad_ext_url.status_code == 400


@pytest.mark.asyncio
async def test_chat_tool_cannot_widen_outside_allowed_collections(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await svc.ensure_collection("ws_a", tenant_id="tenant_a")
        await svc.ensure_collection("ws_b", tenant_id="tenant_b")
        await svc.upsert_text(
            collection_name="ws_a",
            external_id="a.md",
            text_content="# Secret A\n\nOBSIDIAN_SECRET_A",
        )
        await svc.upsert_text(
            collection_name="ws_b",
            external_id="b.md",
            text_content="# Public B\n\nEMERALD_PUBLIC_B",
        )

        # Model attempts to override collections=["ws_a"] when only allowed ["ws_b"]
        res_override = await execute_mcp_tool(
            svc,
            collection_name="ws_b",
            tool_name="search_latest",
            arguments={"query": "OBSIDIAN_SECRET_A", "collections": ["ws_a"]},
            default_collections=["ws_b"],
            allowed_collections=["ws_b"],
        )
        assert res_override["ok"] is True
        assert res_override["hits"] == []

        # Model attempts wildcard ["*"] -> must stay restricted to ["ws_b"]
        res_wild = await execute_mcp_tool(
            svc,
            collection_name="ws_b",
            tool_name="search_latest",
            arguments={"query": "OBSIDIAN_SECRET_A", "collections": ["*"]},
            default_collections=["ws_b"],
            allowed_collections=["ws_b"],
        )
        assert res_wild["ok"] is True
        assert all(h["collection"] == "ws_b" for h in res_wild["hits"])
        assert all("OBSIDIAN_SECRET_A" not in h["text"] for h in res_wild["hits"])
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_stage0_recovery_probe_and_scoped_retrieval_pass(tmp_path: Path) -> None:
    bench_dir = str(Path(__file__).resolve().parents[1] / "benchmarks")
    if bench_dir not in sys.path:
        sys.path.insert(0, bench_dir)
    from stage0_checks import recovery_probe  # type: ignore[import-not-found]

    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "probe.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")

    results = await recovery_probe(cfg)
    assert len(results) == 2
    for row in results:
        assert row["passed"] is True, f"Stage-0 probe failed: {row}"


@pytest.mark.asyncio
async def test_large_revision_csr_alignment_speed_and_accuracy(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        now = datetime.now(UTC)
        n = 350
        dim = 64
        rng = __import__("numpy").random.default_rng(42)

        old_chunks: list[ChunkRecord] = []
        new_units: list[ParsedUnit] = []
        new_vecs: list[list[float] | None] = []

        # 340 unrelated chunks + 1 clean split + 1 clean merge + 5 modified chunks
        for i in range(n):
            v = rng.standard_normal(dim).astype("float32")
            v = (v / float(__import__("numpy").linalg.norm(v))).tolist()
            old_chunks.append(
                ChunkRecord(
                    chunk_id=f"old_{i}",
                    collection_id="col",
                    lineage_id="lin",
                    anchor_id=f"anc_{i}",
                    version=1,
                    modality="text",
                    exact_hash=f"h_old_{i}",
                    section_path=f"Sec {i // 10}",
                    text_content=f"Section {i} discusses unique topic_{i} alpha_{i} beta_{i} gamma_{i} delta_{i}.",
                    valid_from=now,
                    embedding=v,
                )
            )
            if i < 5:
                # Slightly perturbed vector -> exact 1:1 modified match
                v_mod = [x + 0.01 for x in v]
                new_units.append(
                    ParsedUnit(
                        modality="text",
                        section_path=f"Sec {i // 10}",
                        text_content=f"Section {i} updated unique topic_{i} alpha_{i} beta_{i} gamma_{i}.",
                    )
                )
                new_vecs.append(v_mod)
            else:
                v2 = rng.standard_normal(dim).astype("float32")
                v2 = (v2 / float(__import__("numpy").linalg.norm(v2))).tolist()
                new_units.append(
                    ParsedUnit(
                        modality="text",
                        section_path=f"Other {i // 10}",
                        text_content=f"Fresh clause {i} unrelated omega_{i} sigma_{i} kappa_{i}.",
                    )
                )
                new_vecs.append(v2)

        # Add a clear 1->2 SPLIT case
        old_chunks.append(
            ChunkRecord(
                chunk_id="old_split_parent",
                collection_id="col",
                lineage_id="lin",
                anchor_id="anc_split",
                version=1,
                modality="text",
                exact_hash="h_split_parent",
                section_path="Policy",
                text_content="quantum encryption lattice keygen signing verify modular polynomial ring reduction",
                valid_from=now,
                embedding=None,
            )
        )
        new_units.append(
            ParsedUnit(
                modality="text",
                section_path="Policy A",
                text_content="quantum encryption lattice keygen signing",
            )
        )
        new_vecs.append(None)
        new_units.append(
            ParsedUnit(
                modality="text",
                section_path="Policy B",
                text_content="verify modular polynomial ring reduction",
            )
        )
        new_vecs.append(None)

        t0 = time.perf_counter()
        matched_1to1, dag_triples = svc.diff_engine._two_stage_evolution_align(
            new_units, new_vecs, old_chunks
        )
        elapsed = time.perf_counter() - t0

        assert elapsed < 1.0, f"Alignment too slow: {elapsed:.3f}s"
        # All 5 modified chunks matched cleanly
        for i in range(5):
            assert i in matched_1to1
            assert matched_1to1[i][0].chunk_id == f"old_{i}"
        # Split detected cleanly
        split_edges = [t for t in dag_triples if t[2] == "split"]
        assert len(split_edges) == 2
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_search_multi_deduplicates_query_embed_and_global_rerank(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        for name in ("kb_one", "kb_two", "kb_three"):
            await svc.ensure_collection(name)
            await svc.upsert_text(
                collection_name=name,
                external_id=f"{name}.md",
                text_content=f"# {name}\n\nQUASAR_FEDERATED_METRIC details in {name}.",
            )

        with (
            patch.object(
                svc.embedder, "embed_query", wraps=svc.embedder.embed_query
            ) as spy_embed,
            patch.object(
                svc.reranker, "rerank", wraps=svc.reranker.rerank
            ) as spy_rerank,
        ):
            hits, _elapsed, cols = await svc.search_multi(
                collection_names=["kb_one", "kb_two", "kb_three"],
                query="QUASAR_FEDERATED_METRIC",
                latency_mode="accurate",
                top_k=5,
            )
            assert len(cols) == 3
            assert len(hits) == 3
            assert spy_embed.await_count == 1, f"Expected 1 embed_query, got {spy_embed.await_count}"
            assert spy_rerank.await_count == 1, f"Expected 1 rerank, got {spy_rerank.await_count}"
    finally:
        await svc.stop()
