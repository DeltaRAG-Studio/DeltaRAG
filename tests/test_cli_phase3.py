"""Phase 3: loopback owner, bound-file writeback, and SQLite busy wait."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.cli.main import main
from deltarag.config import DeltaRAGConfig
from deltarag.directory_binding import bound_target
from deltarag.engine.hasher import compute_blake3_bytes
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.interfaces.deps import client_is_loopback
from deltarag.interfaces.mcp_access import authorize_mcp_tool
from deltarag.interfaces.mcp_server import app_service, search_latest, upsert_document
from deltarag.storage.sqlite import SqliteStorage
from deltarag.storage.tenant_context import tenant_scope

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp.exceptions import ToolError


def _config(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "deltarag.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return cfg


def _bind(cfg: DeltaRAGConfig, vault: Path, external_id: str, version: int, lineage_id: str) -> None:
    target = Path(cfg.storage.sqlite_path).parent / "sync" / "notes.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "root": str(vault),
        "files": {
            external_id: {
                "digest": compute_blake3_bytes((vault / external_id).read_bytes()),
                "lineage_id": lineage_id,
                "version": version,
            }
        },
    }
    target.write_text(json.dumps(payload), encoding="utf-8")


async def test_sqlite_waits_for_the_other_writer(tmp_path):
    storage = SqliteStorage(tmp_path / "locked.db")
    other = SqliteStorage(tmp_path / "locked.db")
    await storage.init()
    await other.init()
    try:
        row = await (await storage.conn.execute("PRAGMA busy_timeout")).fetchone()
        assert row[0] == 5000
        await storage.conn.execute("BEGIN IMMEDIATE")

        async def write() -> None:
            await other.conn.execute("BEGIN IMMEDIATE")
            await other.conn.execute("CREATE TABLE IF NOT EXISTS busy_probe (id INTEGER)")
            await other.conn.commit()

        pending = asyncio.create_task(write())
        await asyncio.sleep(0.2)
        assert not pending.done()
        await storage.conn.commit()
        await pending
    finally:
        await storage.close()
        await other.close()


async def test_same_text_does_not_create_a_version(tmp_path):
    service = DeltaRAGService(_config(tmp_path))
    await service.start()
    try:
        with tenant_scope("default"):
            first = await service.upsert_text(
                collection_name="notes", external_id="note.md", title="Note",
                text_content="# Note\n\nSame.\n", source_format="md",
            )
            second = await service.upsert_text(
                collection_name="notes", external_id="note.md", title="Note",
                text_content="# Note\r\n\nSame.\n", source_format="md",
            )
            third = await service.upsert_text(
                collection_name="notes", external_id="note.md", title="Note",
                text_content="# Note\n\nChanged.\n", source_format="md",
            )
        assert second.version == first.version
        assert third.version == first.version + 1
    finally:
        await service.stop()


def test_forwarded_header_is_not_a_loopback_peer():
    from starlette.requests import Request

    remote = Request({"type": "http", "client": ("10.0.0.8", 9), "headers": []})
    local = Request({"type": "http", "client": ("127.0.0.1", 9), "headers": []})
    assert client_is_loopback(local)
    assert not client_is_loopback(remote)


def test_loopback_owner_reads_after_an_account_exists(tmp_path, monkeypatch):
    monkeypatch.setenv("DELTARAG_LOOPBACK_OWNER", "1")
    app = create_app(config=_config(tmp_path))
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        created = client.post("/api/v1/auth/register", json={
            "email": "owner@example.com", "username": "owner", "password": "password123",
            "accept_terms": True, "terms_version": "2026-12-06",
        })
        assert created.status_code == 200
        client.cookies.clear()
        assert client.patch("/api/v1/tenants/default", json={"plan": "team"}).status_code == 401
        assert client.get("/api/v1/collections/default/documents").status_code == 200
        monkeypatch.delenv("DELTARAG_LOOPBACK_OWNER")
        assert client.get("/api/v1/collections/default/documents").status_code == 401


async def test_bound_writeback_expected_version_and_commit_pending(tmp_path, monkeypatch):
    monkeypatch.setenv("DELTARAG_LOOPBACK_OWNER", "1")
    cfg = _config(tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "note.md"
    note.write_text("# Note\n\nThe limit is 100.\n", encoding="utf-8")
    service = DeltaRAGService(cfg)
    await service.start()
    token = app_service.set(service)
    try:
        with tenant_scope("default"):
            receipt = await service.upsert_file(
                collection_name="notes", external_id="note.md", file_path=note,
                title="Note", source_digest=compute_blake3_bytes(note.read_bytes()), source_format="md",
            )
        _bind(cfg, vault, "note.md", receipt.version, receipt.lineage_id)
        updated = json.loads(await upsert_document(
            collection="notes", external_id="note.md",
            content="# Note\n\nThe limit is 200.\n", expected_version=receipt.version,
        ))
        assert "The limit is 200." in note.read_text(encoding="utf-8")
        assert updated["version"] == receipt.version + 1
        assert compute_blake3_bytes(note.read_bytes()) == (
            await service.get_document_by_external_id("notes", "note.md")
        ).source_digest

        kept = note.read_text(encoding="utf-8")
        with pytest.raises(ToolError, match="conflict"):
            await upsert_document(
                collection="notes", external_id="note.md",
                content="# Note\n\nThe limit is 300.\n", expected_version=receipt.version,
            )
        assert note.read_text(encoding="utf-8") == kept

        original = service.storage.commit_delta

        async def fail(*_args, **_kwargs):
            raise RuntimeError("injected")

        service.storage.commit_delta = fail
        try:
            with pytest.raises(ToolError, match="commit_pending"):
                await upsert_document(
                    collection="notes", external_id="note.md",
                    content="# Note\n\nThe limit is 400.\n", expected_version=updated["version"],
                )
        finally:
            service.storage.commit_delta = original
        assert "The limit is 400." in note.read_text(encoding="utf-8")
        recovered = json.loads(await upsert_document(
            collection="notes", external_id="note.md",
            content=note.read_text(encoding="utf-8"), expected_version=updated["version"],
        ))
        assert recovered["version"] == updated["version"] + 1

        found = json.loads(await search_latest(query="400", collection="notes"))
        hit = next(item for item in found["results"] if item["external_id"] == "note.md")
        assert hit["lineage_id"] == receipt.lineage_id
        assert hit["version"] == recovered["version"]
        assert "index_freshness" in found
    finally:
        app_service.reset(token)
        await service.stop()


def test_bound_path_rejects_a_symlink(tmp_path):
    cfg = _config(tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    real = tmp_path / "outside.md"
    real.write_text("outside", encoding="utf-8")
    link = vault / "note.md"
    link.symlink_to(real)
    _bind(cfg, vault, "note.md", 1, "lineage")
    with pytest.raises(ValueError, match="symbolic link"):
        bound_target(cfg, "notes", "note.md")


def test_doctor_warns_about_serve_and_dual_channels(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    database = tmp_path / "deltarag.db"
    connection = __import__("sqlite3").connect(database)
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT, checksum TEXT, applied_at TEXT)"
    )
    from deltarag.storage.migrations import LATEST_SCHEMA_VERSION

    connection.execute(
        "INSERT INTO schema_migrations VALUES (?, 'latest', 'x', 'now')", (LATEST_SCHEMA_VERSION,),
    )
    connection.commit()
    connection.close()
    (tmp_path / "sync").mkdir()
    (tmp_path / "sync" / "notes.json").write_text("{}", encoding="utf-8")
    git = tmp_path / "git" / "default" / "notes.git"
    git.mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    code = main(["doctor", "--json"])
    out, err = capsys.readouterr()
    assert code == 0 and err == ""
    report = json.loads(out)
    assert any("this machine" in item for item in report["warnings"])
    assert any("not merged" in item for item in report["warnings"])
    assert report is not None


def test_remote_mcp_does_not_start_or_keep_the_api_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.setenv("DELTARAG_API_KEY", "dr_test_secret_value")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)

    def refuse():
        raise AssertionError("mcp started")

    monkeypatch.setattr("deltarag.interfaces.mcp_server.main", refuse)
    assert main(["context", "create", "team", "--host", "https://example.test"]) == 0
    capsys.readouterr()
    assert main(["context", "use", "team"]) == 0
    capsys.readouterr()
    assert main(["mcp"]) == 1
    err = capsys.readouterr().err
    assert "error: invalid_argument:" in err
    assert "dr_test_secret_value" not in err


async def test_local_mcp_ignores_a_process_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("DELTARAG_API_KEY", "dr_test_secret_value")
    monkeypatch.setenv("DELTARAG_LOOPBACK_OWNER", "1")
    service = DeltaRAGService(_config(tmp_path))
    await service.start()
    try:
        grant = await authorize_mcp_tool(service, None, "search:read")
        assert grant["actor"] == "local"
        assert grant["api_key_id"] == ""
        with pytest.raises(Exception, match="DELTARAG_ALLOW_PURGE"):
            await authorize_mcp_tool(service, None, "docs:purge")
    finally:
        await service.stop()


def test_cli_search_reports_the_recovered_version(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("DELTARAG_HOME", str(home))
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "mock")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "none")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Note\n\nThe limit is 100.\n", encoding="utf-8")
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    (vault / "note.md").write_text("# Note\n\nThe limit is 200.\n", encoding="utf-8")
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    code = main(["--json", "search", "200", "--kb", "notes"])
    out, err = capsys.readouterr()
    assert code == 0 and err == ""
    found = json.loads(out)
    assert found["hits"][0]["version"] == 2
    assert found["hits"][0]["external_id"] == "note.md"
    assert "index_freshness" in found
